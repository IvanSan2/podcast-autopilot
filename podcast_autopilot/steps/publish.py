"""Publish step: the showcase, then the Telegram channel; each success is recorded at once in published.json."""
import logging
from pathlib import Path

from .. import site, telegram
from ..config import require_env
from ..episode import Episode, StepError

log = logging.getLogger(__name__)


def _caption(cfg, meta: dict) -> str:
    """Title, blank line, description and, when the showcase is on, its address; the description gives way."""
    link = ("\n" + cfg.publish.site.base_url) if cfg.publish.site.enabled else ""
    room = telegram.CAPTION_LIMIT - len(meta["title"]) - 2 - len(link)
    description = meta["description"]
    if len(description) > room:
        description = description[:max(room - 1, 0)].rstrip() + "…"
    return f"{meta['title']}\n\n{description}{link}"


def run(cfg, ep: Episode, project_dir: Path) -> None:
    if not ep.has("episode.mp3"):
        raise StepError("there is no episode.mp3 to publish; build the episode first")
    published = ep.read_json("published.json") if ep.has("published.json") else {}
    meta = ep.read_json("meta.json")
    failed = {}
    enabled = []

    def attempt(name, action):
        enabled.append(name)
        if name in published:
            return
        try:
            published[name] = action()
        except Exception as err:  # one target failing must not stop the other
            failed[name] = str(err) if isinstance(err, (StepError, site.SiteError, telegram.TelegramError)) \
                else f"{type(err).__name__}: {err}"
            log.error("publishing to %s failed: %s", name, failed[name])
        else:
            ep.write_json("published.json", published)  # at once: a later failure must not lose it
            log.info("published to %s", name)

    if cfg.publish.site.enabled:
        attempt("site", lambda: {"url": site.publish(cfg, ep, project_dir)})
    if cfg.publish.telegram.enabled:
        attempt("telegram", lambda: {"message_id": telegram.send_audio(
            require_env("TELEGRAM_BOT_TOKEN"), cfg.publish.telegram.channel, ep.path("episode.mp3"),
            title=meta["title"], performer=cfg.podcast.title, caption=_caption(cfg, meta))})
    if failed:
        raise StepError("; ".join(f"{name}: {reason}" for name, reason in failed.items()))
    if enabled:
        ep.mark_published()
