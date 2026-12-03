"""News sources: RSS feeds and public Telegram channel pages. All text here is untrusted third-party data."""
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

from bs4 import BeautifulSoup
from defusedxml import ElementTree

from podcast_autopilot.net import NetError, request

log = logging.getLogger(__name__)
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


@dataclass
class NewsItem:
    source: str
    url: str
    title: str
    published: datetime  # timezone-aware, UTC
    text: str


def _get(url: str, first: bool) -> bytes | None:
    """The body, or None for a failed later page. A failed first page raises."""
    resp = request("GET", url)
    if resp.ok:
        return resp.content
    if first:
        raise NetError(f"GET {urlsplit(url).netloc} answered {resp.status_code}")
    return None


def _plain(html: str) -> str:
    return BeautifulSoup(html, "html.parser").get_text("\n", strip=True)


def _rss_items(body: bytes, source: str) -> list[tuple[str, NewsItem | None]]:
    """(repeat key, item) per feed entry; item is None when the entry has no usable date."""
    out = []
    for node in ElementTree.fromstring(body).iter("item"):
        link = (node.findtext("link") or "").strip()
        guid = (node.findtext("guid") or "").strip()
        link = link or (guid if guid.startswith(("http://", "https://")) else "")
        if not link:
            continue  # without a usable URL the item cannot be told apart from others
        key = link
        try:
            published = parsedate_to_datetime(node.findtext("pubDate") or "").astimezone(timezone.utc)
        except (TypeError, ValueError):
            out.append((key, None))
            continue
        html = node.findtext(_CONTENT) or node.findtext("description") or ""
        out.append((key, NewsItem(source, link, _plain(node.findtext("title") or ""), published, _plain(html))))
    return out


def fetch_rss(feed_url: str, since: datetime, *, max_pages: int = 20) -> list[NewsItem]:
    source = urlsplit(feed_url).hostname or feed_url
    items: list[NewsItem] = []
    seen: set[str] = set()
    for page in range(1, max_pages + 1):
        url = feed_url if page == 1 else f"{feed_url}{'&' if '?' in feed_url else '?'}paged={page}"
        try:
            body = _get(url, first=page == 1)
            entries = _rss_items(body, source) if body is not None else None
        except (NetError, ParseError) as err:
            if page == 1:
                raise
            log.warning("stopped paging %s at page %d: %s", source, page, err)
            break
        if entries is None:
            break
        keys = {k for k, _ in entries}
        if not entries or keys <= seen:
            break
        seen |= keys
        items += [i for _, i in entries if i and i.published >= since]
        # a dated entry older than the window means further pages are older still
        if any(i and i.published < since for _, i in entries):
            break
    return items


def fetch_telegram(channel: str, since: datetime, *, max_pages: int = 20) -> list[NewsItem]:
    name = channel.lstrip("@")
    items: list[NewsItem] = []
    before = None
    for _ in range(max_pages):
        url = f"https://t.me/s/{name}" + (f"?before={before}" if before else "")
        try:
            body = _get(url, first=before is None)
        except NetError as err:
            if before is None:
                raise
            log.warning("stopped paging t.me/%s: %s", name, err)
            break
        if body is None:
            break
        ids, reached_old = [], False
        for msg in BeautifulSoup(body, "html.parser").select("div.tgme_widget_message[data-post]"):
            ids.append(int(msg["data-post"].rsplit("/", 1)[1]))
            stamp = msg.select_one("time[datetime]")
            if stamp is None:
                continue
            published = datetime.fromisoformat(stamp["datetime"]).astimezone(timezone.utc)
            if published < since:
                reached_old = True
                continue
            box = msg.select_one(".tgme_widget_message_text")
            text = box.get_text("\n", strip=True) if box else ""
            if text:
                items.append(NewsItem(f"t.me/{name}", f"https://t.me/{name}/{ids[-1]}", text.split("\n")[0][:100],
                                      published, text))
        if reached_old or not ids or (before is not None and min(ids) >= before):
            break
        before = min(ids)
    return items
