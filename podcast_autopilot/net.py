"""One HTTP call with retries; every module that talks to the network goes through here."""
import time
from urllib.parse import urlsplit

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}


class NetError(Exception):
    """The request failed after all attempts. The text never includes the URL path or query."""


def request(method: str, url: str, *, attempts: int = 3, timeout: float = 60, sleep=None, **kwargs) -> requests.Response:
    """Retry on network errors, 429 and 5xx (pauses 2 s, 4 s, ...). Other statuses are returned as they are."""
    headers = {"User-Agent": "podcast-autopilot", **(kwargs.pop("headers", None) or {})}
    host = urlsplit(url).netloc
    for attempt in range(1, attempts + 1):
        last = attempt == attempts
        try:
            resp = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
        except requests.RequestException as err:
            if last:
                # only the exception class: its message may carry the URL
                raise NetError(f"{method} {host} failed after {attempts} attempts: {type(err).__name__}") from None
        else:
            if resp.status_code not in RETRY_STATUSES or last:
                return resp
        (sleep or time.sleep)(2 * attempt)
