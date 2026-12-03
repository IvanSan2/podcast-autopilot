"""The publish step inside the pipeline and the command line."""
import logging
from datetime import date

import pytest

from podcast_autopilot import cli, openrouter, pipeline, site
from podcast_autopilot.config import save_config
from podcast_autopilot.episode import Episode, StepError, find_episode
from conftest import git, make_config

TODAY = date(2026, 12, 6)
YESTERDAY = date(2026, 12, 5)
SHOWCASE = {"site": {"enabled": True, "repo_path": "showcase", "base_url": "https://x.example/"}}
TELEGRAM = {"telegram": {"enabled": True, "channel": "@chan"}}


def run(cfg, project_dir, *, today=TODAY, **kwargs):
    return pipeline.run_episode(cfg, project_dir, today=today, **kwargs)


def episode_of(project_dir, day):
    return find_episode(project_dir / "episodes", "demo", day)


def test_no_publish_skips_the_step(cfg, tmp_path, preflight_ok, stub_steps):
    ep = run(cfg, tmp_path, publish=False)
    assert stub_steps.calls == pipeline.ORDER[:-1]
    assert ep.state["status"] == "built" and "publish" not in ep.state["done"]


def test_built_episode_continues_with_publish_only(cfg, tmp_path, preflight_ok, stub_steps):
    run(cfg, tmp_path, publish=False)
    stub_steps.calls.clear()
    ep = run(cfg, tmp_path)
    assert stub_steps.calls == ["publish"] and ep.state["done"] == pipeline.ORDER
    with pytest.raises(StepError, match="already built"):
        run(cfg, tmp_path)
    with pytest.raises(StepError, match="already built"):
        run(cfg, tmp_path, publish=False)


