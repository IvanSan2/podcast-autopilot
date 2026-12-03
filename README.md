<p align="center">
  <img src="docs/images/banner.jpg" alt="Podcast Autopilot: from a week of news to a two-host podcast episode" width="100%">
</p>

<p align="center">
  <a href="https://github.com/IvanSan2/podcast-autopilot/actions/workflows/tests.yml"><img src="https://github.com/IvanSan2/podcast-autopilot/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="license: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-blue.svg" alt="python 3.11+"></a>
</p>

Podcast Autopilot turns a week of news into a podcast episode with two hosts. It reads your RSS feeds and Telegram channels, picks the stories, writes the dialogue, voices it, mixes it with music and can publish the result on a schedule. You describe the show in one YAML file or on a local settings page, and the program runs on your own computer.

![The settings page: the Models section with prices and the hosts' voices, and the Status section following a build](docs/images/settings-page.png)

## What you get

- **A whole episode from one command.** `run` goes from the news sources to a finished MP3. If a run fails, the next one continues from the failed step, and you do not pay again for the steps before it.
- **A show you define.** You set the topic, the tone and the length, and give each of the two hosts a name, a character and a voice.
- **13 languages.** The hosts speak the [language you choose](docs/configuration.md#languages), whatever language the news is in.
- **A choice of models.** Text and speech go through [OpenRouter](https://openrouter.ai), so one key covers them. The settings page lists 13 text models and 9 speech models that passed a test run with this program, with live prices.
- **Publishing on GitHub Pages.** The program keeps an RSS feed and a page in a GitHub Pages repository, which Spotify and Apple Podcasts read, and can post each episode to a Telegram channel.
- **A settings page.** On a local page you edit the settings, hear the voices, make a two-minute sample and follow a build step by step.

## How it works

```mermaid
flowchart LR
    collect["collect<br>RSS feeds,<br>Telegram channels"] --> select["select<br>the model picks<br>the stories"]
    select --> script["script<br>a dialogue<br>per story"]
    script --> voice["voice<br>speech model,<br>two voices"]
    voice --> mix["mix<br>ffmpeg,<br>music"]
    mix --> publish["publish<br>RSS feed,<br>Telegram"]
```

Each step writes its result into the episode's folder, `episodes/<podcast id>/<date>/`. The text model answers against a JSON schema, and the program checks each answer before it accepts it: who speaks, how long, in which language. A rejected answer goes back to the model with the list of problems. [Reliability](docs/reliability.md) has the details.

## Quick start

You need Python 3.11 or newer, ffmpeg and ffprobe on `PATH` (version 4.4 or newer; built with 7.1), and an [OpenRouter](https://openrouter.ai) API key.

```bash
git clone https://github.com/IvanSan2/podcast-autopilot.git
cd podcast-autopilot
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[ui]"
cp examples/space-weekly.yaml config.yaml   # Windows cmd: copy examples\space-weekly.yaml config.yaml
```

Then create a file named `.env` next to `config.yaml` with one line:

```
OPENROUTER_API_KEY=your-openrouter-key
```

`examples/space-weekly.yaml` is a show that runs as it is: a ten-minute English episode about the week at NASA. `config.example.yaml` is a template with every setting explained; its feed address is a placeholder to replace.

```bash
python -m podcast_autopilot check      # free: are the settings, the key and ffmpeg in order?
python -m podcast_autopilot sample     # about 10 cents: one story and the goodbye, to hear the voices
python -m podcast_autopilot run        # the full episode
python -m podcast_autopilot ui         # the settings page
```

`sample` writes `episodes/space-weekly/sample/sample.mp3`, and `run` writes `episodes/space-weekly/<date>/episode.mp3`. Publishing is off until you turn it on, so the episode stays on your computer. [Usage](docs/usage.md) describes every command and option.

## The settings page

`python -m podcast_autopilot ui` opens a page that only your computer can reach. It edits the same settings file you can edit by hand.

- Choose the text model and the voice model from lists with current prices. The hosts' voices follow the voice model.
- Press **Listen** to hear a voice, **Sample fragment** to hear a two-minute piece of the show.
- Pick the cover and the music with **Browse…**, and see or hear them on the page.
- Press **Build episode now** and watch the Status section follow the build: the current step, its progress and the log.
- On Windows, turn on a weekly schedule. If the computer was off at the planned time, the program asks before it builds the missed episode.

[The settings page](docs/settings-page.md) covers each section.

## What it costs

You pay OpenRouter for the model calls and nothing else. The table holds measurements from December 2026; they follow the providers' prices.

| What | Models | Cost | Build time |
|---|---|---|---|
| `sample`: one story and the goodbye, 2 minutes of audio | Claude Opus 5.5, Gemini 3.8 Flash TTS | about 10 cents | under 2 minutes |
| Script for one story | Claude Opus 5.5 | about 4.5 cents | |
| Speech | Gemini 3.8 Flash TTS | about 1.4 cents per minute | |
| A full episode: five stories, 10 minutes | Grok 4.7, Gemini 3.8 Flash TTS | about 90 cents | 24 minutes |

Look at the last row before you pick a model by its price list. Grok 4.7 costs less per token than Claude Opus 5.5, yet this episode cost more than the 60 cents estimated for Opus: Grok reasons before it answers, and the provider bills that reasoning as output. The Opus figure is an estimate: five stories at 4.5 cents, five other text calls at about the same price and ten minutes of speech. Each retry of a rejected answer is another paid call, and the settings page names about one dollar when it asks you to confirm a build. Run `sample` with a model to see what it costs you.

## Publishing and scheduling

Both publishing targets are off by default.

- **Showcase site.** A separate public repository served by GitHub Pages holds the MP3 files, `feed.xml` and a page with a player. You submit the feed address once to Spotify, Apple Podcasts or YouTube, and they pick up each new episode.
- **Telegram.** A bot posts the MP3 with the title and the description to your channel.
- **Schedule.** On Windows the settings page registers a weekly task. On Linux and macOS you add one cron line, which the page prints for you.

[Publishing and scheduling](docs/publishing.md) has the setup steps.

## Limits

- Exactly two hosts.
- RSS sources must be RSS 2.0; the program does not read Atom feeds.
- The hosts work from the text the feed carries. When a feed has only summaries, they discuss the summaries.
- The conclusion adds one fact from the model's general knowledge, and it can be wrong. So can anything else a language model writes: listen before you publish.
- Check that a source's terms let you retell its articles. The example uses NASA's feed because NASA content is generally not subject to copyright in the United States.

The full list is in [Reliability and limits](docs/reliability.md).

## Documentation

- [Usage](docs/usage.md): commands, options and what happens on a second run.
- [The settings page](docs/settings-page.md): every section and button.
- [Configuration](docs/configuration.md): every setting, and the supported languages.
- [Publishing and scheduling](docs/publishing.md): the showcase site, Telegram, the weekly task.
- [Reliability and limits](docs/reliability.md): retries, resume, checks, known limits.

## Development

```bash
pip install -e ".[dev,ui]"
python -m pytest -q
```

The tests make no network requests and no paid calls: a fixture fails any test that tries a real HTTP request, and another blocks message boxes and the Windows scheduler. pytest skips the audio tests when ffmpeg is missing. GitHub Actions runs the suite on Python 3.11 and 3.12 for every push and pull request.

```
podcast_autopilot/
  cli.py           commands and flags
  pipeline.py      pre-flight check, step order, resume, publish, sample, run lock
  episode.py       episode folder, state, atomic writes
  steps/           collect, select, script, voice, mix, publish
  sources.py       RSS and Telegram readers
  prompts.py       prompts and JSON schemas
  openrouter.py    chat, speech, voices and prices
  net.py           HTTP requests with retries
  audio.py         ffmpeg and ffprobe calls
  site.py          showcase feed, page and git push
  telegram.py      posting to a channel
  schedule.py      Windows task and the missed-run rule
  ui.py            settings page (Streamlit)
  ui_actions.py    what the page does, testable without Streamlit
  file_dialog.py   the "open file" window behind the Browse buttons
  catalog.py       the tested models and how their prices are shown
  config.py        settings and their defaults
  languages.py     supported languages
config.example.yaml       settings template
examples/space-weekly.yaml  a show that runs as it is
docs/                     the pages listed above
tests/
```

To add a model to the lists, run it once with `sample`, then add its line to `podcast_autopilot/catalog.py`. To add a language, see [Configuration](docs/configuration.md#languages).

## License

[MIT](LICENSE). The licence covers the program. You are responsible for the sources you give it and for the episodes you publish.
