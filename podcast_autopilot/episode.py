"""The episode folder: step outputs, atomic writes and the episode's state."""
import json
import os
import re
import shutil
import time
from datetime import date, datetime
from pathlib import Path

STEPS = ("collect", "select", "script", "voice", "mix", "publish")

# What each step leaves in the folder; invalidate_from removes these.
_OUTPUTS = {
    "collect": ("items.json",),
    "select": ("selected.json",),
    "script": ("script", "script.json", "meta.json"),
    "voice": ("audio",),
    "mix": ("episode.mp3",),
}
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REPLACE_TRIES = 20  # 50 ms apart: a second in all


def _replace(tmp: Path, target: Path) -> None:
    """os.replace, patient with readers. On Windows a file that anything has open cannot be replaced, and the
    settings page reads this folder every two seconds while an episode is built."""
    for left in range(_REPLACE_TRIES - 1, -1, -1):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.05)


class StepError(Exception):
    pass


class AlreadyBuilt(StepError):
    """The day's episode is built already, so a run has nothing to do."""


class Episode:
    def __init__(self, dir: Path):
        self.dir = Path(dir)

    @classmethod
    def create(cls, root: Path, podcast_id: str, day: date, planned_for: datetime | None = None) -> "Episode":
        ep = cls(Path(root) / podcast_id / day.isoformat())
        if ep.dir.exists():
            raise StepError(f"episode folder already exists: {ep.dir}")
        ep.dir.mkdir(parents=True)
        ep._save_state({"day": day.isoformat(),
                        "planned_for": planned_for.isoformat() if planned_for else None,
                        "status": "building", "failed_step": None, "error": None})
        return ep

    def path(self, name: str) -> Path:
        return self.dir / name

    def has(self, name: str) -> bool:
        return self.path(name).exists()

    def read_json(self, name: str):
        return json.loads(self.path(name).read_text(encoding="utf-8"))

    def write_json(self, name: str, data) -> None:
        self.write_bytes(name, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))

    def write_bytes(self, name: str, data: bytes) -> None:
        target = self.path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.tmp")  # same directory, so os.replace stays atomic
        try:
            tmp.write_bytes(data)
            _replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    @property
    def state(self) -> dict:
        return self.read_json("state.json")

    def _save_state(self, state: dict) -> None:
        self.write_json("state.json", state)

    def _set(self, **changes) -> None:
        self._save_state({**self.state, **changes})

    def mark_failed(self, step: str, error: str) -> None:
        self._set(status="failed", failed_step=step, error=error)

    def mark_building(self) -> None:
        self._set(status="building", failed_step=None, error=None)

    def mark_built(self) -> None:
        self._set(status="built", failed_step=None, error=None)

    def mark_published(self) -> None:
        self._set(status="published", failed_step=None, error=None)

    def set_publish_error(self, error: str | None) -> None:
        """Remember why publishing failed (None forgets it); the status stays, the episode is still good."""
        self._set(failed_step="publish" if error else None, error=error)

    def mark_step_done(self, step: str) -> None:
        done = self.state.get("done", [])
        if step not in done:
            self._set(done=[*done, step])

    def step_done(self, step: str) -> bool:
        return step in self.state.get("done", [])

    def published_somewhere(self) -> bool:
        return self.has("published.json") and bool(self.read_json("published.json"))

    def invalidate_from(self, step: str) -> None:
        if step not in _OUTPUTS:
            raise ValueError(f"cannot invalidate from {step!r}; expected one of {tuple(_OUTPUTS)}")
        if self.state["status"] == "published" or self.published_somewhere():
            raise StepError("the episode is already published somewhere and cannot be rebuilt")
        # forget first: a crash during the removal must not leave a step marked done without its files
        self._set(done=[s for s in self.state.get("done", []) if s not in STEPS[STEPS.index(step):]])
        for name in (n for s in tuple(_OUTPUTS)[tuple(_OUTPUTS).index(step):] for n in _OUTPUTS[s]):
            p = self.path(name)
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink(missing_ok=True)
        self.mark_building()


def find_episode(root: Path, podcast_id: str, day: date) -> Episode | None:
    d = Path(root) / podcast_id / day.isoformat()
    return Episode(d) if d.is_dir() else None


def latest_episode(root: Path, podcast_id: str) -> Episode | None:
    base = Path(root) / podcast_id
    days = sorted(p for p in base.iterdir() if p.is_dir() and _DAY.match(p.name)) if base.is_dir() else []
    return Episode(days[-1]) if days else None
