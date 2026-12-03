"""The real steps together. Only the news feed, the models, the speech service and Telegram are fakes; ffmpeg
and git are real, and the showcase is pushed to a bare repository on disk."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from podcast_autopilot import pipeline, prompts
from podcast_autopilot.episode import StepError
from conftest import git, make_config
from test_script import answer
from test_sources import entry, rss_page

TODAY = date(2026, 12, 6)


@pytest.fixture
def world(tmp_path, showcase, fake_speech, fake_http, fake_llm, preflight_ok, monkeypatch):
    """Site and Telegram on; one feed with three stories; every paid answer queued once, the speech in five
    segments: hi (introduction), one and two (the stories), sum (conclusion), bye (outro)."""
    _, remote = showcase
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test-bot-token")
    cfg = make_config(podcast={"target_minutes": 2, "news_count": 2},
                      sources={"rss": ["https://news.example/feed"]},
                      publish={"site": {"enabled": True, "repo_path": "showcase", "base_url": "https://pod.example/"},
                               "telegram": {"enabled": True, "channel": "@chan"}})
    now = datetime.now(timezone.utc)
    fake_http.add("GET", "news.example/feed", content=rss_page(
        [entry(i, now - timedelta(hours=i), title=f"Story {i}", description=f"Text {i}") for i in (1, 2, 3)]))
    fake_http.add("GET", "paged=2", status=404)
    fake_http.add("POST", "/sendAudio", json={"ok": True, "result": {"message_id": 7}})
    budget = prompts.words_budget(cfg)
    fake_llm.answers += [{"picks": [{"index": 2, "reason": "r"}, {"index": 0, "reason": "r"}]},
                         answer(budget["news"], "one"), answer(budget["news"], "two"),
                         answer(budget["introduction"], "hi"), answer(budget["conclusion"], "sum"),
                         answer(budget["outro"], "bye"), {"title": "Harbour week", "description": "Two stories."}]
    fake_speech.seconds = 15.0
    return SimpleNamespace(cfg=cfg, project=tmp_path, remote=remote, http=fake_http, llm=fake_llm,
                           speech=fake_speech)


def run(world):
    return pipeline.run_episode(world.cfg, world.project, today=TODAY)


def counts(world):
    return len(world.http.calls), len(world.llm.calls), len(world.speech.calls)


def first_words(calls) -> list[str]:
    return [call["input"][0]["text"].split()[0] for call in calls]


def test_real_steps_build_and_publish_once(world):
    ep = run(world)
    assert ep.state["status"] == "published" and ep.state["done"] == pipeline.ORDER
    assert set(ep.read_json("published.json")) == {"site", "telegram"}
    assert "Harbour week" in git("show", "HEAD:feed.xml", cwd=world.remote)
    assert counts(world) == (3, 7, 5)  # the feed and its page 2, then Telegram; select, 5 segments, title; speech
    assert first_words(world.speech.calls) == ["hi", "one", "two", "sum", "bye"]

    with pytest.raises(StepError, match="already built"):
        run(world)
    assert counts(world) == (3, 7, 5)


def test_failed_speech_continues_without_paying_twice(world):
    world.speech.fail_on = {2}  # the second story
    with pytest.raises(StepError, match="voice failed"):
        run(world)
    assert counts(world) == (2, 7, 3)
    world.speech.fail_on = set()
    ep = run(world)
    assert ep.state["status"] == "published"
    assert counts(world) == (3, 7, 6)  # no collect and no text call again; Telegram once
    assert first_words(world.speech.calls[3:]) == ["two", "sum", "bye"]  # only the segments without audio
