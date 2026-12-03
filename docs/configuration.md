# Configuration

One YAML file per podcast. The program validates it on load and rejects unknown keys. File paths are relative to the settings file; a full path works too. Keys belong in `.env`, not here.

`config.example.yaml` is a template with every setting, and `examples/space-weekly.yaml` is a show that runs as it is.

## Settings

| Setting | Default | Notes |
|---|---|---|
| `podcast.id` | required | Lowercase letters, digits and dashes. Names the episode folder and the scheduled task. |
| `podcast.title` | required | Published in the feed, on the page and in the MP3 tags. |
| `podcast.language` | required | One of the [supported languages](#languages). |
| `podcast.about` | `""` | Tells the script model what the show is about. Never published. |
| `podcast.description` | `""` | Public text for the feed and the page. Falls back to `about`. |
| `podcast.target_minutes` | `10` | 1 to 60. `check` refuses a length that gives one segment more than about 800 words, the most one speech request voices safely. Raise `news_count` along with a longer episode. From 56 minutes on, the conclusion alone runs too long. |
| `podcast.news_count` | `5` | 1 to 12. |
| `podcast.cover` | not set | Cover image for the feed. Apple Podcasts and Spotify require one. |
| `podcast.music` | not set | Background music. Without it the episode is speech only. |
| `podcast.preview_text` | not set | The phrase the Listen buttons speak. Defaults to a phrase in the podcast language. |
| `hosts` | required | Exactly two entries. |
| `hosts[].name` | required | |
| `hosts[].backstory` | `""` | Character notes for the script model. |
| `hosts[].voices.dialogue` | required | Voice name for the dialogue model. In `dialogue` mode the two hosts need different voices. |
| `hosts[].voices.per_line` | required | Voice name for the per-line model. |
| `tone.preset` | `ironic` | `calm`, `ironic`, `edgy` or `serious`. |
| `tone.profanity` | `none` | `none`, `mild` or `allowed`. Anything but `none` marks the feed explicit. `allowed` permits swearing and does not demand it; say what you want in `tone.notes`. |
| `tone.notes` | `""` | Free-text wishes for the script model. |
| `sources.period_days` | `7` | 1 to 31. How far back to read each source. |
| `sources.rss` | `[]` | Feed addresses. RSS 2.0 only: the program does not read Atom feeds. |
| `sources.telegram` | `[]` | Public channel names, such as `@channel`. At least one RSS feed or channel is required. |
| `sources.selection_notes` | `""` | What to prefer or skip when picking the stories. |
| `models.text` | `anthropic/claude-opus-5.5` | OpenRouter model id for selection and the script, in the form `vendor/model`. It must support structured outputs. The tested models are listed in `podcast_autopilot/catalog.py`. |
| `models.voice_mode` | `dialogue` | `dialogue` or `per_line`. The settings page sets it together with the voice model. |
| `models.voice_dialogue` | `google/gemini-3.8-flash-tts` | Speech model for `dialogue` mode: one request voices a whole segment with both hosts. |
| `models.voice_per_line` | `elevenlabs/eleven-v4` | Speech model for `per_line` mode: each line is its own request. |
| `publish.site.enabled` | `false` | |
| `publish.site.repo_path` | not set | The showcase clone. Required when the site is on. |
| `publish.site.base_url` | not set | The public address of the showcase. Required when the site is on. |
| `publish.site.owner_email` | `""` | Owner address in the feed. The feed is public, so anyone can read this address. |
| `publish.site.category` | `News` | The feed's category. |
| `publish.telegram.enabled` | `false` | |
| `publish.telegram.channel` | not set | Such as `@my_channel`. Required when Telegram is on. |
| `schedule.enabled` | `false` | Windows only. Saving on the settings page registers the task. |
| `schedule.weekdays` | `[sun]` | Any of `mon` `tue` `wed` `thu` `fri` `sat` `sun`. |
| `schedule.time` | `"08:00"` | HH:MM, local time. |
| `schedule.every_weeks` | `1` | Windows only; cron cannot skip weeks. |

## Languages

`podcast.language` takes one of 13 codes: `en` English, `ru` Russian, `he` Hebrew, `es` Spanish, `de` German, `fr` French, `pt` Portuguese, `it` Italian, `uk` Ukrainian, `pl` Polish, `tr` Turkish, `ar` Arabic, `hi` Hindi.

The news can be in any language the text model reads. The prompts are in English and tell the model which language the hosts speak. The script check rejects a segment when less than 80% of its letters belong to the language's writing system, and the model gets another try.

To add a language, add one entry to `LANGUAGES` in `podcast_autopilot/languages.py`:

```python
_lang("nl", "Dutch", "LATIN", "Hallo, dit is een stemtest."),
```

The arguments are the code, the English name, the prefix of the Unicode character names of the language's script (`LATIN`, `CYRILLIC`, `ARABIC` and so on) and a short phrase for the Listen buttons. A right-to-left language also needs its code in `_RTL` in `podcast_autopilot/site.py`, and `tests/test_languages.py` lists the supported codes.

Chinese, Japanese and Korean are not supported yet. The program counts script length in words by splitting on spaces, and these languages do not put spaces between words.
