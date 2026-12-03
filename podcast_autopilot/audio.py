"""Thin wrappers around ffmpeg and ffprobe; every call uses an argument list, never a shell."""
import os
import subprocess
from pathlib import Path


class FfmpegError(Exception):
    pass


class FfmpegMissing(FfmpegError):
    """The program could not be started at all."""


def _run(program: str, args: list[str]) -> str:
    cmd = [program, "-loglevel", "error", *args]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # pythonw: no console
    except OSError as e:
        raise FfmpegMissing(f"cannot run {program}: {e}") from None
    if done.returncode != 0:
        raise FfmpegError(f"{program} failed ({done.returncode}): {done.stderr.strip()[-500:]}")
    return done.stdout


def duration(path: Path) -> float:
    out = _run("ffprobe", ["-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
                           str(path)])
    try:
        return float(out.strip())
    except ValueError:
        raise FfmpegError(f"no duration for {path}") from None


def concat(parts: list[Path], out: Path) -> None:
    """Join the parts into out, re-encoding to out's format (.mp3 or .wav) at one sample rate."""
    if not parts:
        raise FfmpegError("nothing to join")
    args = ["-y"]
    for p in parts:
        args += ["-i", str(p)]
    norm = "".join(f"[{i}:a]aformat=sample_rates=44100:channel_layouts=mono[a{i}];" for i in range(len(parts)))
    joined = "".join(f"[a{i}]" for i in range(len(parts)))
    _run("ffmpeg", [*args, "-filter_complex", f"{norm}{joined}concat=n={len(parts)}:v=0:a=1[out]",
                    "-map", "[out]", str(out)])


def mix_episode(segments: list[Path], music: Path | None, out: Path, *, title: str, artist: str,
                music_db: float = -15.0, fade_seconds: float = 10.0, bitrate: str = "96k") -> None:
    """Join the segments, lay looped music under them and write an MP3 tagged with title and artist.

    The music is attenuated by music_db and fades out over the last fade_seconds (or the whole episode if shorter).
    Written beside out and moved into place only on success."""
    if not segments:
        raise FfmpegError("nothing to mix")
    total = sum(duration(p) for p in segments)
    fade = min(fade_seconds, total)
    args = ["-y"]
    for p in segments:
        args += ["-i", str(p)]
    n = len(segments)
    norm = "".join(f"[{i}:a]aformat=sample_rates=44100:channel_layouts=mono[a{i}];" for i in range(n))
    speech = "".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1"
    if music is None:
        graph = f"{norm}{speech}[out]"
    else:
        args += ["-stream_loop", "-1", "-i", str(music)]
        bed = (f"[{n}:a]aformat=sample_rates=44100:channel_layouts=mono,atrim=0:{total:.3f},volume={music_db}dB,"
               f"afade=t=out:st={total - fade:.3f}:d={fade:.3f}[bed]")
        # normalize=0: amix must not scale the speech down to make room for the music; the limiter then keeps
        # loud speech plus music under full scale (level=0: no automatic gain on top)
        graph = (f"{norm}{speech}[sp];{bed};"
                 "[sp][bed]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=0[out]")
    tmp = out.with_name(f".{out.name}.tmp.mp3")
    try:
        _run("ffmpeg", [*args, "-filter_complex", graph, "-map", "[out]", "-c:a", "libmp3lame", "-b:a", bitrate,
                        "-metadata", f"title={title}", "-metadata", f"artist={artist}", str(tmp)])
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
