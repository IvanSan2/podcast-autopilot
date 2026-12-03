"""The models the settings page offers. Any other OpenRouter model can still be written into the settings file.

Every model here passed one short run through this program on 2026-12-03: a script segment for a text model, a
two-line dialogue for a speech model. Add a model the same way: run it once, then add its line. A text model must
support structured outputs. A speech model must list its voices and, line by line, return MP3; that is why HeyGen
(PCM only) and Fish Audio (no voice list) are not here.
"""
import math
from dataclasses import dataclass

from .steps.voice import CHARS_PER_SECOND

AUDIO_TOKENS_PER_SECOND = 25  # measured on Gemini TTS: 49 seconds of audio were 1,233 tokens
TIERS = {"top": "Top", "mid": "Mid", "budget": "Budget"}
MODES = {"dialogue": "Both hosts in one request", "per_line": "Line by line"}


@dataclass(frozen=True)
class TextModel:
    id: str
    name: str
    tier: str  # a key of TIERS


@dataclass(frozen=True)
class VoiceModel:
    id: str
    name: str
    mode: str  # a key of MODES
    priced: str  # what OpenRouter charges for: "chars" of the text or "audio_tokens" of the result


TEXT = [
    TextModel("anthropic/claude-opus-5.5", "Claude Opus 5.5", "top"),
    TextModel("openai/gpt-6.2-astra", "GPT-6.2 Astra", "top"),
    TextModel("google/gemini-4-carbon", "Gemini 4 Carbon", "top"),
    TextModel("anthropic/claude-sonnet-5.5", "Claude Sonnet 5.5", "mid"),
    TextModel("openai/gpt-6.2-sol", "GPT-6.2 Sol", "mid"),
    TextModel("google/gemini-4-hydrogen", "Gemini 4 Hydrogen", "mid"),
    TextModel("x-ai/grok-4.7", "Grok 4.7", "mid"),
    TextModel("mistralai/mistral-large-4-0", "Mistral Large 4", "mid"),
    TextModel("anthropic/claude-haiku-5.5", "Claude Haiku 5.5", "budget"),
    TextModel("openai/gpt-6-luna", "GPT-6 Luna", "budget"),
    TextModel("google/gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite", "budget"),
    TextModel("deepseek/deepseek-v4.1-flash", "DeepSeek V4.1 Flash", "budget"),
    TextModel("mistralai/mistral-small-2603", "Mistral Small 4", "budget"),
]

VOICE = [
    VoiceModel("google/gemini-3.8-flash-tts", "Gemini 3.8 Flash TTS", "dialogue", "audio_tokens"),
    VoiceModel("google/gemini-3.8-flash-lite-tts", "Gemini 3.8 Flash Lite TTS", "dialogue", "audio_tokens"),
    VoiceModel("elevenlabs/eleven-v4", "ElevenLabs v4", "per_line", "chars"),
    VoiceModel("elevenlabs/eleven-v4-turbo", "ElevenLabs v4 Turbo", "per_line", "chars"),
    VoiceModel("elevenlabs/eleven-flash-v2.5", "ElevenLabs Flash v2.5", "per_line", "chars"),
    VoiceModel("microsoft/mai-voice-2.1", "Microsoft MAI-Voice-2.1", "per_line", "chars"),
    VoiceModel("microsoft/mai-voice-2.1-flash", "Microsoft MAI-Voice-2.1 Flash", "per_line", "chars"),
    VoiceModel("x-ai/grok-voice-tts-1.0", "Grok Voice TTS 1.0", "per_line", "chars"),
    VoiceModel("mistralai/voxtral-mini-tts-3-0", "Mistral Voxtral TTS 3", "per_line", "chars"),
]


_SEPARATOR = " · "


def label(*parts: str | None) -> str:
    """One line of a list on the page: the model's name first, then whatever else is known about it."""
    return _SEPARATOR.join(part for part in parts if part)


def text_model_id(handed_back: str) -> str:
    """The model id behind what the text model list handed back, which is an id or one of the list's own labels.

    The list takes typed ids, so Streamlit hands back as a "typed" value any text it cannot match to a current
    option. That includes a label from an earlier draw of the list, with other prices, none, or another order of
    its parts; saved as it is, it would become the model id. One part of a label is a listed model's name or, for
    a typed model, its id. Text with neither comes back unchanged, and the settings refuse it."""
    parts = [part.strip() for part in handed_back.split(_SEPARATOR)]
    names = {m.name: m.id for m in TEXT}
    for part in parts:
        if part in names:
            return names[part]
    typed = [part for part in parts if "/" in part and " " not in part]  # a price has a slash too, with spaces
    return typed[0] if typed else handed_back.strip()


def _dollars(pricing, key: str) -> float | None:
    """One price of OpenRouter's pricing entry as a positive, finite number, or None for anything else."""
    try:
        value = float(pricing[key])
    except (KeyError, TypeError, ValueError):
        return None
    return value if value > 0 and math.isfinite(value) else None


def text_price(pricing) -> str | None:
    """The price per million tokens the model reads (in) and writes (out), or None without a usable price."""
    prices = [_dollars(pricing, key) for key in ("prompt", "completion")]
    if None in prices:
        return None
    read, written = (f"${p * 1_000_000:.2f}".removesuffix(".00") for p in prices)
    return f"{read} in / {written} out per 1M tokens"


def voice_price(model: VoiceModel, pricing) -> str | None:
    """A rough price of one minute of speech at this program's speaking pace, or None without a usable price."""
    if model.priced == "audio_tokens":
        price, units = _dollars(pricing, "completion"), AUDIO_TOKENS_PER_SECOND
    else:
        price, units = _dollars(pricing, "prompt"), CHARS_PER_SECOND
    return None if price is None else f"about {price * units * 60 * 100:.1f}¢ per minute"
