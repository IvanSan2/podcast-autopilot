from types import SimpleNamespace

import pytest

from podcast_autopilot import prompts, site, telegram
from podcast_autopilot.episode import StepError
from podcast_autopilot.steps import publish
from conftest import make_config

TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
URL = "https://x.example/pod/episodes/2026-12-06.mp3"
BOTH = {"site": {"enabled": True, "repo_path": "showcase", "base_url": "https://x.example/pod/"},
        "telegram": {"enabled": True, "channel": "@chan"}}


@pytest.fixture
def both():
    return make_config(publish=BOTH)


@pytest.fixture
def built(ep):
    ep.write_bytes("episode.mp3", b"mp3")
    ep.write_json("meta.json", {"title": "Big Day", "description": "What happened."})
    ep.mark_built()
    return ep


@pytest.fixture
def targets(monkeypatch):
    """site.publish and telegram.send_audio replaced; fail maps a target to an exception raised once."""
    fake = SimpleNamespace(calls=[], sent=[], fail={})

    def site_publish(cfg, ep, project_dir):
        fake.calls.append("site")
        if "site" in fake.fail:
            raise fake.fail.pop("site")
        return URL

    def send_audio(token, channel, mp3, **kwargs):
        fake.calls.append("telegram")
        fake.sent.append({"token": token, "channel": channel, **kwargs})
        if "telegram" in fake.fail:
            raise fake.fail.pop("telegram")
        return 42

    monkeypatch.setattr(site, "publish", site_publish)
    monkeypatch.setattr(telegram, "send_audio", send_audio)
    monkeypatch.setenv(TOKEN_ENV, "tok")
    return fake


def test_site_then_telegram(both, built, targets, tmp_path):
    publish.run(both, built, tmp_path)
    assert targets.calls == ["site", "telegram"]
    assert built.read_json("published.json") == {"site": {"url": URL}, "telegram": {"message_id": 42}}
    assert built.state["status"] == "published"
    sent = targets.sent[0]
    assert sent["token"] == "tok" and sent["channel"] == "@chan" and sent["title"] == "Big Day"
    assert sent["performer"] == "Demo Podcast"
    assert sent["caption"] == "Big Day\n\nWhat happened.\nhttps://x.example/pod/"


def test_long_description_is_shortened_not_the_link(both, built, targets, tmp_path):
    built.write_json("meta.json", {"title": "Big Day", "description": "word " * 500})
    publish.run(both, built, tmp_path)
    caption = targets.sent[0]["caption"]
    assert len(caption) <= 1024 and caption.endswith("\nhttps://x.example/pod/")


def test_longest_title_keeps_the_link(both, built, targets, tmp_path):
    built.write_json("meta.json", {"title": "T" * prompts.MAX_TITLE_CHARS, "description": "word " * 500})
    publish.run(both, built, tmp_path)
    caption = targets.sent[0]["caption"]
    assert len(caption) <= telegram.CAPTION_LIMIT and caption.endswith("\nhttps://x.example/pod/")
    assert caption.startswith("T" * prompts.MAX_TITLE_CHARS + "\n\nword")


def test_caption_without_site(built, targets, tmp_path):
    publish.run(make_config(publish={"telegram": BOTH["telegram"]}), built, tmp_path)
    assert targets.sent[0]["caption"] == "Big Day\n\nWhat happened."
    assert built.state["status"] == "published"


def test_no_double_publish_on_rerun(both, built, targets, tmp_path):
    publish.run(both, built, tmp_path)
    targets.calls.clear()
    publish.run(both, built, tmp_path)
    assert targets.calls == []


def test_one_target_failing_keeps_the_other(both, built, targets, tmp_path):
    targets.fail["telegram"] = telegram.TelegramError("chat not found")
    with pytest.raises(StepError, match="telegram.*chat not found"):
        publish.run(both, built, tmp_path)
    assert built.read_json("published.json") == {"site": {"url": URL}}
    assert built.state["status"] == "built"
    targets.calls.clear()
    publish.run(both, built, tmp_path)
    assert targets.calls == ["telegram"] and built.state["status"] == "published"


def test_site_failing_does_not_stop_telegram(both, built, targets, tmp_path):
    targets.fail["site"] = site.SiteError("push failed")
    with pytest.raises(StepError, match="site.*push failed"):
        publish.run(both, built, tmp_path)
    assert built.read_json("published.json") == {"telegram": {"message_id": 42}}
    assert built.state["status"] == "built"


def test_disabled_targets(cfg, built, targets, tmp_path):
    publish.run(cfg, built, tmp_path)
    assert targets.calls == [] and built.state["status"] == "built" and not built.has("published.json")


def test_refuses_unbuilt_episode(both, ep, targets, tmp_path):
    with pytest.raises(StepError, match="episode.mp3"):
        publish.run(both, ep, tmp_path)
    assert targets.calls == []


def test_missing_token_is_a_failed_target(both, built, targets, tmp_path, monkeypatch):
    monkeypatch.delenv(TOKEN_ENV)
    with pytest.raises(StepError, match="telegram"):
        publish.run(both, built, tmp_path)
    assert targets.calls == ["site"]
