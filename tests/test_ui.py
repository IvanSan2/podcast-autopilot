import base64
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from podcast_autopilot import openrouter, pipeline, schedule, ui_actions  # noqa: E402
from podcast_autopilot.config import load_config, save_config  # noqa: E402
from podcast_autopilot.episode import Episode, StepError  # noqa: E402
from podcast_autopilot.languages import LANGUAGES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "podcast_autopilot" / "ui.py"
SECTIONS = ["Podcast", "Hosts", "Tone", "Sources", "Models", "Publishing", "Schedule", "Status"]
RUN_BUTTONS = ("Build episode now", "Publish last built episode")


class Process:
    """Stands in for a started process; set code to finish it."""

    def __init__(self, args, **kwargs):
        self.args, self.code = args, None

    def poll(self):
        return self.code


@pytest.fixture
def page(tmp_path, monkeypatch):
    """The page opened on a copy of config.example.yaml in a folder whose name has a space and Cyrillic.

    Nothing here can spend money, start a process, open a file window or touch the Task Scheduler: every such
    call is replaced.
    started holds the processes the real start_run created; the page-started runs and sample locks start empty."""
    folder = tmp_path / "мой podcast"
    folder.mkdir()
    path = folder / "config.yaml"
    shutil.copy(ROOT / "config.example.yaml", path)
    fake = SimpleNamespace(path=path, project=folder, listed=[], registered=[], unregistered=[], started=[],
                           samples=[], previews=[], sample_error=None, pick=None, asked=[], price_calls=0,
                           voices={"google/gemini-3.8-flash-tts": ["Kore", "Puck", "Zephyr"],
                                   "elevenlabs/eleven-v4": ["jessica", "liam", "rachel"]},
                           prices={"anthropic/claude-opus-5.5": {"prompt": "0.000004", "completion": "0.00002"},
                                   "google/gemini-3.8-flash-tts": {"prompt": "0.0000005", "completion": "0.00001"},
                                   "elevenlabs/eleven-v4": {"prompt": "0.0001"}})

    def list_prices():  # prices is the catalogue's answer, or the error of an unreachable catalogue
        fake.price_calls += 1
        if isinstance(fake.prices, Exception):
            raise fake.prices
        return fake.prices

    def list_voices(model):
        fake.listed.append(model)
        if model not in fake.voices:
            raise openrouter.OpenRouterError(f"{model}: not in the list of speech models")
        return fake.voices[model]

    def paid(*args, **kwargs):
        raise AssertionError("the page made a paid model call")

    def popen(args, **kwargs):
        fake.started.append(Process(args, **kwargs))
        return fake.started[-1]

    def run_sample(cfg, project_dir):
        fake.samples.append(cfg)
        if fake.sample_error:
            raise fake.sample_error
        folder = project_dir / "episodes" / cfg.podcast.id / "sample"
        folder.mkdir(parents=True)
        (folder / "script.json").write_text(json.dumps({"segments": [
            {"kind": "news", "turns": [{"speaker": "host1", "text": "Big news today.", "direction": "warm"},
                                       {"speaker": "host2", "text": "Tell me more.", "direction": "dry"}]}]}),
            encoding="utf-8")
        (folder / "sample.mp3").write_bytes(b"ID3")
        return folder / "sample.mp3"

    def preview_voice(cfg, project_dir, host_index):
        fake.previews.append((cfg, host_index))
        out = project_dir / "cache" / "voices" / "preview.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"RIFF")
        return out

    def pick_file(kind, project_dir):  # the file window: pick is the chosen path, None for Cancel, or an error
        fake.asked.append(kind)
        if isinstance(fake.pick, Exception):
            raise fake.pick
        return fake.pick

    monkeypatch.setattr(ui_actions, "pick_file", pick_file)
    monkeypatch.setattr(openrouter, "list_voices", list_voices)
    monkeypatch.setattr(openrouter, "list_prices", list_prices)
    monkeypatch.setattr(openrouter, "speech", paid)
    monkeypatch.setattr(openrouter, "chat_json", paid)
    monkeypatch.setattr(schedule, "register", lambda cfg, config_path: fake.registered.append((cfg, config_path)))
    monkeypatch.setattr(schedule, "unregister", lambda cfg: fake.unregistered.append(cfg))
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(ui_actions, "_runs", {})
    monkeypatch.setattr(ui_actions, "_sample_locks", {})
    monkeypatch.setattr(ui_actions, "preview_voice", preview_voice)
    monkeypatch.setattr(ui_actions, "WINDOWS", True)
    monkeypatch.setattr(pipeline, "run_sample", run_sample)
    monkeypatch.setattr(pipeline, "preflight", lambda cfg, project_dir, *, publish: [])
    monkeypatch.setattr(sys, "argv", ["ui.py", "--config", str(path)])
    fake.at = AppTest.from_file(PAGE, default_timeout=30).run()
    assert not fake.at.exception
    return fake


