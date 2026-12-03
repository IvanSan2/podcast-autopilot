import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from podcast_autopilot import schedule, ui_actions
from podcast_autopilot.config import load_config, save_config
from podcast_autopilot.episode import STEPS, Episode
from conftest import make_config


class FakeProcess:
    """Stands in for a started process; set code to finish it."""

    def __init__(self, args, **kwargs):
        self.args, self.kwargs, self.code = args, kwargs, None

    def poll(self):
        return self.code


@pytest.fixture
def processes(monkeypatch):
    """Replaces subprocess.Popen with FakeProcess and forgets the page-started runs; lists what was started."""
    started = []

    def popen(args, **kwargs):
        started.append(FakeProcess(args, **kwargs))
        return started[-1]

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(ui_actions, "_runs", {})
    return started


@pytest.fixture
def scheduler(monkeypatch):
    """Replaces schedule.register and unregister; set fail_register or fail_unregister to a message to fail."""
    fake = SimpleNamespace(registered=[], unregistered=[], fail_register=None, fail_unregister=None, events=[])

    def register(cfg, config_path):
        fake.events.append(("register", schedule.task_name(cfg)))
        if fake.fail_register:
            raise schedule.ScheduleError(fake.fail_register)
        fake.registered.append(cfg)

    def unregister(cfg):
        fake.events.append(("unregister", schedule.task_name(cfg)))
        fake.unregistered.append(cfg)
        if fake.fail_unregister:
            raise schedule.ScheduleError(fake.fail_unregister)

    monkeypatch.setattr(schedule, "register", register)
    monkeypatch.setattr(schedule, "unregister", unregister)
    return fake


def test_preview_cached(cfg, tmp_path, fake_speech):
    project = tmp_path / "мой podcast"
    first = ui_actions.preview_voice(cfg, project, 1)
    again = ui_actions.preview_voice(cfg, project, 1)
    assert first == again and first.parent == project / "cache" / "voices" and first.suffix == ".wav"
    assert first.read_bytes()
    # a single voice goes as a string with `voice`: the dialogue model refuses a list with one speaker
    assert fake_speech.calls == [{"model": cfg.models.voice_dialogue, "input": cfg.podcast.preview_phrase,
                                  "voice": "Puck", "response_format": "wav"}]

    per_line = make_config(models={"voice_mode": "per_line"}, podcast={"preview_text": "Testing, one, two."})
    path = ui_actions.preview_voice(per_line, project, 0)
    assert path.suffix == ".mp3" and len(fake_speech.calls) == 2
    assert fake_speech.calls[1] == {"model": per_line.models.voice_per_line, "input": "Testing, one, two.",
                                    "voice": "jessica", "response_format": "mp3"}
    assert sorted(p.name for p in path.parent.iterdir()) == sorted([first.name, path.name])  # no temp files left


def test_preview_cache_key_changes_with_voice_and_text():
    project = Path("project")
    base = make_config()
    other_voice = make_config(hosts=[{"name": "Ann", "voices": {"dialogue": "Zephyr", "per_line": "jessica"}},
                                     {"name": "Bob", "voices": {"dialogue": "Puck", "per_line": "liam"}}])
    other_text = make_config(podcast={"preview_text": "Another phrase."})
    other_model = make_config(models={"voice_dialogue": "google/another-tts"})
    assert ui_actions.preview_path(base, project, 0) == ui_actions.preview_path(make_config(), project, 0)
    names = {ui_actions.preview_path(c, project, 0).name for c in (base, other_voice, other_text, other_model)}
    assert len(names) == 4


def test_ui_command_is_local_and_quiet():
    config = Path("my podcast") / "config.yaml"
    cmd = ui_actions.ui_command(config)
    assert cmd[:4] == [sys.executable, "-m", "streamlit", "run"]
    assert Path(cmd[4]).name == "ui.py" and Path(cmd[4]).is_file()
    pairs = list(zip(cmd, cmd[1:]))
    assert ("--server.address", "127.0.0.1") in pairs
    assert ("--browser.gatherUsageStats", "false") in pairs
    assert cmd[-3:] == ["--", "--config", str(config.absolute())]


