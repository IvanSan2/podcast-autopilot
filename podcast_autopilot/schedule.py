"""The weekly Windows task and the "ask before building a missed episode" rule.

Checked against Microsoft Learn (ScheduledTasks module):
  New-ScheduledTaskAction   -Execute, -Argument, -WorkingDirectory
  New-ScheduledTaskTrigger  -Weekly -WeeksInterval <uint> -DaysOfWeek <DayOfWeek[]> -At <DateTime>
  New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  Register-ScheduledTask    -TaskName -Action -Trigger -Settings -Force
  Unregister-ScheduledTask  -TaskName -Confirm:$false
All times are local wall-clock time, the same clock the task uses. The defaults would not start the task on
battery and would kill it, mid-build, when the laptop is unplugged.
"""
import json
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path, PureWindowsPath
from typing import Literal

from . import pipeline
from .episode import AlreadyBuilt, Episode, StepError

TITLE = "Podcast Autopilot"
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class ScheduleError(Exception):
    pass


def task_name(cfg) -> str:
    return "PodcastAutopilot-" + cfg.podcast.id


def last_planned(sched, now: datetime) -> datetime | None:
    """The latest planned moment not after now, looking back at most seven days. every_weeks is ignored."""
    at = time.fromisoformat(sched.time)
    wanted = {_DAYS.index(d) for d in sched.weekdays}
    for back in range(8):
        day = now.date() - timedelta(days=back)
        if day.weekday() in wanted and datetime.combine(day, at) <= now:
            return datetime.combine(day, at)
    return None


def decide(now: datetime, planned: datetime | None, handled: bool,
           grace: timedelta = timedelta(minutes=15)) -> Literal["exit", "run", "ask"]:
    if handled or planned is None:
        return "exit"
    return "run" if now - planned <= grace else "ask"


def _q(text) -> str:
    return "'" + str(text).replace("'", "''") + "'"  # a PowerShell single-quoted string


def register_command(cfg, config_path: Path, python: Path) -> str:
    # Through str: Python 3.11 builds a Windows path from the parts of another path object and drops the root
    # of a drive when that object is not a Windows path.
    config = PureWindowsPath(str(Path(config_path).absolute()))
    pythonw = PureWindowsPath(str(python)).with_name("pythonw.exe")
    sched = cfg.schedule
    days = ",".join(_NAMES[_DAYS.index(d)] for d in sorted(set(sched.weekdays), key=_DAYS.index))
    argument = f'-m podcast_autopilot run --scheduled --config "{config}"'
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$action = New-ScheduledTaskAction -Execute {_q(pythonw)} -Argument {_q(argument)}"
        f" -WorkingDirectory {_q(config.parent)}",
        f"$trigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval {sched.every_weeks}"
        f" -DaysOfWeek {days} -At {sched.time}",
        "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries"
        " -DontStopIfGoingOnBatteries",
        f"Register-ScheduledTask -TaskName {_q(task_name(cfg))} -Action $action -Trigger $trigger"
        " -Settings $settings -Force | Out-Null",
    ])


def _powershell(script: str) -> None:
    if sys.platform != "win32":
        raise ScheduleError("the schedule uses the Windows Task Scheduler; on this system set up cron yourself "
                            "to run: python -m podcast_autopilot run")
    # PowerShell writes its errors in the console code page, localized on a non-English Windows
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, encoding="oem", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ScheduleError("PowerShell failed: " + " ".join(result.stderr.split())[-500:])


def register(cfg, config_path: Path) -> None:
    _powershell(register_command(cfg, config_path, Path(sys.executable)))


def unregister(cfg) -> None:
    _powershell(f"Unregister-ScheduledTask -TaskName {_q(task_name(cfg))} -Confirm:$false"
                " -ErrorAction SilentlyContinue")  # a task that is not there is fine


def _message_box(title: str, text: str, flags: int) -> int:
    if sys.platform != "win32":
        raise ScheduleError("message boxes need Windows")
    import ctypes
    answer = ctypes.windll.user32.MessageBoxW(None, text, title, flags | 0x10000 | 0x40000)  # default desktop, topmost
    if answer == 0:  # not shown at all: must not count as a No
        raise ScheduleError("the message box could not be shown")
    return answer


def ask_yes_no(title: str, text: str) -> bool:
    return _message_box(title, text, 0x4 | 0x20) == 6  # MB_YESNO | MB_ICONQUESTION; IDYES


def notify(title: str, text: str) -> None:
    _message_box(title, text, 0x0 | 0x30)  # MB_OK | MB_ICONWARNING


def _handled(cfg, root: Path, planned: datetime) -> bool:
    base = root / cfg.podcast.id
    skipped = base / "skipped.json"
    if skipped.exists() and planned.isoformat() in json.loads(skipped.read_text(encoding="utf-8")):
        return True
    for folder in sorted(base.iterdir()) if base.is_dir() else []:
        if not (folder / "state.json").exists():
            continue
        state = Episode(folder).state
        if state["status"] in ("built", "published") and (
                state["day"] == planned.date().isoformat() or state.get("planned_for") == planned.isoformat()):
            return True
    return False


def fail(text: str) -> int:
    """Show a failure in a message box (a scheduled run has no console) and return the exit code 1."""
    try:
        notify(TITLE, " ".join(pipeline._redact(text).split()))
    except Exception:
        pass  # no desktop to show it on; the exit code still says it failed
    return 1


def run_scheduled(cfg, config_path: Path, *, now: datetime | None = None) -> int:
    try:
        return _run_scheduled(cfg, config_path, now or datetime.now())
    except StepError as err:
        return fail("The scheduled episode failed: " + str(err))
    except Exception as err:  # unreadable state, a network or OS error: the owner must hear about it
        return fail(f"The scheduled run crashed: {type(err).__name__}: {err}")


def _run_scheduled(cfg, config_path: Path, now: datetime) -> int:
    planned = last_planned(cfg.schedule, now) if cfg.schedule.enabled else None
    project_dir = Path(config_path).parent
    root = project_dir / "episodes"
    action = decide(now, planned, planned is not None and _handled(cfg, root, planned))
    if action == "exit":
        return 0
    if action == "ask":
        if not ask_yes_no(TITLE, f"The episode planned for {planned.date().isoformat()} was not built because "
                                 "the computer was off. Build it now?"):
            base = Episode(root / cfg.podcast.id)  # its write_json is atomic
            old = base.read_json("skipped.json") if base.has("skipped.json") else []
            base.write_json("skipped.json", old + [planned.isoformat()])
            return 0
    try:
        pipeline.run_episode(cfg, project_dir, today=now.date(), planned_for=planned)
    except AlreadyBuilt:
        pass
    return 0
