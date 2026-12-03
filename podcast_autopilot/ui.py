"""The local settings page, served on 127.0.0.1 by: python -m podcast_autopilot ui --config <file>

Streamlit runs this file as a script, so its imports are absolute. Each field's key is the dotted path of the
setting it edits (see ui_actions.form_values); a key the session does not hold is filled from the saved file."""
import argparse
import json
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from podcast_autopilot import catalog, openrouter, pipeline, ui_actions
from podcast_autopilot.config import Config, ConfigError, load_config, parse_config
from podcast_autopilot.episode import StepError, latest_episode
from podcast_autopilot.languages import LANGUAGES

TONES = {"calm": "Calm", "ironic": "Ironic", "edgy": "Edgy", "serious": "Serious"}
PROFANITY = {"none": "None", "mild": "Mild", "allowed": "Allowed"}
DAYS = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
        "sat": "Saturday", "sun": "Sunday"}
BADGES = {"done": ":green-badge[:material/check: {}]", "failed": ":red-badge[:material/close: {}]",
          "running": ":orange-badge[:material/sync: {}]", "pending": ":gray-badge[{}]"}
CONFIRM = {
    "run": ("Build today's episode now? This spends about one dollar on the text and voice models and "
            "publishes the episode to the enabled targets. It uses the saved settings.", "Yes, build it"),
    "publish": ("Publish {episode} to the enabled targets now? Listeners will see it.", "Yes, publish it"),
}


def config_path() -> Path:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", default="config.yaml")
    return Path(parser.parse_known_args()[0].config).absolute()


def form(saved: Config) -> dict:
    values = {key: st.session_state[key] for key in ui_actions.form_values(saved) if key in st.session_state}
    # The voice fields of the mode that is not chosen are not on the page; set_voice_model keeps what they held.
    kept = st.session_state.get("_model_voices", {})
    for mode in catalog.MODES:
        if mode != st.session_state["models.voice_mode"]:
            values.update({f"hosts.{i}.voices.{mode}": voice for i, voice in enumerate(kept.get(mode, []))})
    return values


AUDIO = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac"}


def player(path: Path, *, autoplay: bool = False) -> None:
    st.audio(str(path), format=AUDIO.get(path.suffix.lower(), "audio/wav"), autoplay=autoplay)


def notice(slot: str, kind: str, text: str) -> None:
    st.session_state[f"_notice.{slot}"] = (kind, text)


def show_notice(slot: str) -> None:
    if shown := st.session_state.pop(f"_notice.{slot}", None):
        getattr(st, shown[0])(shown[1])


def voice_list(model: str) -> list[str] | str:
    """The model's voices, or why they could not be listed. Kept for the session: a slow failure must not
    repeat on every click."""
    known = st.session_state.setdefault("_voices", {})
    if model not in known:
        try:
            known[model] = openrouter.list_voices(model)
        except openrouter.OpenRouterError as err:
            known[model] = str(err)
    return known[model]


# Callbacks run before the page is drawn again, so they may change field values.

def save(config: Path) -> None:
    try:
        saved = load_config(config)
        cfg, problem = ui_actions.save_settings(ui_actions.settings_from_form(saved, form(saved)), config)
    except ConfigError as err:
        notice("save", "error", f"Not saved: {err}")
        return
    st.session_state["schedule.enabled"] = cfg.schedule.enabled
    if problem:
        notice("save", "error", f"Saved, but {problem}")
    else:
        notice("save", "success", f"Saved to {config.name}.")


def ask(command: str, config: Path, project_dir: Path) -> None:
    try:
        problems = pipeline.preflight(load_config(config), project_dir, publish=True)
    except ConfigError as err:
        problems = [str(err)]
    st.session_state["_confirm"] = None if problems else command
    if problems:
        notice("run", "error", "Fix these first:\n" + "\n".join(f"- {p}" for p in problems))


