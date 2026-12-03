"""Posting an episode to a Telegram channel with the Bot API method sendAudio.

Checked against https://core.telegram.org/bots/api#sendaudio: POST https://api.telegram.org/bot<token>/sendAudio;
fields chat_id (@channel name), audio (the file, multipart/form-data), caption (0-1024 characters), performer,
title; the audio must be MP3 or M4A; bots may send files up to 50 MB; the answer is {"ok": true, "result": a
Message with message_id}, or {"ok": false, "description": ...}.
"""
from pathlib import Path

from . import net

MAX_BYTES = 50 * 1024 * 1024
CAPTION_LIMIT = 1024


class TelegramError(Exception):
    """Telegram refused the post or could not be reached. The text never contains the token."""


def send_audio(token: str, channel: str, mp3: Path, *, title: str, performer: str, caption: str) -> int:
    """Post the MP3 as a music-player message; returns the message id."""
    def clean(text: str) -> str:
        return text.replace(token, "***")

    mp3 = Path(mp3)
    if mp3.stat().st_size > MAX_BYTES:
        raise TelegramError(f"{mp3.name} is larger than the 50 MB that Telegram accepts from bots")
    try:
        resp = net.request(
            "POST", f"https://api.telegram.org/bot{token}/sendAudio", timeout=600,
            attempts=1,  # a retry after a lost answer could post the episode twice; publish is safe to run again
            data={"chat_id": channel, "title": title, "performer": performer, "caption": caption[:CAPTION_LIMIT]},
            files={"audio": (mp3.name, mp3.read_bytes(), "audio/mpeg")})  # bytes: a retry must resend the whole file
    except net.NetError as err:
        raise TelegramError(clean(str(err))) from None
    try:
        body = resp.json()
        body = body if isinstance(body, dict) else {}
    except ValueError:
        body = {}
    if resp.ok and body.get("ok") is True:
        try:
            return int(body["result"]["message_id"])
        except (KeyError, TypeError, ValueError):
            raise TelegramError("Telegram's answer has no message id") from None
    reason = clean(str(body.get("description") or "no description"))
    raise TelegramError(f"Telegram refused the post (HTTP {resp.status_code}): {reason}")
