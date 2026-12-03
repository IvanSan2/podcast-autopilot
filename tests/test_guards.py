import os
from pathlib import Path

import pytest
import requests

from podcast_autopilot import schedule
from conftest import make_config


def test_secrets_are_not_in_the_environment():
    assert "OPENROUTER_API_KEY" not in os.environ and "TELEGRAM_BOT_TOKEN" not in os.environ


def test_real_requests_are_blocked():
    with pytest.raises(AssertionError, match="network"):
        requests.request("GET", "https://example.com")
    with pytest.raises(AssertionError, match="network"):
        requests.Session().request("GET", "https://example.com")


def test_message_boxes_and_powershell_are_blocked():
    with pytest.raises(AssertionError, match="message box or run PowerShell"):
        schedule.ask_yes_no("t", "x")
    with pytest.raises(AssertionError, match="message box or run PowerShell"):
        schedule.register(make_config(schedule={"enabled": True}), Path("config.yaml"))
    with pytest.raises(AssertionError, match="message box or run PowerShell"):
        schedule.unregister(make_config())


def test_fake_http_still_works(fake_http):
    fake_http.add("GET", "example.com", json={"ok": True})
    assert requests.request("GET", "https://example.com").json() == {"ok": True}
