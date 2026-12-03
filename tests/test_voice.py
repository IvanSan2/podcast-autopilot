import pytest

from podcast_autopilot import audio
from podcast_autopilot.episode import StepError
from podcast_autopilot.steps import voice
from conftest import make_config

SCRIPT = {"segments": [
    {"kind": "introduction", "turns": [
        {"speaker": "host1", "text": "Hello and welcome.", "direction": "warm"},
        {"speaker": "host2", "text": "Glad to be here.", "direction": "cheerful"},
        {"speaker": "host1", "text": "Let us begin.", "direction": "calm"}]},
    {"kind": "news", "turns": [
        {"speaker": "host2", "text": "First story today.", "direction": "serious"},
        {"speaker": "host1", "text": "Tell me more.", "direction": "curious"}]},
]}


@pytest.fixture
def scripted(ep):
    ep.write_json("script.json", SCRIPT)
    return ep


def test_dialogue_mode(cfg, scripted, fake_speech, tmp_path):
    voice.run(cfg, scripted, tmp_path)
    assert len(fake_speech.calls) == 2
    first = fake_speech.calls[0]
    assert first["model"] == cfg.models.voice_dialogue and first["response_format"] == "wav"
    assert first["input"][0] == {"text": "Hello and welcome.", "voice": cfg.hosts[0].voices.dialogue,
                                 "instructions": "warm"}
    assert [i["voice"] for i in first["input"]] == [cfg.hosts[0].voices.dialogue, cfg.hosts[1].voices.dialogue,
                                                    cfg.hosts[0].voices.dialogue]
    assert scripted.has("audio/00_introduction.wav") and scripted.has("audio/01_news.wav")


def test_single_voice_segment_uses_single_voice_form(cfg, tmp_path, fake_speech):
    turns = [{"speaker": "host1", "text": "First line.", "direction": "warm"},
             {"speaker": "host1", "text": "Second line.", "direction": "calm"}]
    out = voice.voice_segment(cfg, turns, tmp_path / "00_news")
    assert fake_speech.calls == [{"model": cfg.models.voice_dialogue, "input": "First line.\nSecond line.",
                                  "voice": cfg.hosts[0].voices.dialogue, "response_format": "wav"}]
    assert out == tmp_path / "00_news.wav" and out.exists()


def test_shared_voice_uses_single_voice_form(tmp_path, fake_speech):
    cfg = make_config(hosts=[{"name": "Ann", "voices": {"dialogue": "Kore", "per_line": "jessica"}},
                             {"name": "Bob", "voices": {"dialogue": "Kore", "per_line": "liam"}}])
    voice.voice_segment(cfg, SCRIPT["segments"][1]["turns"], tmp_path / "01_news")
    assert fake_speech.calls == [{"model": cfg.models.voice_dialogue, "input": "First story today.\nTell me more.",
                                  "voice": "Kore", "response_format": "wav"}]


def test_two_voices_still_use_the_list_form(cfg, tmp_path, fake_speech):
    voice.voice_segment(cfg, SCRIPT["segments"][1]["turns"], tmp_path / "01_news")
    assert fake_speech.calls == [{"model": cfg.models.voice_dialogue, "voice": None, "response_format": "wav",
                                  "input": [{"text": "First story today.", "voice": "Puck", "instructions": "serious"},
                                            {"text": "Tell me more.", "voice": "Kore", "instructions": "curious"}]}]


def test_per_line_mode(scripted, fake_speech, tmp_path):
    cfg = make_config(models={"voice_mode": "per_line"})
    fake_speech.seconds = 2.0
    voice.run(cfg, scripted, tmp_path)
    assert len(fake_speech.calls) == 5
    assert {c["response_format"] for c in fake_speech.calls} == {"mp3"}
    assert all(c["model"] == cfg.models.voice_per_line for c in fake_speech.calls)
    assert [c["voice"] for c in fake_speech.calls[:3]] == ["jessica", "liam", "jessica"]
    assert fake_speech.calls[0]["input"] == "Hello and welcome."
    assert audio.duration(scripted.path("audio/00_introduction.mp3")) == pytest.approx(6.0, abs=0.4)
    assert not list(scripted.path("audio").glob(".*"))