def start(command: str, config: Path) -> None:
    pending, st.session_state["_confirm"] = st.session_state.get("_confirm"), None
    if ui_actions.may_start(config, command, pending):  # a repeated or stale click, or a run already going
        ui_actions.start_run(config, command)


def cancel() -> None:
    st.session_state["_confirm"] = None


# Sections, top to bottom.

def browse(key: str, kind: str, project_dir: Path) -> None:
    try:
        chosen = ui_actions.pick_file(kind, project_dir)
    except ui_actions.PickerError as err:
        notice(key, "error", f"No file chosen: {err}.")
        return
    if chosen:  # None is Cancel
        st.session_state[key] = ui_actions.settings_path(chosen, project_dir)


def file_field(label: str, kind: str, placeholder: str, project_dir: Path) -> Path | None:
    """A path field with a Browse button, drawn in the current column. Returns the file it names, if there is one."""
    key = f"podcast.{kind}"
    st.text_input(label, key=key, placeholder=placeholder, help="Relative to the settings file, or a full path.")
    st.button("Browse…", key=f"browse.{kind}", icon=":material/folder_open:", on_click=browse,
              args=(key, kind, project_dir), help="Choose the file in a window of this computer.")
    show_notice(key)
    written = (st.session_state.get(key) or "").strip()
    if not written:
        return None
    path = project_dir / written  # a full path replaces the base
    if path.is_file():
        return path
    st.caption(":material/warning: File not found.")
    return None


def preview(draw, path: Path) -> None:
    """Show a chosen file. Any file can be behind the path, so a failure must leave the page and its Save button."""
    try:
        draw(path)
    except Exception:  # not an image, unreadable, ...: whatever the reason, it is only the preview
        st.caption(":material/warning: This file cannot be shown here.")


def podcast_section(project_dir: Path) -> None:
    st.header("Podcast", divider="gray")
    st.text_input("Title", key="podcast.title")
    language, minutes, news = st.columns(3)
    language.selectbox("Language", list(LANGUAGES), format_func=lambda code: LANGUAGES[code].name,
                       key="podcast.language")
    minutes.number_input("Length, minutes", min_value=1, max_value=60, key="podcast.target_minutes")
    news.number_input("News items", min_value=1, max_value=12, key="podcast.news_count")
    st.text_area("Topic for the script", key="podcast.about",
                 help="Tells the script model what the show is about. Never published.")
    st.text_area("Public description", key="podcast.description",
                 help="Shown in the feed and on the showcase page. When empty, the topic is used.")
    cover, music = st.columns(2)
    with cover:
        if shown := file_field("Cover file", "cover", "e.g. assets/cover.jpg", project_dir):
            preview(lambda path: st.image(str(path), width=160), shown)
    with music:
        if shown := file_field("Music file", "music", "e.g. assets/theme.mp3", project_dir):
            preview(player, shown)


def hosts_section() -> None:
    st.header("Hosts", divider="gray")
    st.caption("Their voices are chosen under Models, next to the voice model.")
    for i, column in enumerate(st.columns(2, gap="large")):
        with column:
            st.subheader(f"Host {i + 1}")
            st.text_input("Name", key=f"hosts.{i}.name")
            st.text_area("Backstory", key=f"hosts.{i}.backstory", height=100)


def listen(saved: Config, project_dir: Path, host_index: int) -> None:
    try:
        cfg = parse_config(ui_actions.settings_from_form(saved, form(saved)))  # the voice in the form, unsaved
        with st.spinner("Voicing the preview phrase..."):
            path = ui_actions.preview_voice(cfg, project_dir, host_index)
    except (ConfigError, openrouter.OpenRouterError) as err:
        st.error(str(err))
    else:
        player(path, autoplay=True)


def tone_section() -> None:
    st.header("Tone", divider="gray")
    st.segmented_control("Style", list(TONES), format_func=TONES.get, key="tone.preset", required=True)
    st.segmented_control("Strong language", list(PROFANITY), format_func=PROFANITY.get, key="tone.profanity",
                         required=True)
    st.text_area("In your own words", key="tone.notes", placeholder="Anything else about how the hosts talk.")


