import ctypes
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from podcast_autopilot import pipeline, schedule
from podcast_autopilot.episode import AlreadyBuilt, Episode, StepError
from conftest import make_config

SUN_8 = datetime(2026, 12, 6, 8, 0)


def enabled_cfg(**kw):
    return make_config(schedule={"enabled": True, "weekdays": ["sun"], "time": "08:00", **kw})


def sched(**kw):
    return enabled_cfg(**kw).schedule


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Fakes run_episode, ask_yes_no and notify; no real window, no real build."""
    w = SimpleNamespace(runs=[], asks=[], notes=[], answer=True, error=None,
                        config=tmp_path / "config.yaml", root=tmp_path / "episodes")

    def run_episode(cfg, project_dir, *, today, planned_for=None, **kw):
        w.runs.append({"project_dir": project_dir, "today": today, "planned_for": planned_for})
        if w.error:
            raise w.error

    monkeypatch.setattr(pipeline, "run_episode", run_episode)
    monkeypatch.setattr(schedule, "ask_yes_no", lambda title, text: w.asks.append((title, text)) or w.answer)
    monkeypatch.setattr(schedule, "notify", lambda title, text: w.notes.append((title, text)))
    return w


def test_last_planned():
    s = sched()
    assert schedule.last_planned(s, datetime(2026, 12, 7, 9, 0)) == SUN_8
    assert schedule.last_planned(s, datetime(2026, 12, 6, 7, 59)) == datetime(2026, 11, 29, 8, 0)
    assert schedule.last_planned(s, SUN_8) == SUN_8
    assert schedule.last_planned(sched().model_copy(update={"weekdays": []}), SUN_8) is None  # unvalidated


def test_decide():
    late = lambda m: SUN_8 + timedelta(minutes=m)
    assert schedule.decide(late(1), SUN_8, True) == "exit"
    assert schedule.decide(late(1), None, False) == "exit"
    assert schedule.decide(late(10), SUN_8, False) == "run"
    assert schedule.decide(late(15), SUN_8, False) == "run"
    assert schedule.decide(late(180), SUN_8, False) == "ask"


def test_register_command():
    cfg = enabled_cfg(every_weeks=2)
    config = Path("C:/My Docs/it's/config.yaml")
    text = schedule.register_command(cfg, config, Path("C:/Py thon/.venv/Scripts/python.exe"))
    for part in ["-StartWhenAvailable", "-WeeksInterval 2", "-DaysOfWeek Sunday", "-At 08:00",
                 "'PodcastAutopilot-demo'", "pythonw.exe", "--scheduled", "-Force", "-WorkingDirectory",
                 "-AllowStartIfOnBatteries", "-DontStopIfGoingOnBatteries"]:
        assert part in text
    assert "'C:\\Py thon\\.venv\\Scripts\\pythonw.exe'" in text
    assert "C:\\My Docs\\it''s" in text
    assert schedule.task_name(cfg) == "PodcastAutopilot-demo"
    multi = schedule.register_command(enabled_cfg(weekdays=["mon", "fri"]), config, Path("python.exe"))
    assert "-DaysOfWeek Monday,Friday" in multi


def test_on_time_runs(world):
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(minutes=5)) == 0
    assert [r["planned_for"] for r in world.runs] == [SUN_8]
    assert world.runs[0]["project_dir"] == world.config.parent and world.runs[0]["today"] == date(2026, 12, 6)
    assert not world.asks and not world.notes


def test_disabled_or_empty_does_nothing(world):
    assert schedule.run_scheduled(make_config(), world.config, now=SUN_8) == 0
    cfg = enabled_cfg()  # validation now refuses an enabled schedule without days; the run still copes with one
    empty = cfg.model_copy(update={"schedule": cfg.schedule.model_copy(update={"weekdays": []})})
    assert schedule.run_scheduled(empty, world.config, now=SUN_8) == 0
    assert not world.runs and not world.asks


def test_late_asks_and_no_is_remembered(world):
    world.answer = False
    now = SUN_8 + timedelta(hours=3)
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=now) == 0
    assert world.asks == [("Podcast Autopilot", "The episode planned for 2026-12-06 was not built because "
                                                "the computer was off. Build it now?")]
    assert not world.runs
    assert json.loads((world.root / "demo" / "skipped.json").read_text()) == [SUN_8.isoformat()]
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=now + timedelta(hours=1)) == 0
    assert len(world.asks) == 1 and not world.runs


def test_late_yes_runs(world):
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(hours=3)) == 0
    assert len(world.asks) == 1
    assert [r["planned_for"] for r in world.runs] == [SUN_8]


def test_failure_notifies_with_step_name(world):
    world.error = StepError("voice failed: the speech service is down (log: x)")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(minutes=1)) == 1
    [(title, text)] = world.notes
    assert title == "Podcast Autopilot" and "voice" in text and "\n" not in text


def test_already_built_is_silent(world):
    world.error = AlreadyBuilt("the episode of 2026-12-06 is already built; nothing to do")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(minutes=1)) == 0
    assert not world.notes


def test_other_failure_naming_already_built_is_shown(world):
    world.error = StepError("publish failed: site: the file is already built into the page")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(minutes=1)) == 1
    assert len(world.notes) == 1


def test_manual_episode_today_counts(world):
    Episode.create(world.root, "demo", date(2026, 12, 6)).mark_built()
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(hours=3)) == 0
    assert not world.asks and not world.runs


def test_unfinished_episode_is_not_handled(world):
    Episode.create(world.root, "demo", date(2026, 12, 6)).mark_failed("voice", "boom")
    schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(hours=3))
    assert len(world.asks) == 1


def test_episode_built_for_that_moment_counts(world):
    Episode.create(world.root, "demo", date(2026, 12, 7), planned_for=SUN_8).mark_built()  # built a day later
    schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(hours=3))
    assert not world.asks and not world.runs


def test_non_windows_raises(monkeypatch, real_desktop):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(schedule.ScheduleError, match="cron"):
        schedule.register(enabled_cfg(), Path("config.yaml"))
    with pytest.raises(schedule.ScheduleError, match="cron"):
        schedule.unregister(enabled_cfg())
    with pytest.raises(schedule.ScheduleError):
        schedule.ask_yes_no("t", "x")
    with pytest.raises(schedule.ScheduleError):
        schedule.notify("t", "x")


def fake_run(monkeypatch, returncode=0, stderr=""):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, returncode, stdout="", stderr=stderr)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_register_runs_powershell_with_argument_list(monkeypatch, tmp_path, real_desktop):
    calls = fake_run(monkeypatch)
    schedule.register(enabled_cfg(), tmp_path / "config.yaml")
    [args] = calls
    assert args[:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
    assert "Register-ScheduledTask" in args[4]


def test_powershell_runs_without_a_window_and_reads_the_console_code_page(monkeypatch, real_desktop):
    seen = {}

    def run(args, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="Доступ запрещён")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(schedule.ScheduleError):
        schedule.unregister(enabled_cfg())
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)  # pythonw has no console to share
    assert seen["encoding"] == "oem" and seen["errors"] == "replace"


def test_powershell_failure_raises_with_stderr_tail(monkeypatch, tmp_path, real_desktop):
    fake_run(monkeypatch, returncode=1, stderr="x" * 5000 + "Access is denied")
    with pytest.raises(schedule.ScheduleError, match="Access is denied"):
        schedule.register(enabled_cfg(), tmp_path / "config.yaml")


def test_unregister_missing_task_is_fine(monkeypatch, real_desktop):
    calls = fake_run(monkeypatch)
    schedule.unregister(enabled_cfg())
    assert "Unregister-ScheduledTask" in calls[0][4] and "'PodcastAutopilot-demo'" in calls[0][4]
    assert "SilentlyContinue" in calls[0][4]


LATE = SUN_8 + timedelta(hours=3)


def test_corrupt_skipped_json_notifies_and_builds_nothing(world):
    (world.root / "demo").mkdir(parents=True)
    (world.root / "demo" / "skipped.json").write_text('["2026-12-0', encoding="utf-8")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=LATE) == 1
    assert len(world.notes) == 1 and "JSONDecodeError" in world.notes[0][1]
    assert not world.runs and not world.asks


def test_corrupt_state_json_notifies_and_builds_nothing(world):
    ep = Episode.create(world.root, "demo", date(2026, 12, 1))
    ep.path("state.json").write_text("{", encoding="utf-8")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=LATE) == 1
    assert len(world.notes) == 1 and not world.runs and not world.asks


def test_unexpected_crash_notifies_without_secrets(world, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret-123")
    world.error = RuntimeError("boom sk-secret-123\nsecond line")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(minutes=1)) == 1
    [(title, text)] = world.notes
    assert "RuntimeError" in text and "boom" in text and "sk-secret-123" not in text and "\n" not in text


def test_message_box_that_fails_to_open_is_not_a_no(monkeypatch, tmp_path, real_desktop):
    boxes = []
    user32 = SimpleNamespace(MessageBoxW=lambda *args: boxes.append(args) or 0)  # 0: the box was not shown
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    with pytest.raises(schedule.ScheduleError):
        schedule.ask_yes_no("t", "x")
    monkeypatch.setattr(pipeline, "run_episode", lambda *a, **k: pytest.fail("built without a yes"))
    assert schedule.run_scheduled(enabled_cfg(), tmp_path / "config.yaml", now=LATE) == 1
    assert len(boxes) == 3  # the question, then the failure notice, which fails the same way
    assert not (tmp_path / "episodes" / "demo" / "skipped.json").exists()  # not remembered as a refusal
    user32.MessageBoxW = lambda *args: 7  # IDNO
    assert schedule.ask_yes_no("t", "x") is False


def test_broken_message_box_is_swallowed(world, monkeypatch):
    def broken(title, text):
        raise schedule.ScheduleError("no desktop")

    monkeypatch.setattr(schedule, "notify", broken)
    world.error = RuntimeError("boom")
    assert schedule.run_scheduled(enabled_cfg(), world.config, now=SUN_8 + timedelta(minutes=1)) == 1
