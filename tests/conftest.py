import json as _json
import shutil
import subprocess
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from podcast_autopilot import net as net_module, openrouter as openrouter_module, schedule as schedule_module
from podcast_autopilot.config import Config, parse_config
from podcast_autopilot.episode import Episode

_DESKTOP = {name: getattr(schedule_module, name) for name in ("_powershell", "_message_box")}


def make_config(**overrides) -> Config:
    """A valid config; each keyword replaces keys of one top-level section."""
    data = {
        "podcast": {"id": "demo", "title": "Demo Podcast", "language": "en"},
        "hosts": [
            {"name": "Ann", "voices": {"dialogue": "Kore", "per_line": "jessica"}},
            {"name": "Bob", "voices": {"dialogue": "Puck", "per_line": "liam"}},
        ],
        "sources": {"rss": ["https://example.com/feed"]},
    }
    for section, value in overrides.items():
        if isinstance(value, dict) and isinstance(data.get(section), dict):
            data[section] = {**data[section], **value}
        else:
            data[section] = value
    return parse_config(data)


@pytest.fixture(autouse=True)
def no_secrets_in_environment(monkeypatch):
    """A test that needs a key sets it itself; the owner's real keys never reach a test."""
    for name in ("OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Any real HTTP request fails the test; fake_http replaces requests.request on top of this."""
    def blocked(*args, **kwargs):
        raise AssertionError("a test tried a real network request; use fake_http")

    monkeypatch.setattr(requests, "request", blocked)
    monkeypatch.setattr(requests.sessions.Session, "request", blocked)


@pytest.fixture(autouse=True)
def no_real_desktop(monkeypatch):
    """No test opens a message box or runs PowerShell, which registers and removes scheduled tasks.

    A test of those two functions asks for real_desktop and replaces what lies beneath them itself."""
    def blocked(*args, **kwargs):
        raise AssertionError("a test tried to open a message box or run PowerShell; replace it")

    for name in _DESKTOP:
        monkeypatch.setattr(schedule_module, name, blocked)


@pytest.fixture
def real_desktop(no_real_desktop, monkeypatch):
    """The real schedule._powershell and schedule._message_box, for a test that fakes subprocess.run or ctypes."""
    for name, function in _DESKTOP.items():
        monkeypatch.setattr(schedule_module, name, function)


@pytest.fixture
def cfg() -> Config:
    return make_config()


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def showcase(tmp_path):
    """A bare repository as the remote and tmp_path/showcase as its clone, set up as the README says: a local
    identity of its own and a first commit pushed with an upstream branch. Returns (clone, remote)."""
    remote = tmp_path / "remote.git"
    clone = tmp_path / "showcase"
    git("init", "--bare", str(remote), cwd=tmp_path)
    git("clone", str(remote), str(clone), cwd=tmp_path)
    git("config", "user.name", "Test", cwd=clone)
    git("config", "user.email", "test@example.invalid", cwd=clone)
    (clone / "README").write_text("x")
    git("add", "-A", cwd=clone)
    git("commit", "-m", "first", cwd=clone)
    git("push", "-u", "origin", "HEAD", cwd=clone)
    return clone, remote


class FakeHttp:
    """Queue of canned responses standing in for requests.request; no real network, no real sleeping."""

    def __init__(self):
        self.calls: list[dict] = []
        self.sleeps: list[float] = []
        self._queue: list[dict] = []

    def add(self, method, url_part, *, status=200, json=None, content=b"", headers=None, exc=None):
        self._queue.append(dict(method=method.upper(), part=url_part, status=status, json=json,
                                content=content, headers=headers or {}, exc=exc))

    def __call__(self, method, url, **kwargs):
        self.calls.append({"method": method.upper(), "url": url, **kwargs})
        for i, item in enumerate(self._queue):
            if item["method"] == method.upper() and item["part"] in url:
                del self._queue[i]
                if item["exc"]:
                    raise item["exc"]
                resp = requests.Response()
                resp.status_code = item["status"]
                resp.headers.update(item["headers"])
                resp._content = (_json.dumps(item["json"]).encode() if item["json"] is not None
                                 else item["content"])
                return resp
        raise AssertionError(f"unexpected HTTP request: {method} {url}")


@pytest.fixture
def fake_http(monkeypatch):
    fake = FakeHttp()
    monkeypatch.setattr(requests, "request", fake)
    monkeypatch.setattr(net_module.time, "sleep", fake.sleeps.append)
    openrouter_module._voices_cache.clear()
    return fake


@pytest.fixture
def ep(tmp_path, cfg):
    return Episode.create(tmp_path / "episodes", cfg.podcast.id, date(2026, 12, 6))


@pytest.fixture
def fake_llm(monkeypatch):
    """Replaces openrouter.chat_json: answers is a queue of dicts (returned) or exceptions (raised)."""
    fake = SimpleNamespace(answers=[], calls=[])

    def chat_json(model, system, user, schema, **kwargs):
        fake.calls.append({"model": model, "system": system, "user": user, "schema": schema})
        if not fake.answers:
            raise AssertionError("unexpected LLM call: no answer queued")
        answer = fake.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(openrouter_module, "chat_json", chat_json)
    return fake


@pytest.fixture
def make_tone():
    """make_tone(path, seconds) -> Path: a sine tone in the format of the path's extension."""
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg is not installed")

    def make(path, seconds):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={seconds}", str(path)], check=True)
        return path

    return make


@pytest.fixture
def preflight_ok(monkeypatch):
    """The pre-flight check passes: a key, ffmpeg and ffprobe, and every host voice offered by every model.

    calls records the models whose voices were listed."""
    fake = SimpleNamespace(voices=["Kore", "Puck", "jessica", "liam"], calls=[])

    def list_voices(model):
        fake.calls.append(model)
        return fake.voices

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-key")
    monkeypatch.setattr(shutil, "which", lambda name: f"C:/tools/{name}.exe")
    monkeypatch.setattr(openrouter_module, "list_voices", list_voices)
    return fake


STEP_FILES = {"collect": "items.json", "select": "selected.json", "script": "script.json",
              "voice": "audio/00_news.wav", "mix": "episode.mp3"}


@pytest.fixture
def stub_steps(monkeypatch):
    """Replaces every step's run with a stub that records its name and writes the step's file.

    fail maps a step name to an exception that the step raises once."""
    fake = SimpleNamespace(calls=[], fail={})
    for name, output in {**STEP_FILES, "publish": None}.items():  # publish leaves no file of its own
        def run(cfg, ep, project_dir, name=name, output=output):
            fake.calls.append(name)
            if name in fake.fail:
                raise fake.fail.pop(name)
            if output:
                ep.write_bytes(output, name.encode())
            if name == "mix":
                ep.mark_built()  # as the real mix step does
        monkeypatch.setattr(f"podcast_autopilot.steps.{name}.run", run)
    return fake


@pytest.fixture
def fake_speech(monkeypatch, make_tone, tmp_path_factory):
    """Replaces openrouter.speech: returns a tone of `seconds` in the requested format and records the calls."""
    fake = SimpleNamespace(seconds=20.0, calls=[], fail_on=set())
    work = tmp_path_factory.mktemp("speech")

    def speech(model, input, *, voice=None, response_format):
        n = len(fake.calls)
        fake.calls.append({"model": model, "input": input, "voice": voice, "response_format": response_format})
        if n in fake.fail_on:
            raise openrouter_module.OpenRouterError(f"fake speech failure on call {n}")
        return make_tone(work / f"tone.{response_format}", fake.seconds).read_bytes()

    monkeypatch.setattr(openrouter_module, "speech", speech)
    return fake
