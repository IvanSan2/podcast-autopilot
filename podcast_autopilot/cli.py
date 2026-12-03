"""Command line: python -m podcast_autopilot <command> [--config PATH]."""
import argparse
import importlib.util
import logging
import subprocess
import sys
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from . import pipeline, schedule, ui_actions
from .config import ConfigError, load_config
from .episode import STEPS, StepError


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default="config.yaml",
                        help="settings file (default: config.yaml); its folder holds .env and episodes/")
    parser = argparse.ArgumentParser(prog="python -m podcast_autopilot",
                                     description="Build a news podcast episode from your sources.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", parents=[common],
                              help="build today's episode, continuing it if an earlier run today failed")
    run.add_argument("--redo", choices=STEPS[:-1],
                     help="build again from this step; the results of later steps are removed")
    run.add_argument("--resume", type=date.fromisoformat, metavar="YYYY-MM-DD",
                     help="continue the unfinished episode of that day")
    run.add_argument("--no-publish", action="store_true", help="build the episode but do not publish it")
    run.add_argument("--scheduled", action="store_true",
                     help="started by the weekly task: build on time, ask before building a missed episode")
    publish = commands.add_parser("publish", parents=[common],
                                  help="publish the latest built episode (or --day's) to the enabled targets it "
                                       "has not reached yet; builds nothing")
    publish.add_argument("--day", type=date.fromisoformat, metavar="YYYY-MM-DD",
                         help="the episode of that day (default: the latest one)")
    commands.add_parser("sample", parents=[common],
                        help="write and voice one news story and the outro to hear the text and the voices")
    commands.add_parser("check", parents=[common], help="check the settings, the key, ffmpeg and the voices")
    commands.add_parser("ui", parents=[common], help="open the settings page in the browser on this computer")
    return parser


@contextmanager
def _warnings_on_screen():
    """Show the package's warnings on stderr while a command runs; run.log gets them separately."""
    if sys.stderr is None:  # pythonw has no console
        yield
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.WARNING)
    handler.addFilter(lambda record: record.levelno < logging.ERROR)  # a failure is printed once, by main
    handler.addFilter(pipeline.mask_secrets)
    handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    package = logging.getLogger(__package__)
    package.addHandler(handler)
    try:
        yield
    finally:
        package.removeHandler(handler)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a cp1252 console must not crash on a Russian title; None under pythonw
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    config = Path(args.config).absolute()
    project_dir = config.parent
    scheduled = getattr(args, "scheduled", False)
    try:
        load_dotenv(project_dir / ".env")
        with _warnings_on_screen():
            return _dispatch(args, config, project_dir)
    except (ConfigError, StepError) as err:
        if scheduled:  # the weekly task has no console: a message box is the only way to be heard
            return schedule.fail("The scheduled run could not start: " + str(err))
        print("error: " + " ".join(str(err).split()), file=sys.stderr)  # one line, no traceback
        return 1
    except Exception as err:
        if scheduled:
            return schedule.fail(f"The scheduled run crashed: {type(err).__name__}: {err}")
        raise


def _dispatch(args, config: Path, project_dir: Path) -> int:
    if getattr(args, "scheduled", False) and (args.redo or args.resume or args.no_publish):
        raise StepError("--scheduled cannot be combined with --redo, --resume or --no-publish")
    cfg = load_config(config)
    if args.command == "check":
        problems = pipeline.preflight(cfg, project_dir, publish=True)
        for problem in problems:
            print(problem)
        if not problems:
            print(f"{cfg.podcast.title}: everything is ready")
        return 1 if problems else 0
    if args.command == "ui":
        if importlib.util.find_spec("streamlit") is None:
            print('error: the settings page needs Streamlit; install it with: pip install -e ".[ui]"', file=sys.stderr)
            return 1
        try:
            return subprocess.call(ui_actions.ui_command(config))
        except KeyboardInterrupt:  # Ctrl+C is how the page is stopped
            return 0
    if args.command == "sample":
        print(f"sample ready: {pipeline.run_sample(cfg, project_dir)}")
        return 0
    if args.command == "publish":
        ep = pipeline.publish_episode(cfg, project_dir, day=args.day)
        print(f"episode {ep.dir} is {ep.state['status']}")
        return 0
    if args.scheduled:
        return schedule.run_scheduled(cfg, config)
    ep = pipeline.run_episode(cfg, project_dir, today=date.today(), redo=args.redo, resume_day=args.resume,
                              publish=not args.no_publish)
    print(f"episode {ep.dir} is {ep.state['status']}")
    return 0