def test_existing_segments_skipped(cfg, scripted, fake_speech, make_tone, tmp_path):
    make_tone(scripted.path("audio/00_introduction.wav"), 20)
    voice.run(cfg, scripted, tmp_path)
    assert len(fake_speech.calls) == 1
    assert fake_speech.calls[0]["input"][0]["text"] == "First story today."


def test_broken_existing_segment_is_voiced_again(cfg, scripted, fake_speech):
    scripted.write_bytes("audio/00_introduction.wav", b"junk")
    voice.run(cfg, scripted, None)
    assert len(fake_speech.calls) == 2
    voice.check_audio(scripted.path("audio/00_introduction.wav"), 10)


def test_missing_ffprobe_keeps_existing_segment(cfg, scripted, fake_speech, make_tone, monkeypatch):
    old = make_tone(scripted.path("audio/00_introduction.wav"), 20)
    before = old.read_bytes()

    def no_tool(path):
        raise audio.FfmpegMissing("cannot run ffprobe")
    monkeypatch.setattr(audio, "duration", no_tool)
    with pytest.raises(StepError, match="ffprobe"):
        voice.run(cfg, scripted, None)
    assert old.read_bytes() == before and fake_speech.calls == []


def test_failed_revoice_keeps_old_file(cfg, scripted, fake_speech, make_tone):
    old = make_tone(scripted.path("audio/00_introduction.wav"), 0.5)
    before = old.read_bytes()
    fake_speech.fail_on = {0}
    with pytest.raises(StepError):
        voice.run(cfg, scripted, None)
    assert old.read_bytes() == before


def test_short_existing_segment_is_replaced(cfg, scripted, fake_speech, make_tone):
    old = make_tone(scripted.path("audio/00_introduction.wav"), 0.5)
    before = old.read_bytes()
    voice.run(cfg, scripted, None)
    assert old.read_bytes() != before
    voice.check_audio(old, 45)


def test_stale_file_of_other_extension_removed_after_replacement(scripted, fake_speech, make_tone):
    cfg = make_config(models={"voice_mode": "per_line"})
    stale = make_tone(scripted.path("audio/00_introduction.wav"), 0.5)
    voice.run(cfg, scripted, None)
    assert not stale.exists() and scripted.has("audio/00_introduction.mp3")


def test_check_audio_judges_the_file(tmp_path, make_tone):
    empty = tmp_path / "empty.wav"
    empty.write_bytes(b"")
    with pytest.raises(StepError):
        voice.check_audio(empty, 10)
    with pytest.raises(StepError):
        voice.check_audio(make_tone(tmp_path / "short.wav", 0.5), 1000)
    voice.check_audio(make_tone(tmp_path / "ok.wav", 5), 100)


def test_short_audio_fails(cfg, ep, fake_speech, tmp_path):
    fake_speech.seconds = 0.5
    ep.write_json("script.json", {"segments": [{"kind": "news", "turns": [
        {"speaker": "host1", "text": "x" * 1000, "direction": "d"}]}]})
    with pytest.raises(StepError):
        voice.run(cfg, ep, tmp_path)
    assert not list(ep.path("audio").glob("*"))


def test_speech_error_fails_step(scripted, fake_speech, tmp_path):
    cfg = make_config(models={"voice_mode": "per_line"})
    fake_speech.fail_on = {2}
    with pytest.raises(StepError):
        voice.run(cfg, scripted, tmp_path)
    assert not list(scripted.path("audio").glob("*"))


def test_voiced_segments_prefers_the_file_that_passes(scripted, make_tone):
    make_tone(scripted.path("audio/00_introduction.wav"), 0.5)
    good = make_tone(scripted.path("audio/00_introduction.mp3"), 10)
    make_tone(scripted.path("audio/01_news.wav"), 10)
    assert voice.voiced_segments(scripted) == [good, scripted.path("audio/01_news.wav")]


def test_voiced_segments_missing_segment_is_named(scripted, make_tone):
    make_tone(scripted.path("audio/00_introduction.wav"), 10)
    with pytest.raises(StepError, match="01_news"):
        voice.voiced_segments(scripted)