def click(at, label):
    [button] = [b for b in at.button if b.label == label]
    button.click().run()
    assert not at.exception


def page_text(at) -> str:
    return "\n".join(str(getattr(node, "proto", "")) for node in [*at.main, *at.sidebar])


def runs(page) -> list[tuple[str, Path]]:
    """(command, settings file) of every run the page started."""
    return [(p.args[3], Path(p.args[-1])) for p in page.started]


def run_buttons_disabled(at) -> list[bool]:
    return [b.disabled for b in at.button if b.label in RUN_BUTTONS]


def test_page_loads_with_example_config(page):
    at = page.at
    assert at.title[0].value == "My Podcast"
    assert [h.value for h in at.header] == SECTIONS
    labels = {b.label for b in at.button}
    assert {"Save", "Sample fragment", "Build episode now", "Publish last built episode"} <= labels
    assert "Refresh" not in labels  # the Status block follows a run by itself
    assert at.text_input(key="podcast.title").value == "My Podcast"


def test_save_writes_config(page):
    page.at.text_input(key="podcast.title").set_value("The City This Week")
    click(page.at, "Save")
    saved = load_config(page.path)
    assert saved.podcast.title == "The City This Week" and page.at.title[0].value == "The City This Week"
    assert [h.voices.per_line for h in saved.hosts] == ["jessica", "liam"]  # the other mode's voices are kept
    assert saved.podcast.id == "my-podcast" and saved.sources.rss == ["https://example.com/feed/"]
    assert page.at.success and not page.registered and not page.unregistered


def test_invalid_input_keeps_file(page):
    before = page.path.read_bytes()
    page.at.text_area(key="sources.rss").set_value("")
    page.at.text_area(key="sources.telegram").set_value("  \n")
    click(page.at, "Save")
    assert page.path.read_bytes() == before
    assert any("source" in e.value for e in page.at.error)


def test_voice_options_come_from_model(page):
    at = page.at
    assert at.selectbox(key="hosts.0.voices.dialogue").options == ["Kore", "Puck", "Zephyr"]
    assert at.selectbox(key="hosts.1.voices.dialogue").value == "Puck"
    choose_voice_model(at, "per_line", "elevenlabs/eleven-v4")
    assert at.selectbox(key="hosts.1.voices.per_line").options == ["jessica", "liam", "rachel"]
    assert page.listed == ["google/gemini-3.8-flash-tts", "elevenlabs/eleven-v4"]


def reopened(page, **models):
    """The page opened afresh after the settings file got these values under models."""
    cfg = load_config(page.path)
    save_config(cfg.model_copy(update={"models": cfg.models.model_copy(update=models)}), page.path)
    at = AppTest.from_file(PAGE, default_timeout=30).run()
    assert not at.exception
    return at


def choose_voice_model(at, mode, model):
    at.selectbox(key="_voice").set_value((mode, model)).run()
    assert not at.exception


