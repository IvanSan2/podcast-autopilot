"""OpenRouter client: schema-constrained chat, speech, and the list of voices."""
import json

from . import net
from .config import ConfigError, require_env

BASE = "https://openrouter.ai/api/v1"
# (connect, read) seconds: a long segment's speech takes over a minute, and a timeout repeats a paid request
GENERATION_TIMEOUT = (10, 600)
_voices_cache: dict[str, list[str]] = {}


class OpenRouterError(Exception):
    """An OpenRouter call failed. The text names the model and never contains the key."""


class BadAnswer(OpenRouterError):
    """The model answered, but with nothing usable: no content, or content that is not JSON. Worth another try."""


def _call(method: str, path: str, model: str, **kwargs):
    try:
        key = require_env("OPENROUTER_API_KEY")
    except ConfigError as err:
        raise OpenRouterError(str(err)) from None
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        resp = net.request(method, BASE + path, headers=headers, **kwargs)
    except net.NetError as err:
        raise OpenRouterError(f"{model}: {str(err).replace(key, '***')}") from None
    if not resp.ok:
        text = resp.text.replace(key, "***")[:500]  # in this order: a cut could leave part of the key
        raise OpenRouterError(f"{model}: HTTP {resp.status_code}: {text}")
    return resp


def chat_json(model: str, system: str, user: str, schema: dict, *, schema_name: str = "result",
              max_tokens: int = 8000) -> dict:
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens,
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": schema_name, "strict": True, "schema": schema}},
        "provider": {"require_parameters": True},
    }
    resp = _call("POST", "/chat/completions", model, json=body, timeout=GENERATION_TIMEOUT)
    try:
        content = resp.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise BadAnswer(f"{model}: unexpected response shape") from None
    if not isinstance(content, str) or not content.strip():
        raise BadAnswer(f"{model}: empty answer")
    try:
        return json.loads(content)
    except ValueError:
        raise BadAnswer(f"{model}: answer is not valid JSON") from None


def speech(model: str, input: str | list[dict], *, voice: str | None = None, response_format: str) -> bytes:
    body = {"model": model, "input": input, "response_format": response_format}
    if voice is not None:
        body["voice"] = voice
    data = _call("POST", "/audio/speech", model, json=body, timeout=GENERATION_TIMEOUT).content
    if not data:
        raise OpenRouterError(f"{model}: the answer has no audio")
    return data


def list_voices(model: str) -> list[str]:
    if not _voices_cache:
        resp = _call("GET", "/models", model, params={"output_modalities": "speech"})
        try:
            _voices_cache.update({m["id"]: list(m.get("supported_voices") or []) for m in resp.json()["data"]})
        except (ValueError, KeyError, TypeError):
            raise OpenRouterError(f"{model}: unexpected models list") from None
    if model not in _voices_cache:
        raise OpenRouterError(f"{model}: not in the list of speech models")
    return _voices_cache[model]


def list_prices() -> dict[str, dict]:
    """Each model's pricing entry from OpenRouter's catalogue, text models and speech models alike.

    Read afresh on every call, in one short attempt per list: the prices only decorate the settings page, so a
    slow catalogue must not hold the page up."""
    prices = {}
    for params in (None, {"output_modalities": "speech"}):
        resp = _call("GET", "/models", "the model catalogue", params=params, timeout=(3, 5), attempts=1)
        try:
            prices.update({m["id"]: m["pricing"] for m in resp.json()["data"] if isinstance(m.get("pricing"), dict)})
        except (ValueError, KeyError, TypeError, AttributeError):
            raise OpenRouterError("the model catalogue: unexpected models list") from None
    return prices
