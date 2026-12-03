"""What the settings page does, kept apart from the page so it can be tested without Streamlit.

Never import Streamlit here: the command line imports this module, and Streamlit is an optional extra."""
import hashlib
import os
import re
import shlex
import subprocess
import sys
import threading
from datetime import datetime, time
from pathlib import Path
from time import sleep

from . import catalog, openrouter, pipeline, schedule
from .config import Config, load_config, parse_config, save_config
from .episode import STEPS, latest_episode

WINDOWS = sys.platform == "win32"
# Shared by every browser tab of this server, keyed by the resolved settings file path.
_runs: dict[Path, subprocess.Popen] = {}
_sample_locks: dict[Path, threading.Lock] = {}
KEYS = ("OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN")
_LINES = {"sources.rss", "sources.telegram"}  # edited as one entry per line
_OPTIONAL = {"podcast.cover", "podcast.music", "podcast.preview_text",  # an empty field means "not set"
             "publish.site.repo_path", "publish.site.base_url", "publish.telegram.channel"}


def ui_command(config_path: Path) -> list[str]:
    """The command that serves the page for this settings file on this computer only, without usage statistics."""
    return [sys.executable, "-m", "streamlit", "run", str(Path(__file__).with_name("ui.py")),
            "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false",
            "--server.showEmailPrompt", "false",  # the first start would otherwise wait for an e-mail address
            "--", "--config", str(Path(config_path).absolute())]


class PickerError(Exception):
    """The file window could not be shown."""