def test_text_model_list_shows_level_and_price(page):
    options = page.at.selectbox(key="models.text").options
    assert "Claude Opus 5.5 · Top · $4 in / $20 out per 1M tokens" in options
    assert "Claude Sonnet 5.5 · Mid" in options  # the catalogue gave no price for it: listed without one
    assert any(option.endswith(" · Budget") for option in options)
    page.at.run()
    assert page.price_calls == 1  # read once for the browser session, not on every redraw


def test_choosing_a_text_model_saves_its_id(page):
    page.at.selectbox(key="models.text").set_value("openai/gpt-6-luna").run()
    click(page.at, "Save")
    assert load_config(page.path).models.text == "openai/gpt-6-luna"


def test_voice_model_list_is_grouped_and_sets_the_mode(page):
    at = page.at
    options = at.selectbox(key="_voice").options
    assert "Gemini 3.8 Flash TTS · Both hosts in one request · about 1.5¢ per minute" in options
    assert "ElevenLabs v4 · Line by line · about 8.1¢ per minute" in options
    assert at.selectbox(key="_voice").value == ("dialogue", "google/gemini-3.8-flash-tts")
    choose_voice_model(at, "per_line", "elevenlabs/eleven-v4-turbo")
    click(at, "Save")
    models = load_config(page.path).models
    assert (models.voice_mode, models.voice_per_line) == ("per_line", "elevenlabs/eleven-v4-turbo")
    assert models.voice_dialogue == "google/gemini-3.8-flash-tts"  # the other mode's model is left alone


def test_models_that_are_not_on_the_list_are_shown_and_kept(page):
    at = reopened(page, text="someone/new-model", voice_mode="per_line", voice_per_line="someone/unknown-tts")
    assert at.selectbox(key="models.text").value == "someone/new-model"
    assert "someone/new-model · Custom" in at.selectbox(key="models.text").options
    assert at.selectbox(key="_voice").value == ("per_line", "someone/unknown-tts")
    assert "someone/unknown-tts · Line by line · Custom" in at.selectbox(key="_voice").options
    assert at.text_input(key="hosts.0.voices.per_line").value == "jessica"  # no voice list: typed by hand instead
    assert "could not be loaded" in page_text(at)
    click(at, "Save")
    models = load_config(page.path).models
    assert (models.text, models.voice_mode, models.voice_per_line) == \
        ("someone/new-model", "per_line", "someone/unknown-tts")


def test_page_works_when_prices_cannot_be_loaded(page):
    page.prices = openrouter.OpenRouterError("the model catalogue: offline")
    at = reopened(page)
    assert "Claude Opus 5.5 · Top" in at.selectbox(key="models.text").options
    assert "ElevenLabs v4 · Line by line" in at.selectbox(key="_voice").options
    assert "Prices could not be loaded from OpenRouter (the model catalogue: offline)" in page_text(at)
    calls = page.price_calls
    at.run()
    assert page.price_calls == calls  # a failure is not repeated on every redraw either


def test_a_custom_voice_model_of_the_other_mode_stays_in_the_list(page):
    at = reopened(page, voice_per_line="someone/unknown-tts")  # the mode is dialogue
    custom = ("per_line", "someone/unknown-tts")
    assert "someone/unknown-tts · Line by line · Custom" in at.selectbox(key="_voice").options
    choose_voice_model(at, *custom)
    choose_voice_model(at, "dialogue", "google/gemini-3.8-flash-tts")
    assert "someone/unknown-tts · Line by line · Custom" in at.selectbox(key="_voice").options  # can be picked again


def voices_shown(at, mode):
    return [at.selectbox(key=f"hosts.{i}.voices.{mode}").value for i in (0, 1)]


def test_voices_and_the_preview_phrase_sit_with_the_voice_model(page):
    lists = [box.label for box in page.at.selectbox]
    assert lists.index("Voice model") < lists.index("Voice of Ann") < lists.index("Voice of Bob")
    assert "Voice" not in lists  # the Hosts section keeps the name and the backstory
    fields = [field.label for field in page.at.text_input]
    assert fields.index("Preview phrase (optional)") > fields.index("Name")