def sources_section() -> None:
    st.header("Sources", divider="gray")
    rss, telegram = st.columns(2)
    rss.text_area("RSS feeds", key="sources.rss", placeholder="https://example.com/feed/",
                  help="One address per line.")
    telegram.text_area("Telegram channels", key="sources.telegram", placeholder="@channel",
                       help="One public channel per line.")
    st.number_input("Period, days", min_value=1, max_value=31, key="sources.period_days",
                    help="Only news from this many recent days is used.")
    st.text_area("Selection notes", key="sources.selection_notes",
                 help="What to prefer or skip when the news is picked.")


def price_list() -> dict[str, dict] | str:
    """OpenRouter's prices, or why they could not be read. Kept for the browser session, like the voice lists."""
    if "_prices" not in st.session_state:
        try:
            st.session_state["_prices"] = openrouter.list_prices()
        except openrouter.OpenRouterError as err:
            st.session_state["_prices"] = str(err)
    return st.session_state["_prices"]


def set_voice_model(saved: Config) -> None:
    """The chosen pair becomes the voice mode and that mode's model, and the hosts' voices follow the model.

    Each model family has its own voices, and the settings hold one voice per host and mode. Only the current
    mode's voice fields are on the page, and Streamlit forgets a field that is not drawn, so what was chosen is
    kept here, per model and per mode, for as long as the page is open: coming back brings the voices back."""
    choice = st.session_state["_voice"]
    if not isinstance(choice, tuple):  # a plain string would be a label of an earlier draw of the list: ignore it
        return
    kept = st.session_state.setdefault("_model_voices", {})
    was = st.session_state["models.voice_mode"]
    left = [st.session_state.get(f"hosts.{i}.voices.{was}", getattr(host.voices, was))
            for i, host in enumerate(saved.hosts)]
    kept[was, st.session_state[f"models.voice_{was}"]] = kept[was] = left
    mode, model = choice
    st.session_state["models.voice_mode"] = mode
    st.session_state[f"models.voice_{mode}"] = model
    wanted = kept.get(choice) or kept.get(mode) or [getattr(host.voices, mode) for host in saved.hosts]
    voices = voice_list(model)
    if not isinstance(voices, str):  # with no list for the model the wanted voices stand as they are
        wanted = ui_actions.host_voices(voices, st.session_state["podcast.language"], wanted)
    for i, voice in enumerate(wanted):
        st.session_state[f"hosts.{i}.voices.{mode}"] = voice


def voices_row(saved: Config, project_dir: Path) -> None:
    """Each host's voice of the chosen model, with a Listen button, and the phrase Listen speaks."""
    mode = st.session_state["models.voice_mode"]
    voices = voice_list(st.session_state[f"models.voice_{mode}"])
    if isinstance(voices, str):
        st.warning(f"The voices could not be loaded: {voices}. Type the voice names; reload the page to try again.")
    for i, column in enumerate(st.columns(2, gap="large")):
        with column:
            key, name = f"hosts.{i}.voices.{mode}", st.session_state[f"hosts.{i}.name"].strip() or f"host {i + 1}"
            if isinstance(voices, str):
                st.text_input(f"Voice of {name}", key=key)
            else:
                current = st.session_state[key]
                st.selectbox(f"Voice of {name}", voices if current in voices else [current, *voices], key=key)
                if current not in voices:  # as in a settings file written for another model
                    st.caption(":material/warning: Not a voice of this model. Choose one from the list.")
            if st.button("Listen", key=f"listen.{i}", icon=":material/play_arrow:"):
                listen(saved, project_dir, i)
    language = st.session_state["podcast.language"]
    if not isinstance(voices, str) and ui_actions.language_gap(voices, language):
        st.caption(f":material/warning: This model lists no voice for {LANGUAGES[language].name}. Check with "
                   "Listen that the chosen voices can speak it.")
    st.text_input("Preview phrase (optional)", key="podcast.preview_text",
                  placeholder=LANGUAGES[language].sample,
                  help="What Listen says. The first listen of a voice is a paid speech request of under a cent; "
                       "repeats play from the cache for free.")


