from datetime import datetime, timezone
from email.utils import format_datetime

import pytest
import requests
from defusedxml import EntitiesForbidden

from podcast_autopilot.sources import fetch_rss, fetch_telegram

SINCE = datetime(2026, 12, 1, tzinfo=timezone.utc)
NEW = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
OLD = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)


def rss_page(items):
    """items: dicts with link, title, date (datetime or raw string), optional body / description."""
    out = ""
    for it in items:
        date = it["date"] if isinstance(it["date"], str) else format_datetime(it["date"])
        pub = f"<pubDate>{date}</pubDate>" if date else ""
        body = f"<content:encoded><![CDATA[{it['body']}]]></content:encoded>" if "body" in it else ""
        out += (f"<item><title>{it['title']}</title><link>{it['link']}</link>{pub}"
                f"<description><![CDATA[{it.get('description', '')}]]></description>{body}</item>")
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            f"<channel><title>t</title>{out}</channel></rss>").encode()


def tg_page(posts):
    """posts: (number, datetime, text or None)."""
    out = ""
    for num, when, text in posts:
        body = f'<div class="tgme_widget_message_text js-message_text">{text}</div>' if text else ""
        out += (f'<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="chan/{num}">'
                f'{body}<a class="tgme_widget_message_date" href="https://t.me/chan/{num}">'
                f'<time datetime="{when.isoformat()}" class="time">10:00</time></a></div></div>')
    return f'<html><body><section class="tgme_channel_history">{out}</section></body></html>'.encode()


def entry(n, date=NEW, **kw):
    return {"link": f"https://x/{n}", "title": f"T{n}", "date": date, **kw}


def test_rss_pages_back_until_old(fake_http):
    fake_http.add("GET", "https://x/feed", content=rss_page([entry(1), entry(2)]))
    fake_http.add("GET", "paged=2", content=rss_page([entry(3), entry(4, OLD)]))
    items = fetch_rss("https://x/feed", SINCE)
    assert [i.url for i in items] == ["https://x/1", "https://x/2", "https://x/3"]
    assert len(fake_http.calls) == 2  # paged=3 never requested
    assert items[0].source == "x" and items[0].published.tzinfo is not None


def test_rss_stops_on_repeat(fake_http):
    page = rss_page([entry(1), entry(2)])
    fake_http.add("GET", "https://x/feed", content=page)
    fake_http.add("GET", "paged=2", content=page)
    assert len(fetch_rss("https://x/feed", SINCE)) == 2


def test_rss_stops_on_404(fake_http):
    fake_http.add("GET", "https://x/feed", content=rss_page([entry(1)]))
    fake_http.add("GET", "paged=2", status=404)
    assert [i.url for i in fetch_rss("https://x/feed", SINCE)] == ["https://x/1"]


def test_rss_paged_url_with_query(fake_http):
    fake_http.add("GET", "feed?cat=1", content=rss_page([entry(1)]))
    fake_http.add("GET", "feed?cat=1&paged=2", status=404)
    fetch_rss("https://x/feed?cat=1", SINCE)
    assert fake_http.calls[1]["url"] == "https://x/feed?cat=1&paged=2"


def test_rss_text(fake_http):
    fake_http.add("GET", "https://x/feed", content=rss_page([
        entry(1, body="<p>A &amp; B</p>", description="short"),
        entry(2, description="<p>only description</p>")]))
    fake_http.add("GET", "paged=2", status=404)
    items = fetch_rss("https://x/feed", SINCE)
    assert items[0].text == "A & B"
    assert items[1].text == "only description"


def test_rss_skips_item_without_date(fake_http):
    fake_http.add("GET", "https://x/feed", content=rss_page([entry(1, date=""), entry(2, date="not a date"), entry(3)]))
    fake_http.add("GET", "paged=2", status=404)
    assert [i.url for i in fetch_rss("https://x/feed", SINCE)] == ["https://x/3"]


def test_rss_rejects_entity_bomb(fake_http):
    bomb = (b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
            b"<rss><channel><item><title>&b;</title></item></channel></rss>")
    fake_http.add("GET", "https://x/feed", content=bomb)
    with pytest.raises(EntitiesForbidden):
        fetch_rss("https://x/feed", SINCE)


def test_telegram_parses_and_pages(fake_http):
    fake_http.add("GET", "https://t.me/s/chan", content=tg_page([(12, NEW, "Second"), (11, NEW, "First")]))
    fake_http.add("GET", "https://t.me/s/chan?before=11", content=tg_page([(10, NEW, "Zero"), (9, OLD, "Ancient")]))
    items = fetch_telegram("@chan", SINCE)
    assert [i.url for i in items] == ["https://t.me/chan/12", "https://t.me/chan/11", "https://t.me/chan/10"]
    assert items[0].source == "t.me/chan" and items[0].text == "Second"
    assert len(fake_http.calls) == 2


def test_telegram_title_is_first_line(fake_http):
    long = "x" * 300
    fake_http.add("GET", "https://t.me/s/chan", content=tg_page([(2, NEW, f"{long}<br/>tail"), (1, OLD, "o")]))
    assert fetch_telegram("chan", SINCE)[0].title == "x" * 100


def test_telegram_skips_post_without_text(fake_http):
    fake_http.add("GET", "https://t.me/s/chan", content=tg_page([(2, NEW, None), (1, NEW, "Words")]))
    fake_http.add("GET", "before=1", status=404)
    assert [i.url for i in fetch_telegram("chan", SINCE)] == ["https://t.me/chan/1"]


def fail_network(fake_http, part):
    for _ in range(3):  # net.request retries three times before raising NetError
        fake_http.add("GET", part, exc=requests.ConnectionError("down"))


def test_rss_keeps_items_when_later_page_fails_on_network(fake_http):
    fake_http.add("GET", "https://x/feed", content=rss_page([entry(1)]))
    fail_network(fake_http, "paged=2")
    assert [i.url for i in fetch_rss("https://x/feed", SINCE)] == ["https://x/1"]


def test_rss_keeps_items_when_later_page_is_not_xml(fake_http):
    fake_http.add("GET", "https://x/feed", content=rss_page([entry(1)]))
    fake_http.add("GET", "paged=2", content=b"<html><body>oops")
    assert [i.url for i in fetch_rss("https://x/feed", SINCE)] == ["https://x/1"]


def test_telegram_keeps_items_when_later_page_fails_on_network(fake_http):
    fake_http.add("GET", "https://t.me/s/chan", content=tg_page([(2, NEW, "Two"), (1, NEW, "One")]))
    fail_network(fake_http, "before=1")
    assert [i.url for i in fetch_telegram("chan", SINCE)] == ["https://t.me/chan/2", "https://t.me/chan/1"]


def test_rss_skips_entry_without_link_and_uses_http_guid(fake_http):
    page = (b'<rss><channel>'
            b'<item><title>a</title><pubDate>Thu, 03 Dec 2026 10:00:00 +0000</pubDate></item>'
            b'<item><title>b</title><guid>not a url</guid><pubDate>Thu, 03 Dec 2026 10:00:00 +0000</pubDate></item>'
            b'<item><title>c</title><guid>https://x/guid-c</guid><pubDate>Thu, 03 Dec 2026 10:00:00 +0000</pubDate></item>'
            b'</channel></rss>')
    fake_http.add("GET", "https://x/feed", content=page)
    fake_http.add("GET", "paged=2", status=404)
    assert [i.url for i in fetch_rss("https://x/feed", SINCE)] == ["https://x/guid-c"]
