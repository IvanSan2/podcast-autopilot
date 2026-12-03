import logging
from datetime import datetime, timezone

import pytest

from conftest import make_config
from podcast_autopilot.episode import StepError
from podcast_autopilot.steps import collect
from test_sources import entry, rss_page

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


def day(d):
    return datetime(2026, 12, d, 9, 0, tzinfo=timezone.utc)


def test_collect_merges_dedupes_sorts(ep, fake_http):
    cfg = make_config(sources={"rss": ["https://a.test/feed", "https://b.test/feed"]})
    fake_http.add("GET", "a.test", content=rss_page([entry(1, day(3)), entry(2, day(5))]))
    fake_http.add("GET", "a.test", status=404)
    fake_http.add("GET", "b.test", content=rss_page([entry(1, day(3)), entry(3, day(4))]))
    fake_http.add("GET", "b.test", status=404)
    collect.run(cfg, ep, None, now=NOW)
    items = ep.read_json("items.json")
    assert [i["url"] for i in items] == ["https://x/2", "https://x/3", "https://x/1"]
    assert items[0]["published"] == "2026-12-05T09:00:00+00:00"


def test_collect_survives_one_bad_source(ep, fake_http, caplog):
    cfg = make_config(sources={"rss": ["https://bad.test/feed", "https://ok.test/feed"]})
    for _ in range(3):
        fake_http.add("GET", "bad.test", status=500)
    fake_http.add("GET", "ok.test", content=rss_page([entry(1, day(5))]))
    fake_http.add("GET", "ok.test", status=404)
    with caplog.at_level(logging.WARNING):
        collect.run(cfg, ep, None, now=NOW)
    assert [i["url"] for i in ep.read_json("items.json")] == ["https://x/1"]
    assert "bad.test" in caplog.text


def test_source_with_no_news_is_named(ep, fake_http, caplog):
    cfg = make_config(sources={"rss": ["https://ok.test/feed", "https://atom.test/feed"]})
    fake_http.add("GET", "ok.test", content=rss_page([entry(1, day(5))]))
    fake_http.add("GET", "ok.test", status=404)
    fake_http.add("GET", "atom.test", content=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry/></feed>')
    with caplog.at_level(logging.WARNING):
        collect.run(cfg, ep, None, now=NOW)
    [record] = caplog.records
    assert "https://atom.test/feed" in record.getMessage() and "7 days" in record.getMessage()


def test_collect_fails_on_zero_items(cfg, ep, fake_http):
    fake_http.add("GET", "example.com", content=rss_page([]))
    with pytest.raises(StepError, match="no news items"):
        collect.run(cfg, ep, None, now=NOW)
    assert not ep.has("items.json")


def test_since_is_now_minus_period_days(ep, fake_http):
    cfg = make_config(sources={"period_days": 7})
    old = datetime(2026, 11, 28, 9, tzinfo=timezone.utc)
    fake_http.add("GET", "example.com", content=rss_page([entry(1, day(5)), entry(2, old)]))
    collect.run(cfg, ep, None, now=NOW)
    assert [i["url"] for i in ep.read_json("items.json")] == ["https://x/1"]