def models_section(saved: Config, project_dir: Path) -> None:
    st.header("Models", divider="gray")
    loaded = price_list()
    prices = {} if isinstance(loaded, str) else loaded
    text = {m.id: m for m in catalog.TEXT}
    voice = {(m.mode, m.id): m for m in catalog.VOICE}

    def text_label(model: str) -> str:
        if model not in text:
            return catalog.label(model, "Custom", catalog.text_price(prices.get(model)))
        return catalog.label(text[model].name, catalog.TIERS[text[model].tier],
                             catalog.text_price(prices.get(model)))

    def voice_label(choice: tuple[str, str]) -> str:
        mode, model = choice
        if choice not in voice:
            return catalog.label(model, catalog.MODES[mode], "Custom")
        return catalog.label(voice[choice].name, catalog.MODES[mode],
                             catalog.voice_price(voice[choice], prices.get(model)))

    # A label of an earlier draw can come back as the value (see catalog.text_model_id): show its model again.
    current = st.session_state["models.text"] = catalog.text_model_id(st.session_state["models.text"])
    st.selectbox("Text model", [*text] if current in text else [*text, current], format_func=text_label,
                 key="models.text", accept_new_options=True,
                 help="Chooses the stories and writes the script. The price is per million tokens: \"in\" for "
                      "the text the model reads, \"out\" for the text it writes. You can type the id of any other "
                      "OpenRouter model that supports structured outputs.")
    # One list for both voice modes: the settings keep the mode and one model per mode, the list shows the pair.
    pairs = {mode: (mode, st.session_state[f"models.voice_{mode}"]) for mode in catalog.MODES}  # may be unlisted
    st.session_state["_voice"] = pairs[st.session_state["models.voice_mode"]]
    st.selectbox("Voice model", [*voice, *(pair for pair in pairs.values() if pair not in voice)],
                 format_func=voice_label,
                 key="_voice", on_change=set_voice_model, args=(saved,),
                 help="\"Both hosts in one request\" voices a whole segment at once, \"Line by line\" voices each "
                      "line on its own. Each model family has its own voices: the hosts' voices below follow the "
                      "model you choose.")
    st.caption("Prices are read from OpenRouter when the page opens; the speech price is a rough estimate for a "
               "minute of audio." if not isinstance(loaded, str) else
               f"Prices could not be loaded from OpenRouter ({loaded}). Reload the page to try again.")
    voices_row(saved, project_dir)


def publishing_section() -> None:
    st.header("Publishing", divider="gray")
    site = st.toggle("Showcase site", key="publish.site.enabled",
                     help="A page and an RSS feed in a git clone that is pushed after each episode.")
    left, right = st.columns(2)
    left.text_input("Site folder", key="publish.site.repo_path", disabled=not site,
                    help="The git clone of the showcase; relative to the settings file.")
    right.text_input("Site address", key="publish.site.base_url", disabled=not site,
                     placeholder="https://name.github.io/podcast")
    left.text_input("Owner e-mail", key="publish.site.owner_email", disabled=not site,
                    help="Shown in the feed as the owner's address.")
    right.text_input("Category", key="publish.site.category", disabled=not site)
    telegram = st.toggle("Telegram channel", key="publish.telegram.enabled")
    st.text_input("Channel", key="publish.telegram.channel", disabled=not telegram, placeholder="@my_channel")
    st.caption("Keys are read from the .env file next to the settings file. This page never shows or edits them.")
    for name, found in ui_actions.key_status().items():
        st.markdown(f"{BADGES['done' if found else 'failed'].format('found' if found else 'missing')} `{name}`")


