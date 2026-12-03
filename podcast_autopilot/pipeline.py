"""Runs the steps of one episode in order, continues a failed one, and makes the sample fragment."""
import logging
import os
import shutil
import traceback
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from xml.etree.ElementTree import ParseError

from . import audio, openrouter, prompts, site, sources
from .episode import STEPS, AlreadyBuilt, Episode, StepError, find_episode, latest_episode
from .net import NetError
from .steps import script, voice

ORDER = list(STEPS)
_SECRETS = ("OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN")
_LOCK_AT = 1 << 20  # Windows locks a byte range nobody else can read: keep it far from the process id

log = logging.getLogger(__name__)

if os.name == "nt":
    import msvcrt

    def _lock(file, on: bool) -> None:
        file.seek(_LOCK_AT)  # msvcrt locks from the current position
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK if on else msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(file, on: bool) -> None:
        fcntl.flock(file, (fcntl.LOCK_EX | fcntl.LOCK_NB) if on else fcntl.LOCK_UN)


# Not re-entrant: a nested call in the same process opens a second handle and is refused like another process.
@contextmanager
def run_lock(project_dir: Path, podcast_id: str):
    """Hold episodes/<podcast id>/run.lock while one run lasts; StepError when another run holds it.

    The system drops the lock when the process ends for any reason, so a crash leaves no stale lock."""
    folder = Path(project_dir) / "episodes" / podcast_id
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "run.lock", "a+b") as file:  # opening does not truncate: the holder's id stays readable
        try:
            _lock(file, True)
        except OSError:
            try:
                file.seek(0)
                holder = file.read(20).decode(errors="replace").strip()
            except OSError:
                holder = ""
            raise StepError("another run is in progress for this podcast"
                            + (f" (process {holder})" if holder else "")) from None
        try:
            file.truncate(0)
            file.write(str(os.getpid()).encode())
            file.flush()
            yield
        finally:
            _lock(file, False)


def _redact(text: str) -> str:
    for name in _SECRETS:
        if value := os.environ.get(name):
            text = text.replace(value, "***")
    return text


def mask_secrets(record: logging.LogRecord) -> bool:
    """A log handler filter: the keys in the record's message become ***. It never drops a record."""
    record.msg, record.args = _redact(record.getMessage()), None
    return True


def preflight(cfg, project_dir: Path, *, publish: bool) -> list[str]:
    """Problems found without spending money; an empty list means a run can start."""
    problems = []
    has_key = bool(os.environ.get("OPENROUTER_API_KEY"))
    if not has_key:
        problems.append("OPENROUTER_API_KEY is not set; put it in the .env file next to the config")
    for program in ("ffmpeg", "ffprobe"):
        if shutil.which(program) is None:
            problems.append(f"{program} was not found; install ffmpeg and make sure it is on PATH")
    budget = prompts.words_budget(cfg)
    longest = max(budget, key=budget.get)
    if budget[longest] > prompts.MAX_BUDGET_WORDS:  # a speech request would cut the segment off
        fix = f"lower podcast.target_minutes (now {cfg.podcast.target_minutes})"
        if longest == "news":
            fix += f" or raise podcast.news_count (now {cfg.podcast.news_count})"
        problems.append(f"a {longest} segment would be about {budget[longest]} words, but only about "
                        f"{prompts.MAX_BUDGET_WORDS} fit safely in one speech request; {fix}")
    dialogue = cfg.models.voice_mode == "dialogue"
    first, second = (host.voices.dialogue for host in cfg.hosts)
    if dialogue and first == second:
        problems.append(f"both hosts have the dialogue voice {first!r}; the dialogue model needs two different "
                        "voices, so pick another one for one of the hosts")
    if has_key:  # listing voices needs the key
        model = cfg.models.voice_dialogue if dialogue else cfg.models.voice_per_line
        try:
            offered = openrouter.list_voices(model)
        except openrouter.OpenRouterError as err:
            problems.append(f"cannot list the voices of {model}: {err}")
        else:
            for host in cfg.hosts:
                name = host.voices.dialogue if dialogue else host.voices.per_line
                if name not in offered:
                    problems.append(f"{host.name}'s voice {name!r} is not offered by {model}")
    for what in ("cover", "music"):
        if setting := getattr(cfg.podcast, what):
            path = Path(project_dir) / setting  # an absolute setting replaces the base
            if not path.is_file():
                problems.append(f"the {what} file was not found: {path}")
    if publish and cfg.publish.site.enabled:
        repo = Path(project_dir) / cfg.publish.site.repo_path
        try:
            site.require_showcase(repo, project_dir)
            site.push(repo, "", dry_run=True)
        except site.SiteError as err:
            problems.append(f"the showcase cannot be published to: {err}")
    if publish and cfg.publish.telegram.enabled and not os.environ.get("TELEGRAM_BOT_TOKEN"):
        problems.append("TELEGRAM_BOT_TOKEN is not set; put it in the .env file next to the config")
    return problems


