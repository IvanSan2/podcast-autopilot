import pytest
import requests

from podcast_autopilot import telegram

TOKEN = "123456:SECRET-token"


def mp3(tmp_path, data=b"ID3audio"):
    path = tmp_path / "episode.mp3"
    path.write_bytes(data)
    return path


def send(tmp_path, **kwargs):
    args = {"title": "t", "performer": "p", "caption": "c", **kwargs}
    return telegram.send_audio(TOKEN, "@c", mp3(tmp_path), **args)


def test_send_audio_request(fake_http, tmp_path):
    fake_http.add("POST", "/sendAudio", json={"ok": True, "result": {"message_id": 77}})
    got = telegram.send_audio(TOKEN, "@chan", mp3(tmp_path), title="Episode", performer="Demo", caption="Hello")
    assert got == 77
    (call,) = fake_http.calls
    assert call["method"] == "POST" and call["url"] == f"https://api.telegram.org/bot{TOKEN}/sendAudio"
    assert call["data"] == {"chat_id": "@chan", "title": "Episode", "performer": "Demo", "caption": "Hello"}
    name, content, kind = call["files"]["audio"]
    assert content == b"ID3audio" and isinstance(content, bytes) and kind == "audio/mpeg"


def test_caption_trimmed_to_1024(fake_http, tmp_path):
    fake_http.add("POST", "/sendAudio", json={"ok": True, "result": {"message_id": 1}})
    send(tmp_path, caption="x" * 3000)
    assert len(fake_http.calls[0]["data"]["caption"]) == 1024


def test_file_over_50mb_refused_before_upload(fake_http, tmp_path, monkeypatch):
    assert telegram.MAX_BYTES == 50 * 1024 * 1024
    monkeypatch.setattr(telegram, "MAX_BYTES", 4)
    with pytest.raises(telegram.TelegramError, match="50 MB"):
        send(tmp_path)
    assert fake_http.calls == []


def test_api_error_hides_token(fake_http, tmp_path):
    fake_http.add("POST", "/sendAudio", status=400, json={"ok": False, "description": "chat not found"})
    with pytest.raises(telegram.TelegramError) as err:
        send(tmp_path)
    assert "chat not found" in str(err.value) and "SECRET" not in str(err.value)


def test_ok_false_with_200_and_token_in_description(fake_http, tmp_path):
    fake_http.add("POST", "/sendAudio", json={"ok": False, "description": f"bad {TOKEN}"})
    with pytest.raises(telegram.TelegramError) as err:
        send(tmp_path)
    assert "SECRET" not in str(err.value) and "bad" in str(err.value)


def test_network_error_hides_token_and_is_not_retried(fake_http, tmp_path):
    fake_http.add("POST", "/sendAudio", exc=requests.ConnectionError(f"https://x/bot{TOKEN}/sendAudio"))
    with pytest.raises(telegram.TelegramError) as err:
        send(tmp_path)
    assert "SECRET" not in str(err.value) and len(fake_http.calls) == 1


@pytest.mark.parametrize("status", [429, 500, 502])
def test_send_is_never_retried(fake_http, tmp_path, status):
    fake_http.add("POST", "/sendAudio", status=status, content=b"<html>x</html>")
    with pytest.raises(telegram.TelegramError, match=str(status)):
        send(tmp_path)
    assert len(fake_http.calls) == 1 and fake_http.sleeps == []