def schedule_section(saved: Config, config: Path) -> None:
    st.header("Schedule", divider="gray")
    if not ui_actions.WINDOWS:
        st.caption("The weekly schedule uses the Windows Task Scheduler. On this system, add this line to your "
                   "crontab (`crontab -e`); cron cannot skip weeks, so “every N weeks” does not apply.")
        st.code(ui_actions.cron_line(saved, config), language="bash", wrap_lines=True)
        return
    on = st.toggle("Build on a schedule", key="schedule.enabled",
                   help="Saving registers a Windows Task Scheduler task. It runs while you are signed in.")
    days, at, weeks = st.columns([2, 1, 1])
    days.multiselect("Weekdays", list(DAYS), format_func=DAYS.get, key="schedule.weekdays", disabled=not on)
    at.time_input("Time", key="schedule.time", disabled=not on)
    weeks.number_input("Every N weeks", min_value=1, key="schedule.every_weeks", disabled=not on)


# A segment may take three model calls of up to ten minutes each, and the run writes nothing in between. A
# "building" episode that has been silent for longer than that is taken for one whose run has died.
QUIET_SECONDS = 1860


def progress_now(saved: Config, config: Path, project_dir: Path) -> tuple[dict | None, dict | None, bool]:
    """The run this page started, the latest episode's progress, and whether something is being built right now."""
    run = ui_actions.last_run(config)
    seen = ui_actions.episode_progress(project_dir, saved.podcast.id, expected=saved.podcast.news_count + 3)
    going = seen is not None and seen["status"] == "building" and seen["idle"] < QUIET_SECONDS
    return run, seen, going or (run is not None and run["state"] == "running")


def status_block(saved: Config, config: Path, project_dir: Path) -> None:
    """Drawn again on a timer, without the rest of the page: every run can be followed, whoever started it."""
    run, seen, busy = progress_now(saved, config, project_dir)
    if busy != st.session_state["_busy"]:  # a run began or ended: the timer and the buttons depend on it
        st.rerun()
    if run and run["state"] == "failed":
        st.error(f"The run stopped: {run['detail']}")
    building = seen is not None and seen["status"] == "building"
    if run and run["state"] == "running" and not building:
        st.status("Starting the run", state="running")  # the checks before the first step make no folder yet
    if seen is None:
        st.caption("No episode yet.")
        return
    if building and busy:
        quiet = f"quiet for {ui_actions.clock(seen['idle'])}" if seen["idle"] >= 120 else None
        title = catalog.label(f"Building episode {seen['day']}", ui_actions.clock(seen["seconds"]), quiet)
        state = "running"
    elif building:
        title, state = (f"Episode {seen['day']}: not finished · last activity "
                        f"{ui_actions.clock(seen['idle'])} ago"), "error"
    else:
        title, state = f"Episode {seen['day']}: {seen['status']}", "error" if seen["status"] == "failed" else "complete"
    box = st.status(title, state=state, expanded=True)  # not as a "with" block: leaving one marks it complete
    if building:
        box.progress(seen["fraction"])
    for row in seen["rows"]:
        # A step is timed while it runs or after it; in an episode that nothing is building, no step runs.
        timed = row["seconds"] is not None and (row["state"] == "done" or busy)
        took = ui_actions.clock(row["seconds"]) if timed else None
        if row["state"] == "failed":
            box.markdown(BADGES["failed"].format(row["step"]))
            box.error(f"{row['step']} failed: {row['detail']}")
        else:
            box.markdown(catalog.label(BADGES[row["state"]].format(row["step"]), row["detail"], took))
    if seen["log"]:
        box.expander("Log").code("\n".join(seen["log"]), language=None, wrap_lines=True)