def _check(cfg, project_dir: Path, *, publish: bool) -> None:
    if problems := preflight(cfg, project_dir, publish=publish):
        raise StepError("the check found problems: " + "; ".join(problems))


def pick_episode(root: Path, podcast_id: str, *, today: date, planned_for: datetime | None = None,
                 redo: str | None = None, resume_day: date | None = None, publish: bool = False) -> Episode:
    """The episode a run works on: the one of resume_day, or today's, created when there is none yet."""
    day = resume_day or today
    ep = find_episode(root, podcast_id, day)
    if ep is None:
        if resume_day:
            raise StepError(f"there is no episode of {day} to resume")
        return Episode.create(root, podcast_id, today, planned_for)
    if ep.state["status"] in ("built", "published") and not redo:
        if publish and ep.state["status"] == "built" and not ep.step_done("publish"):
            return ep  # built earlier without publishing: only the publish step is left
        if ep.state["status"] == "published":
            hint = "it is already published and cannot be rebuilt"
        elif ep.published_somewhere():
            hint = "it is partly published; run `publish` to finish it (it cannot be rebuilt)"
        else:
            hint = ("run `publish` to publish it once a target is enabled, "
                    "or use --redo STEP to build it again")
        raise AlreadyBuilt(f"the episode of {day} is already built; {hint}")
    return ep


def _run_step(cfg, ep: Episode, project_dir: Path, name: str) -> None:
    """Run one step and record it; a failure is stored and raised as a StepError.

    A failed publish step leaves the status alone: the episode is built and may be published later."""
    log.info("%s started", name)
    try:
        import_module(f"{__package__}.steps.{name}").run(cfg, ep, project_dir)
    except Exception as err:
        reason = _redact(str(err) if isinstance(err, StepError) else f"{type(err).__name__}: {err}")
        if name == "publish":
            ep.set_publish_error(reason)
        else:
            ep.mark_failed(name, reason)
        log.error("%s failed: %s", name, reason)
        if not isinstance(err, StepError):
            log.error(_redact("".join(traceback.format_exception(err))))
        raise StepError(f"{name} failed: {reason} (log: {ep.path('run.log')})") from None
    if name == "publish" and ep.state["failed_step"] == "publish":
        ep.set_publish_error(None)
    ep.mark_step_done(name)
    log.info("%s done", name)


