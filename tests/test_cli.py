import importlib.util
import io
import os
import shutil
import subprocess
import sys
from datetime import date
from types import SimpleNamespace

import pytest

from podcast_autopilot import cli, pipeline
from podcast_autopilot.config import save_config
from podcast_autopilot.episode import StepError
from conftest import make_config

KEY = "OPENROUTER_API_KEY"


@pytest.fixture
def project(tmp_path):
    """A project folder with a valid config.yaml; returns the config path."""
    path = tmp_path / "config.yaml"
    save_config(make_config(), path)
    return path


def unset_until_test_ends(monkeypatch, name):
    """Remove name from the environment and undo whatever load_dotenv puts there once the test ends."""
    monkeypatch.setenv(name, "placeholder")
    monkeypatch.delenv(name)


def test_run_returns_1_and_prints_reason(project, preflight_ok, stub_steps, capsys):
    stub_steps.fail["script"] = StepError("the model is down")
    assert cli.main(["run", "--config", str(project)]) == 1
    err = capsys.readouterr().err
    assert "the model is down" in err and "Traceback" not in err and err.count("\n") == 1

    assert cli.main(["run", "--config", str(project)]) == 0  # continues today's episode
    out = capsys.readouterr().out
    assert str(project.parent / "episodes" / "demo" / date.today().isoformat()) in out and "built" in out


def test_run_passes_options(project, monkeypatch):
    seen = {}

    def run_episode(cfg, project_dir, **kwargs):
        seen.update(kwargs, project_dir=project_dir)
        return SimpleNamespace(dir=project_dir, state={"status": "built"})

    monkeypatch.setattr(pipeline, "run_episode", run_episode)
    assert cli.main(["run", "--config", str(project), "--redo", "voice", "--resume", "2026-12-05",
                     "--no-publish"]) == 0
    assert seen == {"project_dir": project.parent, "today": date.today(), "redo": "voice",
                    "resume_day": date(2026, 12, 5), "publish": False}
    with pytest.raises(SystemExit):
        cli.main(["run", "--config", str(project), "--redo", "publish"])


def test_check_returns_1_with_problems_0_without(project, preflight_ok, monkeypatch, capsys):
    assert cli.main(["check", "--config", str(project)]) == 0
    assert "Demo Podcast" in capsys.readouterr().out
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert cli.main(["check", "--config", str(project)]) == 1
    out = capsys.readouterr().out
    assert "ffmpeg" in out and "ffprobe" in out


def test_cyrillic_output_on_cp1252_console(tmp_path, preflight_ok, monkeypatch):
    out, err = io.BytesIO(), io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out, encoding="cp1252"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(err, encoding="cp1252"))
    path = tmp_path / "config.yaml"
    save_config(make_config(podcast={"title": "Хайфа сегодня"}), path)
    assert cli.main(["check", "--config", str(path)]) == 0
    assert cli.main(["check", "--config", str(tmp_path / "настройки.yaml")]) == 1
    sys.stdout.flush()
    sys.stderr.flush()
    assert "Хайфа сегодня" in out.getvalue().decode("utf-8")
    assert "настройки.yaml" in err.getvalue().decode("utf-8")


def test_secret_never_in_output_or_log(project, preflight_ok, stub_steps, monkeypatch, capsys):
    (project.parent / ".env").write_text(f"{KEY}=sk-test-SECRET\n", encoding="utf-8")
    unset_until_test_ends(monkeypatch, KEY)
    stub_steps.fail["script"] = RuntimeError("the request with key sk-test-SECRET was refused")
    assert cli.main(["run", "--config", str(project)]) == 1
    assert os.environ[KEY] == "sk-test-SECRET"  # the key did come from .env
    captured = capsys.readouterr()
    folder = project.parent / "episodes" / "demo" / date.today().isoformat()
    log = (folder / "run.log").read_text(encoding="utf-8")
    assert "RuntimeError" in captured.err and "refused" in log
    for text in (captured.out, captured.err, log, (folder / "state.json").read_text(encoding="utf-8")):
        assert "SECRET" not in text


def test_project_dir_with_space(tmp_path, preflight_ok, monkeypatch, capsys):
    folder = tmp_path / "my project"
    folder.mkdir()
    save_config(make_config(podcast={"music": "music (final).mp3"}), folder / "config.yaml")
    (folder / "music (final).mp3").write_bytes(b"x")
    (folder / ".env").write_text(f"{KEY}=sk-test-from-dotenv\n", encoding="utf-8")
    unset_until_test_ends(monkeypatch, KEY)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["check", "--config", "my project/config.yaml"]) == 0
    assert os.environ[KEY] == "sk-test-from-dotenv"
    assert "sk-test-from-dotenv" not in capsys.readouterr().out