def test_choosing_a_model_of_another_family_picks_its_voices(page):
    at = page.at
    page.voices["microsoft/mai-voice-2.1"] = ["cs-CZ-Grant", "en-US-Harper", "en-US-Grant"]
    choose_voice_model(at, "per_line", "microsoft/mai-voice-2.1")  # jessica and liam belong to another family
    assert voices_shown(at, "per_line") == ["en-US-Harper", "en-US-Grant"]  # of the podcast's language
    assert "Not a voice of this model" not in page_text(at)
    click(at, "Save")
    assert [host.voices.per_line for host in load_config(page.path).hosts] == ["en-US-Harper", "en-US-Grant"]


def test_voices_stay_when_the_new_model_has_them(page):
    page.voices["elevenlabs/eleven-v4-turbo"] = ["rachel", "liam", "jessica"]
    choose_voice_model(page.at, "per_line", "elevenlabs/eleven-v4-turbo")
    assert voices_shown(page.at, "per_line") == ["jessica", "liam"]


def test_coming_back_to_a_model_brings_back_its_voices(page):
    at = page.at
    at.selectbox(key="hosts.0.voices.dialogue").set_value("Zephyr").run()
    choose_voice_model(at, "per_line", "elevenlabs/eleven-v4")
    choose_voice_model(at, "dialogue", "google/gemini-3.8-flash-tts")
    assert voices_shown(at, "dialogue") == ["Zephyr", "Puck"]  # not the saved Kore


def test_a_saved_voice_the_model_lacks_is_flagged(page):
    cfg = load_config(page.path)
    hosts = [h.model_copy(update={"voices": h.voices.model_copy(update={"dialogue": "Nobody"})}) for h in cfg.hosts]
    save_config(cfg.model_copy(update={"hosts": hosts}), page.path)
    at = AppTest.from_file(PAGE, default_timeout=30).run()
    assert not at.exception and page_text(at).count("Not a voice of this model") == 2
    at.selectbox(key="hosts.0.voices.dialogue").set_value("Kore").run()
    at.selectbox(key="hosts.1.voices.dialogue").set_value("Puck").run()
    assert "Not a voice of this model" not in page_text(at)


def test_language_options_come_from_table(page):
    language = page.at.selectbox(key="podcast.language")
    assert language.options == [lang.name for lang in LANGUAGES.values()] and len(language.options) == 13
    language.select("he").run()
    language = page.at.selectbox(key="podcast.language")
    assert language.options[language.index] == "Hebrew"
    click(page.at, "Save")
    assert load_config(page.path).podcast.language == "he"


def test_schedule_toggle_registers(page, monkeypatch):
    at = page.at
    at.toggle(key="schedule.enabled").set_value(True).run()  # the fields below are enabled once it is on
    at.multiselect(key="schedule.weekdays").set_value(["mon", "thu"])
    click(at, "Save")
    [(cfg, config_path)] = page.registered
    assert config_path == page.path and cfg.schedule.enabled and cfg.schedule.weekdays == ["mon", "thu"]
    assert load_config(page.path).schedule.enabled
    click(at, "Save")
    assert len(page.registered) == 1  # nothing changed: no second registration

    at.toggle(key="schedule.enabled").set_value(False)
    click(at, "Save")
    assert len(page.unregistered) == 1 and not load_config(page.path).schedule.enabled

    def broken(cfg, config_path):
        raise schedule.ScheduleError("PowerShell failed: access denied")

    monkeypatch.setattr(schedule, "register", broken)
    at.toggle(key="schedule.enabled").set_value(True)
    click(at, "Save")
    assert any("access denied" in e.value for e in at.error)
    assert not at.toggle(key="schedule.enabled").value and not load_config(page.path).schedule.enabled