@contextmanager
def _run_log(ep: Episode):
    """Copy the package's log records into run.log in the episode folder while the run lasts."""
    handler = logging.FileHandler(ep.path("run.log"), encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(mask_secrets)
    package = logging.getLogger(__package__)
    level = package.level
    package.addHandler(handler)
    package.setLevel(logging.INFO)
    try:
        yield
    finally:
        package.removeHandler(handler)
        package.setLevel(level)
        handler.close()


def run_episode(cfg, project_dir: Path, *, today: date, planned_for: datetime | None = None,
                redo: str | None = None, resume_day: date | None = None, publish: bool = True) -> Episode:
    """Build the episode step by step; StepError when the check or a step fails."""
    project_dir = Path(project_dir)
    with run_lock(project_dir, cfg.podcast.id):
        _check(cfg, project_dir, publish=publish)
        root = project_dir / "episodes"
        latest = None if resume_day else latest_episode(root, cfg.podcast.id)
        ep = pick_episode(root, cfg.podcast.id, today=today, planned_for=planned_for, redo=redo,
                          resume_day=resume_day, publish=publish)
        with _run_log(ep):
            earlier = latest.state if latest and latest.dir.name < today.isoformat() else {}
            if earlier.get("status") in ("building", "failed"):
                log.warning("the episode of %s is unfinished and was left as it is; to continue it, run: "
                            "python -m podcast_autopilot run --resume %s", latest.dir.name, latest.dir.name)
            elif earlier.get("status") == "built" and earlier.get("failed_step") == "publish":
                log.warning("the episode of %s is built, but publishing it failed; to publish it, run: "
                            "python -m podcast_autopilot publish --day %s", latest.dir.name, latest.dir.name)
            if redo:
                ep.invalidate_from(redo)
            elif ep.state["status"] != "built":  # a built episode waiting for publish stays built
                ep.mark_building()
            for name in ORDER:
                if ep.step_done(name) or (name == "publish" and not publish):
                    continue
                _run_step(cfg, ep, project_dir, name)
    return ep


def publish_episode(cfg, project_dir: Path, *, day: date | None = None) -> Episode:
    """Publish an already built episode (that day's, or the latest) without building anything."""
    project_dir = Path(project_dir)
    root = project_dir / "episodes"
    with run_lock(project_dir, cfg.podcast.id):
        ep = find_episode(root, cfg.podcast.id, day) if day else latest_episode(root, cfg.podcast.id)
        if ep is None:
            raise StepError(f"there is no episode of {day} to publish" if day else "there is no episode to publish")
        if ep.state["status"] not in ("built", "published"):
            raise StepError(f"the episode of {ep.dir.name} is {ep.state['status']}, not built; "
                            f"finish it with: python -m podcast_autopilot run --resume {ep.dir.name}")
        _check(cfg, project_dir, publish=True)
        with _run_log(ep):
            _run_step(cfg, ep, project_dir, "publish")  # safe to repeat: published.json says what is done
    return ep


def _newest_item(cfg) -> dict:
    """The newest story of the first configured source within period_days, as stored in items.json."""
    fetch, source = ((sources.fetch_rss, cfg.sources.rss[0]) if cfg.sources.rss
                     else (sources.fetch_telegram, cfg.sources.telegram[0]))
    since = datetime.now(timezone.utc) - timedelta(days=cfg.sources.period_days)
    try:
        items = fetch(source, since)
    except (NetError, ValueError, ParseError) as err:  # ValueError covers defusedxml refusals
        raise StepError(f"cannot read {source}: {err}") from None
    if not items:
        raise StepError(f"no news from {source} in the last {cfg.sources.period_days} days")
    item = max(items, key=lambda i: i.published)
    return {**vars(item), "published": item.published.isoformat()}


def run_sample(cfg, project_dir: Path) -> Path:
    """Write and voice one news story and the outro into episodes/<id>/sample/sample.mp3.

    Two speech requests on purpose: the owner listens whether the voices stay the same between them."""
    project_dir = Path(project_dir)
    with run_lock(project_dir, cfg.podcast.id):
        _check(cfg, project_dir, publish=False)
        folder = project_dir / "episodes" / cfg.podcast.id / "sample"
        try:
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True)
        except OSError as err:  # e.g. a player still holds the old sample open
            raise StepError(f"cannot empty {folder}: {err}") from None
        item = _newest_item(cfg)
        budget = prompts.words_budget(cfg)
        user = prompts.news_prompt({**item, "text": item["text"][:script.MAX_NEWS_CHARS]}, None)
        news = {"kind": "news", "turns": script.generate_segment(cfg, "news", user, budget_words=budget["news"])}
        user = prompts.wrap_prompt("outro", [item], [news])
        outro = {"kind": "outro",
                 "turns": script.generate_segment(cfg, "outro", user, budget_words=budget["outro"])}
        Episode(folder).write_json("script.json", {"segments": [news, outro]})  # the episode folder's atomic write
        parts = [voice.voice_segment(cfg, seg["turns"], folder / f"{i:02d}_{seg['kind']}")
                 for i, seg in enumerate((news, outro))]
        out, tmp = folder / "sample.mp3", folder / ".sample.tmp.mp3"
        try:
            audio.concat(parts, tmp)
            os.replace(tmp, out)
        except audio.FfmpegError as err:
            raise StepError(f"joining the sample failed: {err}") from None
        finally:
            tmp.unlink(missing_ok=True)
    return out