def test_publish_failure_keeps_episode_built(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["publish"] = StepError("telegram: chat not found")
    with pytest.raises(StepError, match="publish failed: telegram: chat not found"):
        run(cfg, tmp_path)
    ep = episode_of(tmp_path, TODAY)
    assert ep.state["status"] == "built" and ep.state["failed_step"] == "publish"
    assert "chat not found" in ep.state["error"] and "publish" not in ep.state["done"]
    assert "chat not found" in ep.path("run.log").read_text(encoding="utf-8")
    stub_steps.calls.clear()
    assert run(cfg, tmp_path).state["failed_step"] is None  # the retry continues with publish only
    assert stub_steps.calls == ["publish"]


def test_failed_publish_does_not_block_the_next_day(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["publish"] = StepError("down")
    with pytest.raises(StepError):
        run(cfg, tmp_path, today=YESTERDAY)
    ep = run(cfg, tmp_path)
    assert ep.dir.name == "2026-12-06" and ep.state["status"] == "built"


def test_publish_episode_runs_only_publish(tmp_path, preflight_ok, stub_steps, fake_llm, fake_http, monkeypatch):
    cfg = make_config(publish=SHOWCASE)
    monkeypatch.setattr(site, "require_showcase", lambda repo, project_dir: None)
    monkeypatch.setattr(site, "push", lambda *a, **k: None)
    run(cfg, tmp_path, publish=False)
    stub_steps.calls.clear()
    monkeypatch.setattr(openrouter, "speech", lambda *a, **k: pytest.fail("paid speech call"))
    ep = pipeline.publish_episode(cfg, tmp_path)
    assert stub_steps.calls == ["publish"] and ep.dir.name == "2026-12-06"
    assert fake_llm.calls == [] and fake_http.calls == []
    pipeline.publish_episode(cfg, tmp_path, day=TODAY)  # repeating is allowed: published.json guards it
    assert stub_steps.calls == ["publish", "publish"]


def test_publish_episode_refuses_unbuilt_or_missing(cfg, tmp_path, preflight_ok, stub_steps):
    with pytest.raises(StepError, match="no episode"):
        pipeline.publish_episode(cfg, tmp_path)
    stub_steps.fail["voice"] = StepError("down")
    with pytest.raises(StepError):
        run(cfg, tmp_path)
    stub_steps.calls.clear()
    with pytest.raises(StepError, match="failed"):
        pipeline.publish_episode(cfg, tmp_path)
    with pytest.raises(StepError, match="2026-12-01"):
        pipeline.publish_episode(cfg, tmp_path, day=date(2026, 12, 1))
    assert stub_steps.calls == []


def test_publish_episode_failure_keeps_built_and_runs_preflight(tmp_path, preflight_ok, stub_steps, monkeypatch):
    cfg = make_config(publish=TELEGRAM)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    run(cfg, tmp_path, publish=False)
    stub_steps.fail["publish"] = StepError("down")
    with pytest.raises(StepError, match="publish failed: down"):
        pipeline.publish_episode(cfg, tmp_path)
    state = episode_of(tmp_path, TODAY).state
    assert state["status"] == "built" and state["failed_step"] == "publish"
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    stub_steps.calls.clear()
    with pytest.raises(StepError, match="TELEGRAM_BOT_TOKEN"):
        pipeline.publish_episode(cfg, tmp_path)
    assert stub_steps.calls == []


def test_secret_in_a_publish_failure_is_masked_in_every_record(tmp_path, preflight_ok, monkeypatch):
    token = "123456:token-never-written"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setattr(site, "require_showcase", lambda repo, project_dir: None)
    monkeypatch.setattr(site, "push", lambda *a, **k: None)

    def refused(cfg, ep, project_dir):
        raise RuntimeError(f"the remote refused {token}")

    monkeypatch.setattr(site, "publish", refused)
    ep = Episode.create(tmp_path / "episodes", "demo", TODAY)
    ep.write_bytes("episode.mp3", b"mp3")
    ep.write_json("meta.json", {"title": "T", "description": "D"})
    ep.mark_built()
    with pytest.raises(StepError) as err:
        pipeline.publish_episode(make_config(publish=SHOWCASE), tmp_path)  # the real publish step
    log = ep.path("run.log").read_text(encoding="utf-8")
    assert "publishing to site failed: RuntimeError: the remote refused ***" in log
    for text in (str(err.value), ep.path("state.json").read_text(encoding="utf-8"), log):
        assert "token-never-written" not in text


def test_preflight_publish_checks(tmp_path, preflight_ok, monkeypatch):
    cfg = make_config(publish={**SHOWCASE, **TELEGRAM})
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    seen = []

    def push(repo, message, *, dry_run=False):
        seen.append((repo, message, dry_run))
        raise site.SiteError("the showcase is not a git clone")

    monkeypatch.setattr(site, "require_showcase", lambda repo, project_dir: None)  # tested on a real clone below
    monkeypatch.setattr(site, "push", push)
    found = pipeline.preflight(cfg, tmp_path, publish=True)
    assert len(found) == 2, found
    assert any("not a git clone" in p for p in found) and any("TELEGRAM_BOT_TOKEN" in p for p in found)
    assert seen == [(tmp_path / "showcase", "", True)]
    seen.clear()
    assert pipeline.preflight(cfg, tmp_path, publish=False) == [] and seen == []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    monkeypatch.setattr(site, "push", lambda *a, **k: None)
    assert pipeline.preflight(cfg, tmp_path, publish=True) == []


def test_preflight_checks_how_the_showcase_is_set_up(tmp_path, showcase, preflight_ok):
    clone, _ = showcase
    cfg = make_config(publish=SHOWCASE)
    assert pipeline.preflight(cfg, tmp_path, publish=True) == []  # set up as the README says

    git("config", "user.name", "Name Never Printed", cwd=clone)
    git("config", "--unset", "user.email", cwd=clone)
    [problem] = pipeline.preflight(cfg, tmp_path, publish=True)
    assert "git config user.name" in problem and "git config user.email" in problem
    assert "Never Printed" not in problem

    git("config", "user.email", "test@example.invalid", cwd=clone)
    git("branch", "--unset-upstream", cwd=clone)
    [problem] = pipeline.preflight(cfg, tmp_path, publish=True)
    assert "git push -u origin" in problem


def test_preflight_refuses_the_code_repository_as_showcase(showcase, preflight_ok):
    clone, _ = showcase
    project = clone / "project"
    project.mkdir()
    cfg = make_config(publish={"site": {**SHOWCASE["site"], "repo_path": ".."}})
    [problem] = pipeline.preflight(cfg, project, publish=True)
    assert "code repository" in problem


# --- command line ---

@pytest.fixture
def project(tmp_path):
    path = tmp_path / "config.yaml"
    save_config(make_config(), path)
    return path


def test_publish_command_uses_latest_built(project, preflight_ok, stub_steps, fake_llm, fake_http, capsys):
    assert cli.main(["publish", "--config", str(project)]) == 1
    assert "no episode" in capsys.readouterr().err
    assert cli.main(["run", "--config", str(project), "--no-publish"]) == 0
    stub_steps.calls.clear()
    assert cli.main(["publish", "--config", str(project)]) == 0
    assert stub_steps.calls == ["publish"] and fake_llm.calls == [] and fake_http.calls == []
    assert cli.main(["publish", "--config", str(project), "--day", "2020-01-01"]) == 1
    assert "2020-01-01" in capsys.readouterr().err


def test_run_no_publish_flag(project, preflight_ok, stub_steps):
    assert cli.main(["run", "--config", str(project), "--no-publish"]) == 0
    assert "publish" not in stub_steps.calls


def test_redo_accepts_only_the_first_five_steps(project):
    with pytest.raises(SystemExit):
        cli.main(["run", "--config", str(project), "--redo", "publish"])


def test_run_names_an_earlier_episode_whose_publishing_failed(project, preflight_ok, stub_steps, capsys):
    stub_steps.fail["publish"] = StepError("telegram: chat not found")
    assert cli.main(["run", "--config", str(project)]) == 1
    folder = project.parent / "episodes" / "demo"
    (folder / date.today().isoformat()).rename(folder / "2020-01-01")
    capsys.readouterr()
    assert cli.main(["run", "--config", str(project)]) == 0
    hint = "python -m podcast_autopilot publish --day 2020-01-01"
    assert hint in capsys.readouterr().err
    assert hint in (folder / date.today().isoformat() / "run.log").read_text(encoding="utf-8")


def test_warnings_reach_stderr_and_handler_is_removed(project, preflight_ok, stub_steps, capsys):
    stub_steps.fail["script"] = StepError("down")
    assert cli.main(["run", "--config", str(project)]) == 1
    capsys.readouterr()
    folder = project.parent / "episodes" / "demo"
    (folder / date.today().isoformat()).rename(folder / "2020-01-01")
    assert cli.main(["run", "--config", str(project)]) == 0
    assert "--resume 2020-01-01" in capsys.readouterr().err
    assert logging.getLogger("podcast_autopilot").handlers == []
