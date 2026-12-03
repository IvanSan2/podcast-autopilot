import subprocess

import pytest

from podcast_autopilot import audio


def test_ffmpeg_runs_without_a_window(monkeypatch, tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "1.5\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert audio.duration(tmp_path / "a.wav") == 1.5
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)  # pythonw has no console to share


def test_duration(tmp_path, make_tone):
    assert audio.duration(make_tone(tmp_path / "a.wav", 2)) == pytest.approx(2.0, abs=0.1)


def test_concat_in_dir_with_space_and_cyrillic(tmp_path, make_tone):
    d = tmp_path / "my dir ё"
    out = d / "joined ё.mp3"
    audio.concat([make_tone(d / "a ё.mp3", 1), make_tone(d / "b.wav", 2)], out)
    assert audio.duration(out) == pytest.approx(3.0, abs=0.2)


def test_unreadable_file_raises_ffmpeg_error(tmp_path, make_tone):
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not audio")
    with pytest.raises(audio.FfmpegError):
        audio.duration(bad)
    with pytest.raises(audio.FfmpegError):
        audio.concat([bad], tmp_path / "out.mp3")