def test_build_needs_confirmation(page):
    at = page.at
    click(at, "Build episode now")
    assert page.started == []
    assert any("dollar" in w.value for w in at.warning)
    click(at, "Cancel")
    assert page.started == [] and "Yes, build it" not in {b.label for b in at.button}

    click(at, "Build episode now")
    click(at, "Yes, build it")
    assert runs(page) == [("run", page.path)]
    assert any("Status below follows it" in i.value for i in at.info)
    assert run_buttons_disabled(at) == [True, True]  # one run at a time
    assert [box.label for box in at.status] == ["Starting the run"]  # no episode folder yet

    at.run()
    assert runs(page) == [("run", page.path)]


def test_publish_needs_confirmation(page):
    click(page.at, "Publish last built episode")
    assert page.started == []
    click(page.at, "Yes, publish it")
    assert runs(page) == [("publish", page.path)]


def test_publish_confirmation_names_the_episode(page):
    ep = Episode.create(page.project / "episodes", "my-podcast", date(2026, 11, 8))
    ep.write_json("meta.json", {"title": "Ferry strike", "description": "d"})
    click(page.at, "Publish last built episode")
    assert any("the episode of 2026-11-08 (Ferry strike)" in w.value for w in page.at.warning)


def test_status_shows_the_failed_step(page):
    ep = Episode.create(page.project / "episodes", "my-podcast", date(2026, 12, 6))
    ep.mark_step_done("collect")
    ep.mark_failed("select", "the model is down")
    at = page.at.run()
    assert any(e.value == "select failed: the model is down" for e in at.error)
    [box] = at.status
    assert (box.label, box.state) == ("Episode 2026-12-06: failed", "error")


def started_episode(page):
    """An episode whose collect step is done and whose folder changed a moment ago."""
    ep = Episode.create(page.project / "episodes", "my-podcast", date(2026, 12, 6))
    ep.mark_step_done("collect")
    ep.write_json("items.json", [{"title": str(i)} for i in range(7)])
    return ep


def test_status_follows_a_build_started_anywhere(page):
    started_episode(page)  # as by the scheduled task: this page started nothing
    at = page.at.run()
    [box] = at.status
    assert box.label.startswith("Building episode 2026-12-06") and box.state == "running"
    assert len(at.progress) == 1
    text = page_text(at)
    assert "7 news items" in text and "select" in text


def test_status_tells_a_build_that_went_quiet(page):
    ep = started_episode(page)
    ep.path("run.log").write_text(f"{datetime.now() - timedelta(hours=2):%Y-%m-%d %H:%M:%S},000 INFO "
                                  "podcast_autopilot.pipeline: select started", encoding="utf-8")
    hour_ago = time.time() - 3600
    for name in ("run.log", "."):
        os.utime(ep.path(name), (hour_ago, hour_ago))
    at = page.at.run()
    [box] = at.status
    assert box.state == "error" and "not finished" in box.label and "last activity 1 h 00 min ago" in box.label
    assert "2 h" not in page_text(at)  # the step that was running is not timed: nothing is running


def test_status_says_when_a_running_build_has_been_quiet(page):
    ep = started_episode(page)
    five_minutes_ago = time.time() - 300
    os.utime(ep.dir, (five_minutes_ago, five_minutes_ago))  # one long model call writes nothing meanwhile
    at = page.at.run()
    [box] = at.status
    assert box.state == "running" and "quiet for 5 min 0" in box.label  # a slow test run adds a second or two


def test_status_of_a_built_episode_has_the_player_and_the_log(page):
    ep = started_episode(page)
    for step in ("select", "script", "voice", "mix"):
        ep.mark_step_done(step)
    ep.write_json("meta.json", {"title": "T", "description": "d", "seconds": 61, "bytes": 3})
    ep.write_bytes("episode.mp3", b"ID3")
    ep.path("run.log").write_text("2026-12-06 08:00:00,000 INFO podcast_autopilot.pipeline: mix done\n", "utf-8")
    ep.mark_built()
    at = page.at.run()
    [box] = at.status
    assert (box.label, box.state) == ("Episode 2026-12-06: built", "complete")
    assert not at.progress and at.get("audio")
    assert "1 min 01 s of audio" in page_text(at) and any("mix done" in c.value for c in at.code)


