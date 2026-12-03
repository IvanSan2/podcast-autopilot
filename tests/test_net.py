import pytest
import requests

from podcast_autopilot import net


def test_retries_then_succeeds(fake_http):
    fake_http.add("GET", "example.com", status=503)
    fake_http.add("GET", "example.com", status=429)
    fake_http.add("GET", "example.com", status=200, content=b"ok")
    resp = net.request("GET", "https://example.com/x")
    assert resp.status_code == 200
    assert fake_http.sleeps == [2, 4]
    assert len(fake_http.calls) == 3


def test_gives_up_after_three(fake_http):
    for _ in range(3):
        fake_http.add("GET", "example.com", exc=requests.ConnectionError("boom"))
    with pytest.raises(net.NetError):
        net.request("GET", "https://example.com/x")
    assert len(fake_http.calls) == 3


def test_4xx_returned_not_retried(fake_http):
    fake_http.add("POST", "example.com", status=400)
    assert net.request("POST", "https://example.com/x").status_code == 400
    assert len(fake_http.calls) == 1


def test_error_hides_url_path(fake_http):
    for _ in range(3):
        fake_http.add("POST", "telegram", exc=requests.ConnectionError("https://api.telegram.org/botSECRET/sendAudio"))
    with pytest.raises(net.NetError) as err:
        net.request("POST", "https://api.telegram.org/botSECRET/sendAudio")
    assert "SECRET" not in str(err.value)
    assert "api.telegram.org" in str(err.value)


def test_default_user_agent(fake_http):
    fake_http.add("GET", "example.com")
    net.request("GET", "https://example.com/")
    assert fake_http.calls[0]["headers"]["User-Agent"] == "podcast-autopilot"
