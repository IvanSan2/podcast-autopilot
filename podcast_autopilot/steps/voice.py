"""Voice step: one audio file per script segment, in dialogue or per-line mode."""
import os
from pathlib import Path

from .. import audio, openrouter
from ..episode import StepError

CHARS_PER_SECOND = 13.5


def check_audio(path: Path, chars: int) -> None:
    """Fail on an unreadable file or one clearly shorter than its text needs.

    FfmpegMissing is not a verdict on the file and propagates."""
    try:
        seconds = audio.duration(path)
    except audio.FfmpegMissing:
        raise
    except audio.FfmpegError as e:
        raise StepError(f"unreadable audio {path.name}: {e}") from None
    if seconds < 0.4 * chars / CHARS_PER_SECOND:
        raise StepError(f"audio {path.name} is {seconds:.1f}s for {chars} characters; it looks cut off")


def voice_segment(cfg, turns: list[dict], out_stem: Path) -> Path:
    dialogue = cfg.models.voice_mode == "dialogue"
    final = out_stem.with_name(out_stem.name + (".wav" if dialogue else ".mp3"))
    tmp = final.with_name(f".{final.name}.tmp{final.suffix}")
    parts = [final.with_name(f".{final.name}.part{i}.mp3") for i in range(len(turns))]
    final.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dialogue:
            voices = {_host(cfg, t).voices.dialogue for t in turns}
            if len(voices) == 1:  # the dialogue model refuses a list with a single speaker
                tmp.write_bytes(openrouter.speech(cfg.models.voice_dialogue, "\n".join(t["text"] for t in turns),
                                                  voice=voices.pop(), response_format="wav"))
            else:
                tmp.write_bytes(openrouter.speech(
                    cfg.models.voice_dialogue,
                    [{"text": t["text"], "voice": _host(cfg, t).voices.dialogue, "instructions": t["direction"]}
                     for t in turns],
                    response_format="wav"))
        else:
            for part, t in zip(parts, turns):
                part.write_bytes(openrouter.speech(cfg.models.voice_per_line, t["text"],
                                                   voice=_host(cfg, t).voices.per_line, response_format="mp3"))
            audio.concat(parts, tmp)
        check_audio(tmp, sum(len(t["text"]) for t in turns))
        os.replace(tmp, final)
    except openrouter.OpenRouterError as e:
        raise StepError(f"speech failed for {final.name}: {e}") from None
    except audio.FfmpegError as e:
        raise StepError(f"joining {final.name} failed: {e}") from None
    finally:
        for p in (tmp, *parts):
            p.unlink(missing_ok=True)
    return final


def _host(cfg, turn: dict):
    return cfg.hosts[0 if turn["speaker"] == "host1" else 1]


def _find_audio(stem: Path, chars: int) -> tuple[Path | None, list[Path]]:
    """The first existing stem.wav/.mp3 that passes check_audio, and the existing ones that failed."""
    bad = []
    for p in (stem.with_name(stem.name + e) for e in (".wav", ".mp3")):
        if not p.exists():
            continue
        try:
            check_audio(p, chars)
            return p, bad
        except StepError:
            bad.append(p)
        except audio.FfmpegMissing as e:
            raise StepError(f"cannot check existing audio: {e}") from None
    return None, bad


def _segments(ep):
    for i, seg in enumerate(ep.read_json("script.json")["segments"]):
        yield (ep.path("audio") / f"{i:02d}_{seg['kind']}", seg["turns"],
               sum(len(t["text"]) for t in seg["turns"]))


def voiced_segments(ep) -> list[Path]:
    """One good audio file per script segment, in order; StepError names the first segment that has none."""
    files = []
    for stem, _, chars in _segments(ep):
        good, _ = _find_audio(stem, chars)
        if good is None:
            raise StepError(f"no usable audio for segment {stem.name}")
        files.append(good)
    return files


def run(cfg, ep, project_dir) -> None:
    for stem, turns, chars in _segments(ep):
        good, bad = _find_audio(stem, chars)
        if good is None:
            new = voice_segment(cfg, turns, stem)
            for p in bad:  # only now that the replacement is in place
                if p != new:
                    p.unlink()
