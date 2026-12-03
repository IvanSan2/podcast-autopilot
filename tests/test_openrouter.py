import pytest
import requests

from podcast_autopilot import openrouter
from podcast_autopilot.openrouter import OpenRouterError

KEY = "test-key-123"


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)


def _chat_reply(content):
    return {"choices": [{"message": {"content": content}}]}


def test_chat_json_request_shape(fake_http):
    fake_http.add("POST", "/chat/completions", json=_chat_reply('{"a": 1}'))
    openrouter.chat_json("m/x", "sys", "usr", {"type": "object"})
    call = fake_http.calls[0]
    body = call["json"]
    assert body["model"] == "m/x"
    assert body["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["provider"] == {"require_parameters": True}
    assert "temperature" not in body
    assert set(call["headers"]) == {"Authorization", "Content-Type", "User-Agent"}


def test_generation_calls_wait_long_and_the_voice_list_does_not(fake_http):
    # a news segment's speech takes about 50 s and a long one more: 60 s would time out and pay again
    fake_http.add("POST", "/chat/completions", json=_chat_reply('{"a": 1}'))
    fake_http.add("POST", "/audio/speech", content=b"RIFF")
    fake_http.add("GET", "/models", json={"data": []})
    openrouter.chat_json("m/x", "s", "u", {})
    openrouter.speech("g/tts", "Hi", voice="Kore", response_format="wav")
    with pytest.raises(OpenRouterError):
        openrouter.list_voices("g/tts")
    assert [c["timeout"] for c in fake_http.calls] == [(10, 600), (10, 600), 60]


def test_chat_json_returns_parsed_content(fake_http):
    fake_http.add("POST", "/chat/completions", json=_chat_reply('{"a": 1}'))
    assert openrouter.chat_json("m/x", "s", "u", {}) == {"a": 1}


def test_chat_json_errors(fake_http):
    fake_http.add("POST", "/chat/completions", status=400, content=b"bad schema")
    with pytest.raises(OpenRouterError) as err:
        openrouter.chat_json("m/x", "s", "u", {})
    assert "m/x" in str(err.value) and "bad schema" in str(err.value)
    assert not isinstance(err.value, openrouter.BadAnswer)  # a refused request is not a bad answer
    fake_http.add("POST", "/chat/completions", json=_chat_reply(""))
    with pytest.raises(OpenRouterError, match="empty"):
        openrouter.chat_json("m/x", "s", "u", {})
    fake_http.add("POST", "/chat/completions", json=_chat_reply("not json"))
    with pytest.raises(OpenRouterError, match="not valid JSON"):
        openrouter.chat_json("m/x", "s", "u", {})


@pytest.mark.parametrize("reply", [_chat_reply(""), _chat_reply("  "), _chat_reply(None), _chat_reply(["x"]),
                                   _chat_reply("not json"), {"choices": []}, {"choices": [{}]}, {"error": "x"}])
def test_unusable_answers_are_bad_answers(fake_http, reply):
    fake_http.add("POST", "/chat/completions", json=reply)
    with pytest.raises(openrouter.BadAnswer, match="m/x"):
        openrouter.chat_json("m/x", "s", "u", {})


def test_speech_with_an_empty_body_fails(fake_http):
    fake_http.add("POST", "/audio/speech", content=b"")
    with pytest.raises(OpenRouterError, match="g/tts.*no audio"):
        openrouter.speech("g/tts", "Hi", voice="Kore", response_format="wav")


def test_missing_key(fake_http, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(OpenRouterError, match="OPENROUTER_API_KEY is not set"):
        openrouter.chat_json("m/x", "s", "u", {})
    assert fake_http.calls == []


def test_speech_dialogue(fake_http):
    fake_http.add("POST", "/audio/speech", content=b"RIFFdata")
    lines = [{"text": "Hi", "voice": "Kore", "instructions": "calm"}]
    assert openrouter.speech("g/tts", lines, response_format="wav") == b"RIFFdata"
    body = fake_http.calls[0]["json"]
    assert body["input"] == lines
    assert "voice" not in body
    assert body["response_format"] == "wav"


def test_speech_line(fake_http):
    fake_http.add("POST", "/audio/speech", content=b"ID3")
    openrouter.speech("e/v4", "Hello", voice="jessica", response_format="mp3")
    body = fake_http.calls[0]["json"]
    assert body["input"] == "Hello" and body["voice"] == "jessica"


def test_speech_error_names_model(fake_http):
    fake_http.add("POST", "/audio/speech", status=400, json={"error": {"message": "no voice"}})
    with pytest.raises(OpenRouterError) as err:
        openrouter.speech("g/tts", "Hi", response_format="wav")
    assert "g/tts" in str(err.value) and "no voice" in str(err.value)


def test_list_voices(fake_http):
    fake_http.add("GET", "/models", json={"data": [
        {"id": "a/tts", "supported_voices": ["x", "y"]}, {"id": "b/tts", "supported_voices": ["z"]}]})
    assert openrouter.list_voices("b/tts") == ["z"]
    assert openrouter.list_voices("a/tts") == ["x", "y"]  # served from cache
    assert len(fake_http.calls) == 1
    assert fake_http.calls[0]["params"] == {"output_modalities": "speech"}
    with pytest.raises(OpenRouterError, match="c/tts"):
        openrouter.list_voices("c/tts")


def test_key_never_in_error_text(fake_http):
    fake_http.add("POST", "/chat/completions", status=401, content=f"bad key {KEY}".encode())
    with pytest.raises(OpenRouterError) as err:
        openrouter.chat_json("m/x", "s", "u", {})
    assert KEY not in str(err.value)
    for _ in range(3):
        fake_http.add("POST", "/chat/completions", exc=requests.ConnectionError(KEY))
    with pytest.raises(OpenRouterError) as err:
        openrouter.chat_json("m/x", "s", "u", {})
    assert KEY not in str(err.value)


def test_key_cut_by_the_500_character_limit_is_still_masked(fake_http):
    fake_http.add("POST", "/chat/completions", status=401, content=("x" * 495 + KEY).encode())
    with pytest.raises(OpenRouterError) as err:
        openrouter.chat_json("m/x", "s", "u", {})
    assert KEY[:5] not in str(err.value) and str(err.value).endswith("***")


def test_list_prices_reads_both_public_lists(fake_http):
    fake_http.add("GET", "/models", json={"data": [
        {"id": "a/text", "pricing": {"prompt": "0.000004", "completion": "0.00002"}}, {"id": "no/pricing"}]})
    fake_http.add("GET", "/models", json={"data": [{"id": "b/tts", "pricing": {"prompt": "0.00008"}}]})
    assert openrouter.list_prices() == {"a/text": {"prompt": "0.000004", "completion": "0.00002"},
                                        "b/tts": {"prompt": "0.00008"}}
    assert [call.get("params") for call in fake_http.calls] == [None, {"output_modalities": "speech"}]


def test_list_prices_does_not_wait_or_retry(fake_http):
    fake_http.add("GET", "/models", status=500)
    with pytest.raises(OpenRouterError):
        openrouter.list_prices()
    assert len(fake_http.calls) == 1 and fake_http.calls[0]["timeout"] == (3, 5)  # prices only decorate the page


def test_list_prices_with_an_unexpected_answer(fake_http):
    fake_http.add("GET", "/models", json={"nope": 1})
    with pytest.raises(OpenRouterError, match="unexpected"):
        openrouter.list_prices()