def test_bad_config_prints_one_line_error(tmp_path, capsys):
    path = tmp_path / "config.yaml"
    path.write_text("podcast: [unclosed\n", encoding="utf-8")
    assert cli.main(["check", "--config", str(path)]) == 1
    err = capsys.readouterr().err
    assert "config.yaml" in err and "Traceback" not in err and err.count("\n") == 1


def test_run_scheduled_returns_the_schedule_exit_code(project, monkeypatch):
    from podcast_autopilot import schedule
    seen = []
    monkeypatch.setattr(schedule, "run_scheduled", lambda cfg, config_path: seen.append(config_path) or 1)
    assert cli.main(["run", "--scheduled", "--config", str(project)]) == 1
    assert seen == [project]


def test_main_survives_missing_console(project, monkeypatch):
    # pythonw has no console: sys.stdout and sys.stderr are None
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["run", "--config", str(project.parent / "missing.yaml")]) == 1  # the error goes to no stderr
    assert cli.main(["check", "--config", str(project)]) == 1  # no key in the environment: problems, printed to no stdout


def test_logged_warning_without_console_does_not_raise(project, monkeypatch):
    import logging

    def run_episode(cfg, project_dir, **kwargs):
        logging.getLogger("podcast_autopilot.test").warning("something odd")
        return SimpleNamespace(dir=project_dir, state={"status": "built"})

    monkeypatch.setattr(pipeline, "run_episode", run_episode)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["run", "--config", str(project)]) == 0


def test_warnings_on_screen_mask_secrets(project, monkeypatch, capsys):
    import logging
    monkeypatch.setenv(KEY, "test-key-on-screen")

    def run_episode(cfg, project_dir, **kwargs):
        logging.getLogger("podcast_autopilot.test").warning("skipping source %s", "x?key=test-key-on-screen")
        return SimpleNamespace(dir=project_dir, state={"status": "built"})

    monkeypatch.setattr(pipeline, "run_episode", run_episode)
    assert cli.main(["run", "--config", str(project)]) == 0
    err = capsys.readouterr().err
    assert "skipping source x?key=***" in err and "test-key-on-screen" not in err


def test_scheduled_config_error_is_shown_in_a_message_box(tmp_path, monkeypatch):
    from podcast_autopilot import schedule
    notes = []
    monkeypatch.setattr(schedule, "notify", lambda title, text: notes.append((title, text)))
    monkeypatch.setattr(schedule, "run_scheduled", lambda *a, **k: pytest.fail("must not be reached"))
    bad = tmp_path / "config.yaml"
    bad.write_text("podcast: [not, a, mapping\n", encoding="utf-8")
    assert cli.main(["run", "--scheduled", "--config", str(bad)]) == 1
    [(title, text)] = notes
    assert title == "Podcast Autopilot" and "\n" not in text


@pytest.mark.parametrize("option", [["--no-publish"], ["--redo", "voice"], ["--resume", "2026-12-05"]])
def test_scheduled_refuses_the_other_run_options(project, monkeypatch, option):
    from podcast_autopilot import schedule
    notes = []
    monkeypatch.setattr(schedule, "notify", lambda title, text: notes.append(text))
    monkeypatch.setattr(schedule, "run_scheduled", lambda *a, **k: pytest.fail("must not be reached"))
    assert cli.main(["run", "--scheduled", *option, "--config", str(project)]) == 1
    [text] = notes
    assert option[0] in text and "--scheduled" in text and "\n" not in text


def test_ui_starts_streamlit_for_the_config(project, monkeypatch):
    from podcast_autopilot import ui_actions
    seen = []
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",  # as if Streamlit were installed
                        lambda name, *a: object() if name == "streamlit" else real(name, *a))
    monkeypatch.setattr(subprocess, "call", lambda args: seen.append(args) or 0)
    assert cli.main(["ui", "--config", str(project)]) == 0
    assert seen == [ui_actions.ui_command(project)]


def test_ui_without_streamlit_prints_install_hint(project, monkeypatch, capsys):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "streamlit" else real(name, *a))
    monkeypatch.setattr(subprocess, "call", lambda args: pytest.fail("must not start Streamlit"))
    assert cli.main(["ui", "--config", str(project)]) == 1
    err = capsys.readouterr().err
    assert 'pip install -e ".[ui]"' in err and err.count("\n") == 1


def test_scheduled_failure_survives_a_broken_message_box(tmp_path, monkeypatch):
    from podcast_autopilot import schedule

    def broken(title, text):
        raise OSError("no desktop")

    monkeypatch.setattr(schedule, "notify", broken)
    assert cli.main(["run", "--scheduled", "--config", str(tmp_path / "missing.yaml")]) == 1
