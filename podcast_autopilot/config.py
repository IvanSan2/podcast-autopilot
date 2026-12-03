"""Podcast settings: one YAML file per podcast, validated on load."""
import os
import re
import tempfile
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .languages import LANGUAGES


class ConfigError(Exception):
    """The settings file or a settings value is not usable."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Podcast(_Section):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    title: str
    language: str
    about: str = ""  # an instruction to the script model, never published
    description: str = ""  # public text for the feed and the page; falls back to about
    target_minutes: int = Field(default=10, ge=1, le=60)
    news_count: int = Field(default=5, ge=1, le=12)
    cover: str | None = None  # paths are kept as written; a later step resolves them
    music: str | None = None
    preview_text: str | None = None

    @field_validator("language")
    @classmethod
    def _known_language(cls, v: str) -> str:
        if v not in LANGUAGES:
            raise ValueError(f"unknown language {v!r}; supported: {', '.join(LANGUAGES)}")
        return v

    @property
    def preview_phrase(self) -> str:
        return self.preview_text or LANGUAGES[self.language].sample


class Voices(_Section):
    dialogue: str
    per_line: str


class Host(_Section):
    name: str
    backstory: str = ""
    voices: Voices


class Tone(_Section):
    preset: Literal["calm", "ironic", "edgy", "serious"] = "ironic"
    profanity: Literal["none", "mild", "allowed"] = "none"
    notes: str = ""


class Sources(_Section):
    period_days: int = Field(default=7, ge=1, le=31)
    rss: list[str] = []
    telegram: list[str] = []
    selection_notes: str = ""

    @model_validator(mode="after")
    def _needs_a_source(self):
        if not self.rss and not self.telegram:
            raise ValueError("add at least one rss or telegram source")
        return self


class Models(_Section):
    text: str = "anthropic/claude-opus-5.5"
    voice_mode: Literal["dialogue", "per_line"] = "dialogue"
    voice_dialogue: str = "google/gemini-3.8-flash-tts"
    voice_per_line: str = "elevenlabs/eleven-v4"

    @field_validator("text", "voice_dialogue", "voice_per_line")
    @classmethod
    def _model_id(cls, v: str) -> str:
        if not re.fullmatch(r"[^\s/]+/\S+", v.strip()):  # every OpenRouter id; a list label of the page is not one
            raise ValueError("a model id looks like vendor/model, without spaces")
        return v.strip()


class Site(_Section):
    enabled: bool = False
    repo_path: str | None = None
    base_url: str | None = None
    owner_email: str = ""
    category: str = "News"

    @model_validator(mode="after")
    def _needs_repo_and_url(self):
        if self.enabled and not (self.repo_path and self.base_url):
            raise ValueError("an enabled site needs repo_path and base_url")
        return self


class Telegram(_Section):
    enabled: bool = False
    channel: str | None = None

    @model_validator(mode="after")
    def _needs_channel(self):
        if self.enabled and not self.channel:
            raise ValueError("an enabled telegram publisher needs a channel")
        return self


class Publish(_Section):
    site: Site = Site()
    telegram: Telegram = Telegram()


class Schedule(_Section):
    enabled: bool = False
    weekdays: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = ["sun"]
    time: str = "08:00"
    every_weeks: int = Field(default=1, ge=1)

    @field_validator("time")
    @classmethod
    def _hh_mm(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("time must be HH:MM")
        return v

    @model_validator(mode="after")
    def _needs_a_weekday(self):
        if self.enabled and not self.weekdays:
            raise ValueError("an enabled schedule needs at least one weekday")
        return self


class Config(_Section):
    podcast: Podcast
    hosts: list[Host] = Field(min_length=2, max_length=2)
    tone: Tone = Tone()
    sources: Sources
    models: Models = Models()
    publish: Publish = Publish()
    schedule: Schedule = Schedule()


def _explain(err: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '(file)'}: {e['msg']}" for e in err.errors()
    )


def parse_config(data) -> Config:
    """Validate a settings dict, turning pydantic errors into ConfigError."""
    try:
        return Config.model_validate(data)
    except ValidationError as err:
        raise ConfigError(_explain(err)) from err


def load_config(path: Path) -> Config:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        raise ConfigError(f"cannot read {path}: {err}") from err
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping of settings sections")
    try:
        return parse_config(data)
    except ConfigError as err:
        raise ConfigError(f"{path}: {err}") from err


def save_config(cfg: Config, path: Path) -> None:
    path = Path(path)
    text = yaml.safe_dump(cfg.model_dump(mode="json"), allow_unicode=True, sort_keys=False)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"{name} is not set")
    return value
