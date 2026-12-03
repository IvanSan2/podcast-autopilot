"""Step 1: collect news from every configured source into items.json."""
import logging
from datetime import datetime, timedelta, timezone
from xml.etree.ElementTree import ParseError

from podcast_autopilot.episode import StepError
from podcast_autopilot.net import NetError
from podcast_autopilot.sources import fetch_rss, fetch_telegram

log = logging.getLogger(__name__)


def run(cfg, ep, project_dir, *, now: datetime | None = None) -> None:
    since = (now or datetime.now(timezone.utc)) - timedelta(days=cfg.sources.period_days)
    jobs = [(fetch_rss, s) for s in cfg.sources.rss] + [(fetch_telegram, s) for s in cfg.sources.telegram]
    by_url = {}
    for fetch, source in jobs:
        try:
            found = fetch(source, since)
        except (NetError, ValueError, ParseError) as err:  # ValueError covers defusedxml refusals
            log.warning("skipping source %s: %s", source, err)
            continue
        if not found:  # an Atom feed or a misspelt channel looks just like a quiet week
            log.warning("source %s gave no news from the last %d days; it must be an RSS 2.0 feed or a public "
                        "Telegram channel", source, cfg.sources.period_days)
        for item in found:
            by_url.setdefault(item.url, item)
    if not by_url:
        raise StepError("no news items")
    items = sorted(by_url.values(), key=lambda i: i.published, reverse=True)
    ep.write_json("items.json", [{**vars(i), "published": i.published.isoformat()} for i in items])
