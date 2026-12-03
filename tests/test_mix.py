import json
import re
import subprocess

import pytest

from podcast_autopilot import audio
from podcast_autopilot.episode import StepError
from podcast_autopilot.steps import mix
from conftest import make_config


def volume(path, which="mean") -> float:
    done = subprocess.run(["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                          capture_output=True, text=True)
    return float(re.search(rf"{which}_volume: (-?[\d.]+) dB", done.stderr).group(1))


def mean_volume(path) -> float:
    return volume(path)


def lavfi(path, source, seconds):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", source, "-t", str(seconds),
                    str(path)], check=True)
    return path


def title_tag(path) -> str:
    done = subprocess.run(["ffprobe", "-loglevel", "error", "-show_entries", "format_tags=title,artist",
                           "-of", "json", str(path)], capture_output=True, text=True)
    return json.loads(done.stdout)["format"]["tags"]


def test_speech_only(tmp_path, make_tone):
    parts = [make_tone(tmp_path / "a.wav", 2), make_tone(tmp_path / "b.mp3", 3)]
    out = tmp_path / "out dir é" / "episode.mp3"
    out.parent.mkdir()
    audio.mix_episode(parts, None, out, title="My Title", artist="My Show")
    assert audio.duration(out) == pytest.approx(5.0, abs=0.3)
    tags = title_tag(out)
    assert tags["title"] == "My Title" and tags["artist"] == "My Show"
    assert [p.name for p in out.parent.iterdir()] == ["episode.mp3"]


def test_music_shorter_is_looped(tmp_path, make_tone):
    speech = make_tone(tmp_path / "s.wav", 5)
    out = tmp_path / "episode.mp3"
    audio.mix_episode([speech], make_tone(tmp_path / "m.mp3", 1), out, title="t", artist="a")
    assert audio.duration(out) == pytest.approx(5.0, abs=0.3)


def test_music_longer_is_trimmed(tmp_path, make_tone):
    speech = make_tone(tmp_path / "s.wav", 5)
    out = tmp_path / "episode.mp3"
    audio.mix_episode([speech], make_tone(tmp_path / "m.mp3", 30), out, title="t", artist="a")
    assert audio.duration(out) == pytest.approx(5.0, abs=0.3)


def test_speech_level_not_reduced_by_music(tmp_path, make_tone):
    speech = make_tone(tmp_path / "s.wav", 5)
    music = make_tone(tmp_path / "m.mp3", 5)
    plain, mixed = tmp_path / "plain.mp3", tmp_path / "mixed.mp3"
    audio.mix_episode([speech], None, plain, title="t", artist="a")
    audio.mix_episode([speech], music, mixed, title="t", artist="a")
    assert mean_volume(mixed) >= mean_volume(plain) - 1


def test_music_is_in_the_mix_15_db_down(tmp_path, make_tone):
    silence = lavfi(tmp_path / "s.wav", "anullsrc=r=44100:cl=mono", 8)  # what is heard then is the music alone
    music = make_tone(tmp_path / "m.mp3", 8)
    out = tmp_path / "episode.mp3"
    audio.mix_episode([silence], music, out, title="t", artist="a", fade_seconds=0.1)
    assert mean_volume(out) == pytest.approx(mean_volume(music) - 15, abs=1.5)


def test_speech_and_music_together_do_not_clip(tmp_path, make_tone):
    speech = lavfi(tmp_path / "s.wav", "sine=frequency=300:sample_rate=44100,volume=8", 12)  # peaks at full scale
    music = lavfi(tmp_path / "m.mp3", "sine=frequency=440:sample_rate=44100,volume=8", 12)
    assert volume(speech, "max") == pytest.approx(0, abs=0.2)
    out = tmp_path / "episode.mp3"
    audio.mix_episode([speech], music, out, title="t", artist="a")
    assert volume(out, "max") < -0.3  # the limiter holds the peaks at 0.95; without it they reach full scale


def test_episode_shorter_than_fade(tmp_path, make_tone):
    out = tmp_path / "episode.mp3"
    audio.mix_episode([make_tone(tmp_path / "s.wav", 3)], make_tone(tmp_path / "m.mp3", 20), out,
                      title="t", artist="a")
    assert audio.duration(out) == pytest.approx(3.0, abs=0.3)


def test_size_budget(tmp_path, make_tone):
    out = tmp_path / "episode.mp3"
    audio.mix_episode([make_tone(tmp_path / "s.wav", 60)], make_tone(tmp_path / "m.mp3", 10), out,
                      title="t", artist="a")
    assert out.stat().st_size <= 1_000_000


def test_failed_mix_leaves_nothing(tmp_path):
    out = tmp_path / "episode.mp3"
    with pytest.raises(audio.FfmpegError):
        audio.mix_episode([tmp_path / "missing.wav"], None, out, title="t", artist="a")
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def voiced(ep, make_tone):
    ep.write_json("script.json", {"segments": [
        {"kind": "introduction", "turns": [{"speaker": "host1", "text": "Hello.", "direction": "d"}]},
        {"kind": "news", "turns": [{"speaker": "host2", "text": "News.", "direction": "d"}]}]})
    ep.write_json("meta.json", {"title": "Episode One", "description": "About things"})
    make_tone(ep.path("audio/00_introduction.wav"), 2)
    make_tone(ep.path("audio/01_news.mp3"), 3)
    return ep


def test_step_updates_meta_and_status(cfg, voiced, tmp_path):
    mix.run(cfg, voiced, tmp_path)
    meta = voiced.read_json("meta.json")
    assert meta["seconds"] == pytest.approx(5.0, abs=0.3)
    assert meta["bytes"] == voiced.path("episode.mp3").stat().st_size
    assert meta["title"] == "Episode One" and meta["description"] == "About things"
    assert voiced.state["status"] == "built"
    tags = title_tag(voiced.path("episode.mp3"))
    assert tags["title"] == "Episode One" and tags["artist"] == "Demo Podcast"


def test_step_mixes_music_from_project_dir(voiced, tmp_path, make_tone):
    cfg = make_config(podcast={"music": "assets/bed é.mp3"})
    make_tone(tmp_path / "assets" / "bed é.mp3", 4)
    mix.run(cfg, voiced, tmp_path)
    assert voiced.has("episode.mp3")


def test_step_missing_music_file_fails(voiced, tmp_path):
    cfg = make_config(podcast={"music": "nope.mp3"})
    with pytest.raises(StepError, match="nope.mp3"):
        mix.run(cfg, voiced, tmp_path)
    assert not voiced.has("episode.mp3")


def test_step_without_music_setting(cfg, voiced, tmp_path, monkeypatch):
    seen = []
    real = audio.mix_episode
    monkeypatch.setattr(audio, "mix_episode", lambda segs, music, out, **kw: (seen.append(music), real(segs, music, out, **kw)))
    assert cfg.podcast.music is None
    mix.run(cfg, voiced, tmp_path)
    assert seen == [None]


def test_duration_mismatch_fails(cfg, voiced, tmp_path, make_tone, monkeypatch):
    monkeypatch.setattr(audio, "mix_episode", lambda segs, music, out, **kw: make_tone(out, 12))
    with pytest.raises(StepError, match="differs"):
        mix.run(cfg, voiced, tmp_path)
    assert not voiced.has("episode.mp3")
    assert "seconds" not in voiced.read_json("meta.json")