def test_schedule_off_windows_shows_the_cron_line(page, monkeypatch):
    monkeypatch.setattr(ui_actions, "WINDOWS", False)
    at = page.at.run()
    [line] = at.code
    assert "-m podcast_autopilot run --config" in line.value and str(page.path) in line.value
    assert "schedule.enabled" not in [t.key for t in at.toggle]


def test_second_tab_cannot_start_a_second_run(page):
    other = AppTest.from_file(PAGE, default_timeout=30).run()
    click(other, "Build episode now")  # the second tab is asking
    click(page.at, "Build episode now")
    click(page.at, "Yes, build it")  # the first tab starts
    click(other, "Yes, build it")  # the second confirms afterwards
    assert runs(page) == [("run", page.path)]

    reloaded = AppTest.from_file(PAGE, default_timeout=30).run()  # a new session sees the same run
    assert run_buttons_disabled(reloaded) == [True, True]
    assert any("Status below follows it" in i.value for i in reloaded.info)

    (page.project / "cache" / "last-run.log").write_text(
        "error: the episode of 2026-12-06 is already built; run `publish` to publish it\n", encoding="utf-8")
    page.started[0].code = 1
    reloaded.run()
    assert any(e.value.startswith("The run stopped: the episode of 2026-12-06 is already built")
               for e in reloaded.error)
    assert run_buttons_disabled(reloaded) == [False, False]


def test_keys_shown_as_found_or_missing_only(page, monkeypatch):
    secret = "test-key-never-on-the-page"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    at = page.at.run()
    lines = [m.value for m in at.markdown]
    [openrouter_line] = [v for v in lines if "OPENROUTER_API_KEY" in v]
    [telegram_line] = [v for v in lines if "TELEGRAM_BOT_TOKEN" in v]
    assert "found" in openrouter_line and "missing" in telegram_line
    assert secret not in page_text(at)
    assert not any("key" in w.label.lower() or "token" in w.label.lower() for w in at.text_input)


def test_sample_uses_saved_settings(page):
    at = page.at
    at.text_input(key="podcast.title").set_value("Not saved yet")
    click(at, "Sample fragment")
    assert [cfg.podcast.title for cfg in page.samples] == ["My Podcast"]
    assert at.get("audio") and "Tell me more." in page_text(at)

    page.sample_error = StepError("no news from https://example.com/feed/ in the last 7 days")
    click(at, "Sample fragment")
    assert any("no news" in e.value for e in at.error)
    assert not ui_actions.sample_lock(page.path).locked()


def test_sample_cannot_start_twice(page):
    lock = ui_actions.sample_lock(page.path)
    lock.acquire()  # a sample is being made: an earlier click is still running
    try:
        click(page.at, "Sample fragment")
        assert page.samples == [] and any("already" in w.value for w in page.at.warning)
    finally:
        lock.release()
    click(page.at, "Sample fragment")
    assert len(page.samples) == 1 and not lock.locked()


def test_listen_uses_the_voice_in_the_form(page):
    at = page.at
    at.selectbox(key="hosts.0.voices.dialogue").set_value("Zephyr")
    [listen, _] = [b for b in at.button if b.label == "Listen"]
    listen.click().run()
    [(cfg, host_index)] = page.previews
    assert host_index == 0 and cfg.hosts[0].voices.dialogue == "Zephyr"
    assert at.get("audio")
    assert load_config(page.path).hosts[0].voices.dialogue == "Kore"  # listening saves nothing


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def browse(at, kind):
    at.button(key=f"browse.{kind}").click().run()
    assert not at.exception


