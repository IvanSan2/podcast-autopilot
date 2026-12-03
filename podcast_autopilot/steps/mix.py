"""Mix step: join the voiced segments, lay background music under them and write episode.mp3."""
from pathlib import Path

from .. import audio
from ..episode import StepError
from .voice import voiced_segments

MAX_DRIFT_SECONDS = 2.0


def run(cfg, ep, project_dir: Path) -> None:
    segments = voiced_segments(ep)
    music = None
    if cfg.podcast.music:
        music = Path(project_dir) / cfg.podcast.music  # an absolute setting replaces the base
        if not music.is_file():
            raise StepError(f"music file not found: {music}")
    meta = ep.read_json("meta.json")
    out = ep.path("episode.mp3")
    try:
        expected = sum(audio.duration(p) for p in segments)
        audio.mix_episode(segments, music, out, title=meta["title"], artist=cfg.podcast.title)
        seconds = audio.duration(out)
    except audio.FfmpegError as e:
        out.unlink(missing_ok=True)
        raise StepError(f"mixing failed: {e}") from None
    if abs(seconds - expected) > MAX_DRIFT_SECONDS:
        out.unlink(missing_ok=True)
        raise StepError(f"episode is {seconds:.1f}s but its segments add up to {expected:.1f}s; "
                        "the result differs too much")
    ep.write_json("meta.json", {**meta, "seconds": seconds, "bytes": out.stat().st_size})
    ep.mark_built()
