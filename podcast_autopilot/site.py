"""The showcase: MP3 files, an RSS feed and a small page in a git clone served by GitHub Pages.

Feed requirements checked against Apple's public podcast requirements page (Spotify's help pages were not
reachable, so its list comes from the task brief): RSS 2.0 with the itunes namespace and a UTF-8 declaration;
channel title, description, language, itunes:image (artwork), itunes:category, itunes:explicit; per episode an
enclosure with url, length and type, a never-changing unique guid, and pubDate in RFC 2822. The host must answer
HTTP HEAD and byte-range requests (GitHub Pages does), and file names must be ASCII (episodes/<day>.mp3 is).
"""
import html
import json
import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

from .episode import Episode

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ET.register_namespace("itunes", ITUNES)
_RTL = {"he", "ar"}


class SiteError(Exception):
    """The showcase could not be updated or pushed."""


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


_KEYS = {"day", "title", "description", "file", "bytes", "seconds", "published", "guid"}


def _parse(text: str, where) -> list[dict]:
    try:
        episodes = json.loads(text)
    except ValueError:
        episodes = None
    if isinstance(episodes, list) and all(isinstance(e, dict) and _KEYS <= e.keys() for e in episodes):
        return episodes
    raise SiteError(f"episodes.json is not valid: {where}")


def _load(repo: Path) -> list[dict]:
    f = Path(repo) / "episodes.json"
    if not f.exists():
        return []
    try:
        text = f.read_text(encoding="utf-8")
    except (OSError, ValueError):
        text = ""
    return _parse(text, f)


def _save(repo: Path, episodes: list[dict]) -> None:
    _write(Path(repo) / "episodes.json", json.dumps(episodes, ensure_ascii=False, indent=2).encode("utf-8"))


def _base(cfg) -> str:
    return cfg.publish.site.base_url.rstrip("/") + "/"


def _public_text(cfg) -> str:
    return cfg.podcast.description or cfg.podcast.about


def _newest_first(episodes: list[dict]) -> list[dict]:
    return sorted(episodes, key=lambda e: e["day"], reverse=True)


def _cover_name(cfg) -> str | None:
    return "cover" + Path(cfg.podcast.cover).suffix.lower() if cfg.podcast.cover else None


def add_episode(repo: Path, entry: dict, mp3: Path) -> bool:
    """Copy the MP3 in and record the entry; False when the day is already listed."""
    repo = Path(repo)
    episodes = _load(repo)
    if any(e["day"] == entry["day"] for e in episodes):
        return False
    _write(repo / entry["file"], Path(mp3).read_bytes())  # the file first: a listed episode always has its audio
    _save(repo, [*episodes, entry])
    return True


def build_feed(cfg, episodes: list[dict]) -> bytes:
    base = _base(cfg)
    site = cfg.publish.site
    rss = ET.Element("rss", version="2.0")
    ch = ET.SubElement(rss, "channel")

    def add(parent, tag, text=None, **attrs):
        el = ET.SubElement(parent, tag, attrs)
        if text is not None:
            el.text = text
        return el

    add(ch, "title", cfg.podcast.title)
    add(ch, "link", base)
    add(ch, "language", cfg.podcast.language)
    add(ch, "description", _public_text(cfg))
    add(ch, f"{{{ITUNES}}}author", cfg.podcast.title)
    add(ch, f"{{{ITUNES}}}explicit", "false" if cfg.tone.profanity == "none" else "true")
    ET.SubElement(ch, f"{{{ITUNES}}}category", {"text": site.category})
    if cfg.podcast.cover:
        ET.SubElement(ch, f"{{{ITUNES}}}image", {"href": base + _cover_name(cfg)})
    if site.owner_email:
        owner = ET.SubElement(ch, f"{{{ITUNES}}}owner")
        add(owner, f"{{{ITUNES}}}email", site.owner_email)
    for e in _newest_first(episodes):
        item = ET.SubElement(ch, "item")
        add(item, "title", e["title"])
        add(item, "description", e["description"])
        ET.SubElement(item, "enclosure", {"url": base + e["file"], "length": str(e["bytes"]), "type": "audio/mpeg"})
        add(item, "guid", e["guid"], isPermaLink="false")
        add(item, "pubDate", e["published"])
        add(item, f"{{{ITUNES}}}duration", str(int(e["seconds"])))
    body = ET.tostring(rss, encoding="unicode")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n").encode("utf-8")


_CSS = """:root{color-scheme:light dark}
body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:0 auto;padding:1rem 16px}
h1{margin:.5rem 0 .25rem}
article{border-top:1px solid #8886;margin-top:1.5rem;padding-top:.5rem}
h2{font-size:1.15rem;margin:.25rem 0}
time{opacity:.7;font-size:.9rem}
audio{width:100%;margin-top:.5rem}
"""


def build_index(cfg, episodes: list[dict]) -> str:
    e_ = html.escape
    base = _base(cfg)
    lang = cfg.podcast.language
    rtl = ' dir="rtl"' if lang in _RTL else ""
    cards = "".join(
        f"<article><time>{e_(e['day'])}</time><h2>{e_(e['title'])}</h2><p>{e_(e['description'])}</p>"
        f'<audio controls preload="none" src="{e_(base + e["file"], quote=True)}"></audio></article>\n'
        for e in _newest_first(episodes))
    return (f'<!doctype html>\n<html lang="{e_(lang, quote=True)}"{rtl}>\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{e_(cfg.podcast.title)}</title>\n<style>\n{_CSS}</style>\n</head>\n<body>\n"
            f"<h1>{e_(cfg.podcast.title)}</h1>\n<p>{e_(_public_text(cfg))}</p>\n"
            f'<p><a href="feed.xml">RSS</a></p>\n{cards}</body>\n</html>\n')