def test_browse_puts_the_chosen_cover_into_the_field(page):
    art = page.project / "art"
    art.mkdir()
    (art / "cover.png").write_bytes(PNG)
    page.pick = str(art / "cover.png")
    browse(page.at, "cover")
    assert page.asked == ["cover"]
    assert page.at.text_input(key="podcast.cover").value == "art/cover.png"  # inside the project: the short form
    assert page.at.get("image")  # the thumbnail
    assert load_config(page.path).podcast.cover is None  # nothing is written before Save
    click(page.at, "Save")
    assert load_config(page.path).podcast.cover == "art/cover.png"


def test_browse_keeps_the_full_path_of_music_kept_elsewhere(page, tmp_path):
    theme = tmp_path / "elsewhere" / "my theme.mp3"
    theme.parent.mkdir()
    theme.write_bytes(b"ID3")
    page.pick = str(theme)
    browse(page.at, "music")
    assert page.asked == ["music"]
    assert page.at.text_input(key="podcast.music").value == theme.resolve().as_posix()
    assert page.at.get("audio")  # the player
    click(page.at, "Save")
    assert load_config(page.path).podcast.music == theme.resolve().as_posix()


def test_browse_cancel_keeps_the_field(page):
    page.at.text_input(key="podcast.cover").set_value("old.jpg").run()
    browse(page.at, "cover")  # page.pick is None: Cancel
    assert page.at.text_input(key="podcast.cover").value == "old.jpg"


def test_browse_failure_is_shown_and_the_page_goes_on(page):
    page.pick = ui_actions.PickerError("the file window is not available here; type the path instead")
    browse(page.at, "music")
    assert "type the path instead" in page_text(page.at)
    assert not page.at.text_input(key="podcast.music").value


def test_a_path_without_a_file_is_flagged(page):
    page.at.text_input(key="podcast.music").set_value("nope.mp3").run()
    assert "File not found" in page_text(page.at)
    assert not page.at.get("audio")


def test_no_preview_and_no_flag_while_the_fields_are_empty(page):
    assert not page.at.get("image") and not page.at.get("audio")
    assert "File not found" not in page_text(page.at)


def test_a_cover_that_is_not_an_image_leaves_the_page_and_save(page):
    (page.project / "notes.txt").write_text("not a picture")
    page.at.text_input(key="podcast.cover").set_value("notes.txt").run()
    assert not page.at.exception
    assert "cannot be shown" in page_text(page.at) and not page.at.get("image")
    click(page.at, "Save")  # still there and still working
    assert load_config(page.path).podcast.cover == "notes.txt"


def test_a_model_without_voices_of_the_podcast_language_says_so(page):
    at = page.at
    page.voices["microsoft/mai-voice-2.1"] = ["cs-CZ-Grant", "ru-RU-Harper"]  # the podcast is in English
    assert "no voice for English" not in page_text(at)
    choose_voice_model(at, "per_line", "microsoft/mai-voice-2.1")
    assert "This model lists no voice for English" in page_text(at)


def test_a_model_not_opened_yet_takes_the_voices_last_used_in_its_mode(page):
    """Streamlit forgets the fields that are not on the page, and the dialogue voice fields are not while a
    line-by-line model is chosen. Choosing a dialogue model that was not opened before used to crash on that."""
    at = page.at
    page.voices["google/gemini-3.8-flash-lite-tts"] = ["Kore", "Puck", "Zephyr"]
    at.selectbox(key="hosts.0.voices.dialogue").set_value("Zephyr").run()  # not saved
    choose_voice_model(at, "per_line", "elevenlabs/eleven-v4")
    choose_voice_model(at, "dialogue", "google/gemini-3.8-flash-lite-tts")
    assert voices_shown(at, "dialogue") == ["Zephyr", "Puck"]


def test_save_keeps_the_voices_chosen_in_the_mode_that_was_left(page):
    at = page.at
    at.selectbox(key="hosts.0.voices.dialogue").set_value("Zephyr").run()
    choose_voice_model(at, "per_line", "elevenlabs/eleven-v4")
    click(at, "Save")
    cfg = load_config(page.path)
    assert cfg.models.voice_mode == "per_line" and cfg.hosts[0].voices.dialogue == "Zephyr"
