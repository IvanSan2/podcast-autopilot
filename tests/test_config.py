from pathlib import Path

import pytest

from podcast_autopilot.config import ConfigError, load_config, require_env, save_config
from podcast_autopilot.languages import LANGUAGES

from conftest import make_config

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["config.example.yaml", "examples/space-weekly.yaml"])
def test_example_configs_load(name):
    assert load_config(ROOT / name).models.voice_mode == "dialogue"


def test_defaults(cfg):
    assert cfg.models.text == "anthropic/claude-opus-5.5"
    assert cfg.models.voice_dialogue == "google/gemini-3.8-flash-tts"
    assert cfg.models.voice_per_line == "elevenlabs/eleven-v4"
    assert cfg.sources.period_days == 7 and cfg.schedule.enabled is False
    assert cfg.publish.site.enabled is False and cfg.publish.telegram.enabled is False
    assert cfg.tone.preset == "ironic" and cfg.tone.profanity == "none"
    assert cfg.schedule.weekdays == ["sun"] and cfg.schedule.time == "08:00"


@pytest.mark.parametrize("count", [1, 3])
def test_exactly_two_hosts(cfg, count):
    host = cfg.model_dump()["hosts"][0]
    with pytest.raises(ConfigError, match="hosts"):
        make_config(hosts=[host] * count)


def test_needs_a_source():
    with pytest.raises(ConfigError, match="sources"):
        make_config(sources={"rss": [], "telegram": []})


@pytest.mark.parametrize("site", [{"enabled": True, "base_url": "https://x.org"}, {"enabled": True, "repo_path": "site"}])
def test_enabled_site_needs_repo_and_url(site):
    with pytest.raises(ConfigError, match="repo_path and base_url"):
        make_config(publish={"site": site})


def test_enabled_telegram_needs_channel():
    with pytest.raises(ConfigError, match="channel"):
        make_config(publish={"telegram": {"enabled": True}})


def test_unknown_field_rejected():
    with pytest.raises(ConfigError, match="podcst"):
        make_config(podcst={"id": "x"})


@pytest.mark.parametrize("text", ["", "[]", "a: [unclosed"])
def test_bad_files_give_config_error(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_missing_file_gives_config_error(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.yaml")


def test_save_roundtrip(tmp_path):
    cfg = make_config(podcast={"title": "Хайфовый подкаст", "language": "ru"})
    path = tmp_path / "config.yaml"
    save_config(cfg, path)
    assert "Хайфовый подкаст" in path.read_text(encoding="utf-8")
    assert load_config(path) == cfg
    save_config(cfg, path)  # overwriting works too
    assert [p.name for p in tmp_path.iterdir()] == ["config.yaml"]  # no temp files left


def test_failed_save_keeps_old_file(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    save_config(make_config(), path)
    before = path.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("podcast_autopilot.config.os.replace", boom)
    with pytest.raises(OSError):
        save_config(make_config(podcast={"title": "Other"}), path)
    assert path.read_text(encoding="utf-8") == before
    assert [p.name for p in tmp_path.iterdir()] == ["config.yaml"]


def test_unknown_language_rejected():
    with pytest.raises(ConfigError) as err:
        make_config(podcast={"language": "xx"})
    assert all(code in str(err.value) for code in LANGUAGES)


def test_preview_phrase_defaults_to_language_sample(tmp_path):
    cfg = make_config(podcast={"language": "he"})
    assert cfg.podcast.preview_phrase == LANGUAGES["he"].sample
    assert cfg.podcast.preview_text is None
    path = tmp_path / "config.yaml"
    save_config(cfg, path)
    assert load_config(path).podcast.preview_text is None


def test_explicit_preview_text_wins():
    assert make_config(podcast={"preview_text": "Hi"}).podcast.preview_phrase == "Hi"


@pytest.mark.parametrize("bad", [{"id": "Bad Id"}, {"id": "-x"}, {"target_minutes": 61}])
def test_bad_podcast_values_rejected(bad):
    with pytest.raises(ConfigError, match="podcast"):
        make_config(podcast=bad)


@pytest.mark.parametrize("bad", [{"time": "8:00"}, {"time": "24:00"}, {"weekdays": ["funday"]}])
def test_bad_schedule_rejected(bad):
    with pytest.raises(ConfigError, match="schedule"):
        make_config(schedule=bad)


def test_enabled_schedule_needs_a_weekday():
    with pytest.raises(ConfigError, match="schedule.*weekday"):
        make_config(schedule={"enabled": True, "weekdays": []})
    assert make_config(schedule={"enabled": False, "weekdays": []}).schedule.weekdays == []


def test_paths_are_kept_as_given():
    assert make_config(podcast={"cover": "art/cover.jpg"}).podcast.cover == "art/cover.jpg"


def test_require_env(monkeypatch):
    monkeypatch.setenv("SOME_KEY", "v")
    assert require_env("SOME_KEY") == "v"
    monkeypatch.delenv("SOME_KEY")
    with pytest.raises(ConfigError, match="SOME_KEY is not set"):
        require_env("SOME_KEY")


def test_public_description_is_optional(cfg):
    assert cfg.podcast.description == ""
    assert make_config(podcast={"id": "demo", "title": "T", "language": "en",
                                "description": "Public"}).podcast.description == "Public"


def test_model_ids_are_trimmed_and_cannot_be_empty():
    assert make_config(models={"text": " openai/gpt-6-luna "}).models.text == "openai/gpt-6-luna"
    with pytest.raises(ConfigError, match="model id"):
        make_config(models={"voice_per_line": "  "})


@pytest.mark.parametrize("not_an_id", ["Mid · Grok 4.7 · $2 / $6 per 1M tokens",  # what a page once saved
                                       "Mid", "Custom", "x-ai/grok 4.7", "/grok", "x-ai/"])
def test_a_model_id_has_the_vendor_and_model_shape(not_an_id):
    with pytest.raises(ConfigError, match="model id"):
        make_config(models={"text": not_an_id})