def status_section(saved: Config, config: Path, project_dir: Path) -> None:
    st.header("Status", divider="gray")
    st.session_state["_busy"] = busy = progress_now(saved, config, project_dir)[2]
    st.fragment(status_block, run_every=2 if busy else 10)(saved, config, project_dir)
    # The players stay outside the timed block, so a redraw cannot interrupt what is playing.
    ep = latest_episode(project_dir / "episodes", saved.podcast.id)
    sample = project_dir / "episodes" / saved.podcast.id / "sample" / "sample.mp3"
    if ep is not None and ep.has("episode.mp3"):
        player(ep.path("episode.mp3"))
    elif sample.exists():
        st.caption("Latest sample")
        player(sample)


def actions(saved: Config, config: Path, project_dir: Path) -> None:
    st.button("Save", type="primary", icon=":material/save:", width="stretch", on_click=save, args=(config,))
    if ui_actions.settings_from_form(saved, form(saved)) != saved.model_dump(mode="json"):
        st.caption(":orange[Unsaved changes]: the sample and the build use the saved settings.")
    show_notice("save")
    st.divider()

    if st.button("Sample fragment", icon=":material/graphic_eq:", width="stretch"):
        lock = ui_actions.sample_lock(config)
        if not lock.acquire(blocking=False):
            st.warning("A sample is already being made. Wait for it to finish.")
        else:
            try:
                with st.spinner("Writing and voicing the sample..."):
                    pipeline.run_sample(load_config(config), project_dir)
                    st.session_state["_sample"] = True
            except (ConfigError, StepError) as err:
                st.session_state["_sample"] = False
                st.error(str(err))
            finally:
                lock.release()
    st.caption("Paid, about 10 cents. Writes and voices one news story and the outro from the **saved** settings.")
    folder = project_dir / "episodes" / saved.podcast.id / "sample"
    if st.session_state.get("_sample") and (folder / "sample.mp3").exists():
        player(folder / "sample.mp3")
        with st.expander("Dialogue"):
            names = {"host1": saved.hosts[0].name, "host2": saved.hosts[1].name}
            for segment in json.loads((folder / "script.json").read_text(encoding="utf-8"))["segments"]:
                for turn in segment["turns"]:
                    st.markdown(f"**{names[turn['speaker']]}:** {turn['text']}")
    st.divider()

    run = ui_actions.last_run(config)
    running = run is not None and run["state"] == "running"
    st.button("Build episode now", icon=":material/rocket_launch:", width="stretch", disabled=running,
              on_click=ask, args=("run", config, project_dir))
    st.caption("Paid, about one dollar. Builds today's episode from the saved settings in the background and "
               "publishes it to the enabled targets.")
    st.button("Publish last built episode", icon=":material/publish:", width="stretch", disabled=running,
              on_click=ask, args=("publish", config, project_dir))
    st.caption("Publishes the latest built episode to the enabled targets. Builds nothing.")
    show_notice("run")
    if running:
        st.session_state["_confirm"] = None  # a question asked before the run started no longer stands
        st.info("Running in the background; closing this page does not stop it. "
                "Status below follows it.")
    elif command := st.session_state.get("_confirm"):
        text, yes = CONFIRM[command]
        st.warning(text.format(episode=ui_actions.latest_name(project_dir, saved.podcast.id)))
        left, right = st.columns(2)
        left.button(yes, type="primary", on_click=start, args=(command, config))
        right.button("Cancel", on_click=cancel)


def main() -> None:
    st.set_page_config(page_title="Podcast Autopilot", page_icon=":material/podcasts:")
    config = config_path()
    project_dir = config.parent
    load_dotenv(project_dir / ".env")
    try:
        saved = load_config(config)
    except ConfigError as err:
        st.error(str(err))
        st.stop()
    for key, value in ui_actions.form_values(saved).items():
        st.session_state.setdefault(key, value)

    st.title(saved.podcast.title)
    st.caption(f"Podcast Autopilot settings · `{config}`")
    podcast_section(project_dir)
    hosts_section()
    tone_section()
    sources_section()
    models_section(saved, project_dir)
    publishing_section()
    schedule_section(saved, config)
    status_section(saved, config, project_dir)
    with st.sidebar:
        actions(saved, config, project_dir)


main()