def test_key_status_has_no_values(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-secret-value")
    status = ui_actions.key_status()
    assert status == {"OPENROUTER_API_KEY": True, "TELEGRAM_BOT_TOKEN": False}
    assert all(type(v) is bool for v in status.values())


LOG = """2026-12-06 08:00:00,000 INFO podcast_autopilot.pipeline: collect started
2026-12-06 08:01:15,100 INFO podcast_autopilot.pipeline: collect done
2026-12-06 08:01:15,200 INFO podcast_autopilot.pipeline: select started
2026-12-06 08:02:00,000 INFO podcast_autopilot.pipeline: select done
2026-12-06 08:02:00,100 INFO podcast_autopilot.pipeline: script started
2026-12-06 08:03:00,000 WARNING podcast_autopilot.steps.script: a segment was rejected, trying again
"""
NOW = datetime(2026, 12, 6, 8, 5, 10)


def building_episode(tmp_path, log=LOG):
    """An episode caught in the middle of the script step: two of its five segments are written."""
    ep = Episode.create(tmp_path / "episodes", "demo", date(2026, 12, 6))
    ep.mark_step_done("collect")
    ep.mark_step_done("select")
    ep.write_json("items.json", [{"title": str(i)} for i in range(7)])
    ep.write_json("selected.json", [{"title": "a"}, {"title": "b"}])
    ep.write_json("script/00_news.json", {})
    ep.write_json("script/01_news.json", {})
    ep.write_bytes("script/.02_news.json.tmp", b"half")  # a file being written is not a finished segment
    ep.path("run.log").write_text(log, encoding="utf-8")
    quiet_since = NOW.timestamp() - 12
    for name in ("state.json", "run.log", "script"):
        os.utime(ep.path(name), (quiet_since, quiet_since))
    return ep


def progress(tmp_path, **kwargs):
    return ui_actions.episode_progress(tmp_path, "demo", expected=8, now=NOW, **kwargs)


def test_no_episode_no_progress(tmp_path):
    assert progress(tmp_path) is None


def test_progress_of_an_episode_being_built(tmp_path):
    building_episode(tmp_path)
    seen = progress(tmp_path)
    assert (seen["day"], seen["status"]) == ("2026-12-06", "building")
    rows = seen["rows"]
    assert [r["step"] for r in rows] == list(STEPS)
    assert [r["state"] for r in rows] == ["done", "done", "running", "pending", "pending", "pending"]
    assert [r["detail"] for r in rows] == ["7 news items", "2 stories", "segment 3 of 5", "", "", ""]
    assert [r["seconds"] for r in rows] == [75, 45, 190, None, None, None]
    assert seen["seconds"] == 310  # the time worked so far
    assert seen["fraction"] == pytest.approx(4 / 13)  # collect, select and 2 of 5 + 5 segments, then the mix
    assert round(seen["idle"]) == 12
    assert "rejected" in seen["log"][-1]


def test_progress_counts_the_expected_segments_before_the_stories_are_chosen(tmp_path):
    ep = Episode.create(tmp_path / "episodes", "demo", date(2026, 12, 6))
    ep.mark_step_done("collect")
    seen = progress(tmp_path)
    assert [r["state"] for r in seen["rows"]][:2] == ["done", "running"]
    assert seen["fraction"] == pytest.approx(1 / 19)  # 8 segments are expected: 1 + 1 + 8 + 8 + 1


def test_progress_times_only_the_latest_attempt_of_a_step(tmp_path):
    building_episode(tmp_path, LOG + "2026-12-06 08:04:00,000 INFO podcast_autopilot.pipeline: script started\n")
    assert progress(tmp_path)["rows"][2]["seconds"] == 70  # the run was started again at 08:04


def test_progress_of_a_failed_episode(tmp_path):
    older = Episode.create(tmp_path / "episodes", "demo", date(2026, 11, 29))
    older.mark_built()
    ep = building_episode(tmp_path)
    ep.mark_failed("script", "the model is down")
    seen = progress(tmp_path)
    assert seen["status"] == "failed"
    assert [r["state"] for r in seen["rows"]] == ["done", "done", "failed", "pending", "pending", "pending"]
    assert seen["rows"][2]["detail"] == "the model is down" and seen["rows"][2]["seconds"] is None


def test_progress_of_a_built_episode(tmp_path):
    ep = building_episode(tmp_path)
    for step in ("script", "voice", "mix"):
        ep.mark_step_done(step)
    ep.write_json("meta.json", {"title": "T", "description": "d", "seconds": 579.2, "bytes": 1})
    ep.mark_built()
    seen = progress(tmp_path)
    assert seen["status"] == "built" and seen["fraction"] == 1
    assert [r["state"] for r in seen["rows"]] == ["done"] * 5 + ["pending"]  # not published
    assert seen["rows"][4]["detail"] == "9 min 39 s of audio"


@pytest.mark.parametrize("seconds, shown", [(0, "0 s"), (45.9, "45 s"), (75, "1 min 15 s"), (605, "10 min 05 s"),
                                            (3700, "1 h 01 min")])
def test_clock(seconds, shown):
    assert ui_actions.clock(seconds) == shown


def test_publish_confirmation_names_the_latest_episode(tmp_path):
    assert ui_actions.latest_name(tmp_path, "demo") == "the latest built episode"
    ep = Episode.create(tmp_path / "episodes", "demo", date(2026, 11, 8))
    assert ui_actions.latest_name(tmp_path, "demo") == "the episode of 2026-11-08 (no title yet)"
    ep.write_json("meta.json", {"title": "Ferry strike", "description": "d"})
    assert ui_actions.latest_name(tmp_path, "demo") == "the episode of 2026-11-08 (Ferry strike)"


def test_start_run_uses_same_cli(processes, tmp_path):
    config = tmp_path / "my podcast" / "config.yaml"
    log = config.parent / "cache" / "last-run.log"
    log.parent.mkdir(parents=True)
    log.write_text("the previous run\n", encoding="utf-8")
    assert ui_actions.start_run(config) is processes[0]
    ui_actions.start_run(config, "publish")
    run, publish = processes
    assert run.args == [sys.executable, "-m", "podcast_autopilot", "run", "--config", str(config)]
    assert publish.args == [sys.executable, "-m", "podcast_autopilot", "publish", "--config", str(config)]
    kwargs = run.kwargs
    assert kwargs["cwd"] == config.parent and kwargs["stdin"] == subprocess.DEVNULL
    assert Path(kwargs["stdout"].name) == log and kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["stdout"].closed  # the child holds the log; the page does not keep a handle open
    assert log.read_text(encoding="utf-8") == ""  # each start begins a new log
    if sys.platform == "win32":
        assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert kwargs["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP  # Ctrl+C on the page's console misses it
    else:
        assert kwargs["start_new_session"]


def test_last_run_reports_running_done_and_failed(processes, tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    assert ui_actions.last_run(config) is None
    process = ui_actions.start_run(config)
    assert ui_actions.last_run(config) == {"state": "running", "detail": ""}
    process.code = 0
    assert ui_actions.last_run(config) == {"state": "done", "detail": ""}

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:secret-token")
    (tmp_path / "cache" / "last-run.log").write_text(
        "WARNING: something odd\nerror: the episode of 2026-12-06 is already built (123:secret-token)\n\n",
        encoding="utf-8")
    process.code = 1
    assert ui_actions.last_run(config) == {"state": "failed",
                                           "detail": "the episode of 2026-12-06 is already built (***)"}
    (tmp_path / "cache" / "last-run.log").write_text("", encoding="utf-8")
    assert ui_actions.last_run(config)["detail"] == "exit code 1"
    assert ui_actions.last_run(tmp_path / "other.yaml") is None  # kept per settings file


def test_start_needs_the_same_confirmation_and_no_run_going(processes, tmp_path):
    config = tmp_path / "config.yaml"
    assert not ui_actions.may_start(config, "run", None)
    assert not ui_actions.may_start(config, "run", "publish")
    assert ui_actions.may_start(config, "run", "run")
    ui_actions.start_run(config)
    assert not ui_actions.may_start(config, "publish", "publish")
    assert not ui_actions.may_start(tmp_path / "." / "config.yaml", "run", "run")  # the same file, spelled otherwise
    processes[0].code = 1
    assert ui_actions.may_start(config, "publish", "publish")


def test_schedule_failure_saves_it_switched_off(tmp_path, scheduler):
    path = tmp_path / "config.yaml"
    save_config(make_config(), path)
    scheduler.fail_register = "PowerShell failed: access denied"
    cfg, problem = ui_actions.save_settings(make_config(schedule={"enabled": True}).model_dump(mode="json"), path)
    assert "access denied" in problem
    assert cfg.schedule.enabled is False and load_config(path).schedule.enabled is False
    assert scheduler.unregistered == []  # there was no task before


def test_failed_reregistration_removes_the_old_task(tmp_path, scheduler):
    path = tmp_path / "config.yaml"
    save_config(make_config(schedule={"enabled": True}), path)
    scheduler.fail_register = "PowerShell failed: bad trigger"
    cfg, problem = ui_actions.save_settings(
        make_config(schedule={"enabled": True, "time": "09:30"}).model_dump(mode="json"), path)
    assert len(scheduler.unregistered) == 1 and "bad trigger" in problem
    assert cfg.schedule.enabled is False and load_config(path).schedule.enabled is False


def test_task_that_cannot_be_removed_is_named(tmp_path, scheduler):
    path = tmp_path / "config.yaml"
    save_config(make_config(schedule={"enabled": True}), path)
    scheduler.fail_register = "PowerShell failed: bad trigger"
    scheduler.fail_unregister = "PowerShell failed: access denied"
    _, problem = ui_actions.save_settings(
        make_config(schedule={"enabled": True, "time": "09:30"}).model_dump(mode="json"), path)
    assert "PodcastAutopilot-demo" in problem and "Task Scheduler" in problem
    assert not load_config(path).schedule.enabled

    save_config(make_config(schedule={"enabled": True}), path)  # switching it off fails the same way
    _, problem = ui_actions.save_settings(make_config().model_dump(mode="json"), path)
    assert "PodcastAutopilot-demo" in problem and "Task Scheduler" in problem


def test_new_podcast_id_moves_the_task(tmp_path, scheduler):
    path = tmp_path / "config.yaml"
    save_config(make_config(schedule={"enabled": True}), path)
    renamed = make_config(podcast={"id": "other"}, schedule={"enabled": True})
    assert ui_actions.save_settings(renamed.model_dump(mode="json"), path)[1] is None
    assert scheduler.events == [("unregister", "PodcastAutopilot-demo"), ("register", "PodcastAutopilot-other")]

    scheduler.events.clear()  # renamed and switched off at once: only the old task goes
    ui_actions.save_settings(make_config(podcast={"id": "third"}).model_dump(mode="json"), path)
    assert scheduler.events == [("unregister", "PodcastAutopilot-other")]


def test_cron_line_runs_the_same_cli(tmp_path):
    cfg = make_config(schedule={"weekdays": ["sun", "wed"], "time": "08:05"})
    config = tmp_path / "my podcast" / "config.yaml"
    line = ui_actions.cron_line(cfg, config)
    assert line.startswith("5 8 * * wed,sun ")
    assert "-m podcast_autopilot run --config" in line and f"'{config}'" in line  # the space is quoted


def test_settings_path_is_relative_inside_the_project(tmp_path):
    assert ui_actions.settings_path(str(tmp_path / "art" / "cover.png"), tmp_path) == "art/cover.png"


def test_settings_path_is_full_elsewhere(tmp_path):
    chosen = tmp_path / "elsewhere" / "my theme.mp3"
    assert ui_actions.settings_path(str(chosen), tmp_path / "project") == chosen.resolve().as_posix()


def dialog_process(monkeypatch, *, stdout="", returncode=0, stderr=""):
    """Replace the process that shows the file window; returns what it was started with."""
    seen = {}

    def run(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_pick_file_asks_in_a_process_of_its_own(monkeypatch, tmp_path):
    seen = dialog_process(monkeypatch, stdout="C:/Музыка/my theme.mp3\n")
    assert ui_actions.pick_file("music", tmp_path) == "C:/Музыка/my theme.mp3"
    assert seen["cmd"] == [sys.executable, "-m", "podcast_autopilot.file_dialog", "music", str(tmp_path)]
    assert seen["env"]["PYTHONUTF8"] == "1" and seen["encoding"] == "utf-8"  # a Cyrillic path survives the pipe


def test_pick_file_keeps_spaces_of_the_file_name(monkeypatch, tmp_path):
    dialog_process(monkeypatch, stdout=" draft cover .png\r\n")
    assert ui_actions.pick_file("cover", tmp_path) == " draft cover .png"


def test_pick_file_cancel_is_none(monkeypatch, tmp_path):
    dialog_process(monkeypatch, stdout="\n")
    assert ui_actions.pick_file("cover", tmp_path) is None


def test_pick_file_without_a_window_system_is_an_error_that_says_why(monkeypatch, tmp_path):
    dialog_process(monkeypatch, returncode=1,
                   stderr="Traceback (most recent call last):\n  File ...\n_tkinter.TclError: no display name\n")
    with pytest.raises(ui_actions.PickerError, match="TclError: no display name.*type the path"):
        ui_actions.pick_file("cover", tmp_path)


def test_pick_file_gives_up_on_a_window_nobody_answers(monkeypatch, tmp_path):
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ui_actions.PickerError, match="type the path"):
        ui_actions.pick_file("cover", tmp_path)


@pytest.mark.parametrize("handed_back", [
    "Grok 4.7 · Mid · $2 in / $6 out per 1M tokens",  # the label as the list shows it
    "Grok 4.7 · Mid",                                  # a label of an earlier draw, without prices
    "Mid · Grok 4.7 · $2 / $6 per 1M tokens",          # the older label that was once saved
    "x-ai/grok-4.7",
])
def test_a_list_label_never_becomes_the_text_model(handed_back):
    """Streamlit hands back a label it no longer knows as if it were a typed model id. One was saved that way."""
    data = ui_actions.settings_from_form(make_config(), {"models.text": handed_back})
    assert data["models"]["text"] == "x-ai/grok-4.7"


def test_progress_waits_for_a_file_that_is_being_replaced(tmp_path, monkeypatch):
    building_episode(tmp_path)
    real, refusals = Episode.read_json, [PermissionError("being replaced")]

    def read_json(self, name):
        if name == "state.json" and refusals:
            raise refusals.pop()
        return real(self, name)

    monkeypatch.setattr(Episode, "read_json", read_json)
    monkeypatch.setattr(ui_actions, "sleep", lambda seconds: None)
    assert progress(tmp_path)["status"] == "building" and refusals == []


def test_idle_counts_any_change_in_the_episode_folder(tmp_path):
    ep = building_episode(tmp_path)
    long_ago, just_now = NOW.timestamp() - 5000, NOW.timestamp() - 3
    for name in ("run.log", "script", "."):
        os.utime(ep.path(name), (long_ago, long_ago))
    assert round(progress(tmp_path)["idle"]) == 5000
    os.utime(ep.dir, (just_now, just_now))  # as when meta.json or episode.mp3 appears in it
    assert round(progress(tmp_path)["idle"]) == 3


def test_progress_survives_a_meta_file_without_the_length(tmp_path):
    ep = building_episode(tmp_path)
    for step in ("script", "voice", "mix"):
        ep.mark_step_done(step)
    ep.write_json("meta.json", {"title": "T", "description": "d"})
    assert progress(tmp_path)["rows"][4] == {"step": "mix", "state": "done", "detail": "", "seconds": None}


@pytest.mark.parametrize("voices, language, wanted, chosen", [
    (["a", "b", "c"], "ru", ["b", "c"], ["b", "c"]),  # the model has both: kept
    (["Kore", "Puck", "Zephyr"], "ru", ["jessica", "liam"], ["Kore", "Puck"]),  # another family: its first two
    (["a", "b", "c"], "en", ["b", "x"], ["b", "a"]),  # the missing one gets a voice the other host does not use
    (["cs-CZ-Grant", "ru-RU-Grant", "ru-RU-Harper", "en-US-Ann"], "ru", ["jessica", "liam"],
     ["ru-RU-Grant", "ru-RU-Harper"]),  # names that carry a language: the podcast's own first
    (["ru-RU-Grant", "en-US-Ann", "en-US-Bob"], "ru", ["x", "y"], ["ru-RU-Grant", "en-US-Ann"]),
    (["only"], "en", ["x", "y"], ["only", "only"]),
    ([], "en", ["x", "y"], ["x", "y"]),  # no list: nothing to choose from
    (["a", "b"], "en", ["a", "a"], ["a", "a"]),  # the owner's own choice stands, even a doubled one
])
def test_host_voices(voices, language, wanted, chosen):
    assert ui_actions.host_voices(voices, language, wanted) == chosen


@pytest.mark.parametrize("voices, language, gap", [
    (["cs-CZ-Grant", "ru-RU-Grant", "en-US-Ann"], "ru", False),  # the language is there
    (["cs-CZ-Grant", "en-US-Ann"], "he", True),  # voices are tied to languages, and none to this one
    (["Kore", "Puck", "jessica"], "he", False),  # plain names say nothing about languages
    (["EN-US-Ann", "cs-cz-Grant"], "he", True),  # whatever the letter case
    (["EN-US-Ann", "cs-cz-Grant"], "en", False),
    (["en_paul_sad", "af_alloy", "am_adam", "bf_emma"], "ru", False),  # a short prefix alone is not a language
    ([], "ru", False),
])
def test_language_gap(voices, language, gap):
    assert ui_actions.language_gap(voices, language) is gap