def pick_file(kind: str, project_dir: Path) -> str | None:
    """Ask for a cover or music file in the system's own window, opened in the project folder; None after Cancel.

    The window runs in a process of its own (see file_dialog) and hands the path back as UTF-8. A window nobody
    answers is closed after ten minutes, so a hidden one cannot hold the page for good."""
    try:
        done = subprocess.run([sys.executable, "-m", "podcast_autopilot.file_dialog", kind, str(project_dir)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env={**os.environ, "PYTHONUTF8": "1"}, timeout=600)
    except subprocess.TimeoutExpired:
        raise PickerError("no file was chosen in ten minutes, so the file window was closed; "
                          "type the path instead") from None
    except OSError as err:
        raise PickerError(f"the file window could not be started ({err}); type the path instead") from err
    if done.returncode != 0:  # mostly: no Tk in this Python, or no screen to show a window on
        why = ((done.stderr or "").strip().splitlines() or ["no reason given"])[-1][:200]
        raise PickerError(f"the file window is not available here ({why}); type the path instead")
    return done.stdout.strip("\r\n") or None  # a file name may begin or end with a space


def settings_path(chosen: str, project_dir: Path) -> str:
    """How a chosen file is written in the settings: relative to the settings file when it lies in its folder."""
    path = Path(chosen).resolve()
    try:
        return path.relative_to(Path(project_dir).resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def key_status() -> dict[str, bool]:
    """Whether each key is set; the values themselves never leave this function."""
    return {name: bool(os.environ.get(name)) for name in KEYS}


def form_values(cfg: Config) -> dict:
    """The page's field values, keyed by the dotted path of the setting each one edits."""
    values = {}

    def walk(node, path):
        if isinstance(node, dict) or path == "hosts.":  # other lists (feeds, weekdays) are one field each
            for key, value in (node.items() if isinstance(node, dict) else enumerate(node)):
                walk(value, f"{path}{key}.")
        else:
            values[path[:-1]] = node

    walk(cfg.model_dump(mode="json"), "")
    for key in _LINES:
        values[key] = "\n".join(values[key])
    for key in _OPTIONAL:
        values[key] = values[key] or ""
    values["schedule.time"] = time.fromisoformat(values["schedule.time"])
    return values


def settings_from_form(saved: Config, values: dict) -> dict:
    """The saved settings with the page's field values laid over them, ready for parse_config."""
    data = saved.model_dump(mode="json")
    for key, value in values.items():
        if key in _LINES:
            value = [line.strip() for line in value.splitlines() if line.strip()]
        elif key in _OPTIONAL:
            value = value.strip() or None
        elif key == "schedule.time":
            value = value.strftime("%H:%M")
        elif key == "models.text":  # the list can hand back one of its own labels in place of an id
            value = catalog.text_model_id(value)
        *parents, last = key.split(".")
        node = data
        for part in parents:
            node = node[int(part)] if isinstance(node, list) else node[part]
        node[last] = value
    return data


def save_settings(data: dict, config_path: Path) -> tuple[Config, str | None]:
    """Validate and save; then register or remove the weekly task. Returns the saved settings and a problem text.

    ConfigError leaves the file untouched. A task that cannot be registered is saved as switched off and the
    earlier task, if any, is removed, so the file never says "off" while a task still runs. The task's name holds
    the podcast id, so a new id moves the task: the old one is removed first."""
    old = load_config(config_path)
    cfg = parse_config(data)
    save_config(cfg, config_path)
    renamed = schedule.task_name(cfg) != schedule.task_name(old)
    try:
        if old.schedule.enabled and (renamed or not cfg.schedule.enabled):
            schedule.unregister(old)
        if cfg.schedule.enabled and (renamed or cfg.schedule != old.schedule):
            schedule.register(cfg, config_path)
    except schedule.ScheduleError as err:
        if not cfg.schedule.enabled:
            return cfg, _stale_task(old, err)
        problem = f"the schedule could not be set up, so it was saved switched off: {err}"
        if old.schedule.enabled:  # the earlier task may still be registered and would keep running
            try:
                schedule.unregister(old)
            except schedule.ScheduleError as again:
                problem += ". Also, " + _stale_task(old, again)
        cfg = cfg.model_copy(update={"schedule": cfg.schedule.model_copy(update={"enabled": False})})
        save_config(cfg, config_path)
        return cfg, problem
    return cfg, None


def _stale_task(cfg: Config, err: Exception) -> str:
    return (f"the scheduled task {schedule.task_name(cfg)} may still exist and keep building episodes; "
            f"remove it in Windows Task Scheduler ({err})")


def cron_line(cfg: Config, config_path: Path) -> str:
    """The crontab line that does what the Windows task does; cron cannot skip weeks, so every_weeks is left out."""
    hours, minutes = cfg.schedule.time.split(":")
    days = ",".join(d for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") if d in cfg.schedule.weekdays)
    config = Path(config_path).absolute()
    return (f"{int(minutes)} {int(hours)} * * {days} cd {shlex.quote(str(config.parent))} && "
            f"{shlex.quote(sys.executable)} -m podcast_autopilot run --config {shlex.quote(str(config))}")


def preview_path(cfg: Config, project_dir: Path, host_index: int) -> Path:
    """Where the voice preview of this host, model and phrase is cached."""
    dialogue = cfg.models.voice_mode == "dialogue"
    model = cfg.models.voice_dialogue if dialogue else cfg.models.voice_per_line
    voices = cfg.hosts[host_index].voices
    voice = voices.dialogue if dialogue else voices.per_line
    phrase = hashlib.sha256(cfg.podcast.preview_phrase.encode("utf-8")).hexdigest()[:16]
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{model}--{voice}--{phrase}")
    return Path(project_dir) / "cache" / "voices" / f"{name}.{'wav' if dialogue else 'mp3'}"


_LOCALE = re.compile("[a-z]{2,3}[-_][a-z]{2}[-_]")  # ru-RU-Grant; not Kore, not voice_3150, not af_alloy


def _speaks(voice: str, language: str) -> bool:
    return voice.lower().startswith((f"{language}-", f"{language}_"))


def language_gap(voices: list[str], language: str) -> bool:
    """Whether the model's voice names begin with a locale, as in ru-RU-Grant, and none with this language.

    Only that clear form counts: a short prefix alone can mean anything (af_alloy is an American female voice)."""
    tagged = [voice for voice in voices if _LOCALE.match(voice.lower())]
    return bool(tagged) and not any(_speaks(voice, language) for voice in tagged)


def host_voices(voices: list[str], language: str, wanted: list[str]) -> list[str]:
    """The hosts' voices for a speech model: each wanted voice the model has, and for the others one it does have.

    A replacement is a voice no host uses yet, while the model has one, and of the podcast's language first
    where the names begin with a language, as in ru-RU-Grant. Without a list of voices nothing can be chosen and
    the wanted ones come back."""
    if not voices:
        return list(wanted)
    marked = [voice for voice in voices if _speaks(voice, language)]
    pool = [*marked, *(voice for voice in voices if voice not in marked)]
    chosen = [voice if voice in voices else None for voice in wanted]
    for i, voice in enumerate(chosen):
        if voice is None:
            chosen[i] = next((free for free in pool if free not in chosen), pool[0])
    return chosen


def preview_voice(cfg: Config, project_dir: Path, host_index: int) -> Path:
    """The host's voice saying the preview phrase; a paid speech call only when it is not cached yet.

    One voice goes as a string with `voice` in both modes: the dialogue model refuses a list with one speaker."""
    path = preview_path(cfg, project_dir, host_index)
    if path.exists():
        return path
    dialogue = cfg.models.voice_mode == "dialogue"
    voices = cfg.hosts[host_index].voices
    data = openrouter.speech(cfg.models.voice_dialogue if dialogue else cfg.models.voice_per_line,
                             cfg.podcast.preview_phrase, voice=voices.dialogue if dialogue else voices.per_line,
                             response_format=path.suffix[1:])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def latest_name(project_dir: Path, podcast_id: str) -> str:
    """How the Publish confirmation names the episode that publish takes: the latest one, which may be weeks old."""
    ep = latest_episode(Path(project_dir) / "episodes", podcast_id)
    if ep is None:
        return "the latest built episode"
    title = ep.read_json("meta.json")["title"] if ep.has("meta.json") else "no title yet"
    return f"the episode of {ep.dir.name} ({title})"


def clock(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


_STEP_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \S+ \S+ (\w+) (started|done)")


def _step_times(lines: list[str]) -> tuple[dict[str, float], dict[str, datetime]]:
    """From the run log: how long each finished step took in its latest attempt, and when the open ones began."""
    took, began = {}, {}
    for line in lines:
        if found := _STEP_LINE.fullmatch(line):
            at = datetime.strptime(found[1], "%Y-%m-%d %H:%M:%S")
            if found[3] == "started":
                began[found[2]] = at
                took.pop(found[2], None)
            elif found[2] in began:
                took[found[2]] = (at - began.pop(found[2])).total_seconds()
    return took, began


def _listed(ep, name: str) -> int | None:
    """How many entries a JSON list of the episode has, or None while it is not there."""
    try:
        return len(ep.read_json(name)) if ep.has(name) else None
    except (OSError, ValueError, TypeError):
        return None


def _state(ep) -> dict:
    """The episode's state, with a moment's patience: the run may be replacing the file right now."""
    for left in (2, 1, 0):
        try:
            return ep.state
        except (OSError, ValueError):
            if not left:
                raise
            sleep(0.02)


def _changed(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:  # not there, or gone since it was listed
        return None


def _written(folder: Path) -> int:
    """Finished segment files, NN_<kind>.<ext>; a file still being written has another name."""
    return sum(1 for p in folder.glob("[0-9][0-9]_*") if p.is_file()) if folder.is_dir() else 0


def episode_progress(project_dir: Path, podcast_id: str, *, expected: int, now: datetime | None = None) -> dict | None:
    """Where the latest episode stands, read from its folder alone, so a run started anywhere can be followed.

    One row per step: done, running, failed or pending, with a detail and the seconds it took or has taken.
    expected is the number of segments to assume until the stories are chosen. fraction covers the build, collect
    to mix. seconds is the time worked, without the pauses between attempts. idle is how long nothing has
    been written to the folder: an episode left "building" by a run that died keeps growing it, but so does a
    live run during one long model call."""
    ep = latest_episode(Path(project_dir) / "episodes", podcast_id)
    if ep is None:
        return None
    now = now or datetime.now()
    state = _state(ep)
    try:
        log = [line for line in ep.path("run.log").read_text(encoding="utf-8", errors="replace").splitlines()
               if line.strip()]
    except OSError:
        log = []
    took, began = _step_times(log)
    stories = _listed(ep, "selected.json")
    segments = expected if stories is None else stories + 3  # the stories, the introduction, the conclusion, the outro
    counts = {"script": _written(ep.path("script")), "voice": _written(ep.path("audio"))}
    building = state.get("status") == "building"
    rows, units, current = [], 0.0, None
    for step in STEPS:
        row = {"step": step, "state": "pending", "detail": "", "seconds": None}
        if step in state.get("done", []):
            row.update(state="done", seconds=took.get(step))
            units += segments if step in counts else 1
            if step == "collect" and (found := _listed(ep, "items.json")) is not None:
                row["detail"] = f"{found} news items"
            elif step == "select" and stories is not None:
                row["detail"] = f"{stories} stories"
            elif step in counts:
                row["detail"] = f"{counts[step]} segments"
            elif step == "mix":
                try:
                    row["detail"] = f"{clock(ep.read_json('meta.json')['seconds'])} of audio"
                except (OSError, ValueError, KeyError, TypeError):
                    pass  # no meta.json, or one without the length
        elif step == state.get("failed_step"):
            row.update(state="failed", detail=state.get("error") or "")
        elif building and current is None:
            current = step
            row.update(state="running",
                       seconds=max(0.0, (now - began[step]).total_seconds()) if step in began else None)
            if step in counts:
                units += min(counts[step], segments)
                row["detail"] = f"segment {min(counts[step] + 1, segments)} of {segments}"
        rows.append(row)
    # A file written or replaced in a folder changes that folder's own time.
    stamps = [at for at in map(_changed, (ep.dir, ep.path("run.log"), ep.path("script"), ep.path("audio")))
              if at is not None]
    return {"day": ep.dir.name, "status": state.get("status"), "rows": rows,
            "fraction": min(1.0, units / (3 + 2 * segments)),  # collect, select and mix count one each
            "seconds": sum(row["seconds"] or 0 for row in rows),
            "idle": max(0.0, now.timestamp() - max(stamps)) if stamps else 0.0,
            "log": log[-12:]}


def _log(config_path: Path) -> Path:
    return Path(config_path).absolute().parent / "cache" / "last-run.log"


def start_run(config_path: Path, command: str = "run") -> subprocess.Popen:
    """Start `python -m podcast_autopilot <command>` on its own: no console window, and it outlives the page.

    command is "run" or "publish". Its output goes to cache/last-run.log, started afresh each time, and every
    tab of this server sees the process through last_run."""
    config = Path(config_path).absolute()
    if sys.platform == "win32":
        detach = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        detach = {"start_new_session": True}
    log = _log(config)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "wb") as out:  # the child keeps its own handle
        process = subprocess.Popen([sys.executable, "-m", "podcast_autopilot", command, "--config", str(config)],
                                   cwd=config.parent, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, **detach)
    _runs[config.resolve()] = process
    return process


def last_run(config_path: Path) -> dict | None:
    """The run this server last started for the settings file: running, done, or failed with the log's last line."""
    process = _runs.get(Path(config_path).resolve())
    if process is None:
        return None
    code = process.poll()
    if code is None:
        return {"state": "running", "detail": ""}
    if code == 0:
        return {"state": "done", "detail": ""}
    try:
        lines = [line.strip() for line in _log(config_path).read_text(encoding="utf-8", errors="replace").splitlines()
                 if line.strip()]
    except OSError:
        lines = []
    # the command line prints one redacted "error: ..." line; a crash ends with its exception line
    detail = pipeline._redact(lines[-1].removeprefix("error: ")) if lines else f"exit code {code}"
    return {"state": "failed", "detail": detail}


def may_start(config_path: Path, command: str, pending: str | None) -> bool:
    """Whether a confirmed click may start command: the confirmation is for it and no page-started run is going.

    shortcut: the check and the start are not atomic, so two tabs confirming in the same instant could both
    start; the pipeline's own lock (a later task) closes that."""
    run = last_run(config_path)
    return pending == command and (run is None or run["state"] != "running")


def sample_lock(config_path: Path) -> threading.Lock:
    """Held while a sample of this settings file is made. A click that arrives meanwhile, from this tab or
    another, starts a new script run in parallel, and it must not pay for a second sample."""
    return _sample_locks.setdefault(Path(config_path).resolve(), threading.Lock())