_URL_CREDENTIALS = re.compile(r"://[^/\s]*@")  # up to the last @ before the path


def _clean(text: str) -> str:
    return _URL_CREDENTIALS.sub("://***@", text)


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # pythonw: no console
    except OSError as err:
        raise SiteError(_clean(f"cannot run git: {err}")) from err
    if done.returncode != 0:
        raise SiteError(f"git {args[0]} failed: {_clean((done.stderr or '').strip())[-500:]}")
    return done.stdout or ""


def _toplevel(folder: Path) -> str | None:
    """The top folder of the git work tree that holds folder, or None."""
    if not Path(folder).is_dir():
        return None
    try:
        return _git(folder, "rev-parse", "--show-toplevel").strip() or None
    except SiteError:
        return None


def _require_clone(repo: Path) -> None:
    """Refuse anything but the top level of a git work tree: a plain folder would resolve to a parent repository."""
    top = _toplevel(repo)
    if not (top and os.path.samefile(top, repo)):
        raise SiteError(f"the showcase is not a git clone: {repo}")


def require_showcase(repo: Path, project_dir: Path) -> None:
    """Refuse a showcase that cannot be published to safely; reads only, writes nothing.

    It must be a clone of its own, not the code repository, with an upstream branch that it is not behind (what
    was pushed is read from it, and publish resets onto it) and a commit author set in the clone itself (otherwise
    git would sign with the global one)."""
    _require_clone(repo)
    code = _toplevel(project_dir)
    if code and os.path.samefile(code, repo):
        raise SiteError(f"the showcase is the code repository itself; use a clone of a separate repository: {repo}")
    try:
        _git(repo, "rev-parse", "@{u}")
    except SiteError:
        raise SiteError(f"the showcase clone has no upstream branch; run this once in {repo}: "
                        "git push -u origin HEAD") from None
    try:
        _git(repo, "merge-base", "--is-ancestor", "@{u}", "HEAD")
    except SiteError:  # resetting onto a commit the clone lacks would undo that commit in the next push
        raise SiteError(f"the showcase clone is behind its upstream branch; run this once in {repo}: "
                        "git pull --no-rebase") from None  # a bare pull may refuse to join diverged branches
    for key in ("user.name", "user.email"):
        try:
            value = _git(repo, "config", "--local", key).strip()  # only checked, never shown
        except SiteError:
            value = ""
        if not value:
            raise SiteError(f"the showcase clone has no commit author of its own, so git would use the global one; "
                            f'run these once in {repo}: git config user.name "<name>" and '
                            'git config user.email "<e-mail>", with the name and e-mail of the code repository')


def _pushed_days(repo: Path) -> set[str]:
    """The days listed in the upstream branch's episodes.json, as this clone last pushed it."""
    if not _git(repo, "ls-tree", "--name-only", "@{u}", "episodes.json").strip():
        return set()
    return {e["day"] for e in _parse(_git(repo, "show", "@{u}:episodes.json"), "the pushed episodes.json")}


def push(repo: Path, message: str, *, dry_run: bool = False) -> None:
    _require_clone(repo)
    if dry_run:
        _git(repo, "push", "--dry-run")
        return
    _git(repo, "add", "-A")
    if _git(repo, "status", "--porcelain").strip():
        _git(repo, "commit", "-m", message)
    _git(repo, "push")


def publish(cfg, ep: Episode, project_dir: Path) -> str:
    """Add the episode, rebuild the feed and the page, push. Safe to repeat: a repeat only rebuilds and pushes.

    The clone is first put in line with what was pushed: an entry left by a failed push is dropped when it is of
    another day (that episode goes out only with its own publish) and replaced by this build when it is this day's."""
    project_dir = Path(project_dir)
    repo = project_dir / cfg.publish.site.repo_path  # an absolute repo_path wins
    base = _base(cfg)
    day, meta = ep.state["day"], ep.read_json("meta.json")
    entry = {"day": day, "title": meta["title"], "description": meta["description"], "file": f"episodes/{day}.mp3",
             "bytes": meta["bytes"], "seconds": meta["seconds"], "published": format_datetime(datetime.now(timezone.utc)),
             "guid": base + f"episodes/{day}.mp3"}
    require_showcase(repo, project_dir)  # before anything is written
    # A failed push's commit never goes out; its files are sorted out below. Any other commit not pushed yet is
    # undone with it and its changes go out inside this episode's commit.
    _git(repo, "reset", "--soft", "@{u}")
    pushed = _pushed_days(repo)
    episodes = _load(repo)
    audio = (repo / "episodes").resolve()
    for e in episodes:
        if e["day"] == day and day not in pushed:
            entry["published"] = e["published"]  # the first attempt's date; the audio and the text are this build's
        elif e["day"] not in pushed:
            own = f"episodes/{e['day']}.mp3"  # the audio this program writes for that day
            # the list can be edited by hand: delete no other file, and nothing outside the episodes folder
            if e["file"] == own and (repo / own).resolve().parent == audio:
                (repo / own).unlink(missing_ok=True)
    _save(repo, [e for e in episodes if e["day"] in pushed])
    add_episode(repo, entry, ep.path("episode.mp3"))
    episodes = _load(repo)
    if cfg.podcast.cover:
        _write(repo / _cover_name(cfg), (project_dir / cfg.podcast.cover).read_bytes())
    _write(repo / "feed.xml", build_feed(cfg, episodes))
    _write(repo / "index.html", build_index(cfg, episodes).encode("utf-8"))
    _write(repo / ".nojekyll", b"")
    push(repo, f"Episode {day}: {meta['title']}")
    return base + entry["file"]
