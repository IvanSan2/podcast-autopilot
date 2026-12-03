# Usage

Every command takes `--config FILE`. The default is `config.yaml` in the current folder. The folder of that file also holds `.env`, `episodes/` and `cache/`.

The `.env` file holds the keys, one per line. Leave out `TELEGRAM_BOT_TOKEN` if you do not post to Telegram.

```
OPENROUTER_API_KEY=your-openrouter-key
TELEGRAM_BOT_TOKEN=your-bot-token
```

## Commands

| Command | What it does | Cost |
|---|---|---|
| `check` | Pre-flight check: the settings, the OpenRouter key, ffmpeg and ffprobe, whether each segment fits one speech request, whether the speech model offers each host's voice, the cover and music files, the showcase clone (a repository of its own, not behind its upstream branch, with a local commit author, then a `git push --dry-run`), the Telegram token. Prints each problem, or "everything is ready". | Free |
| `sample` | Writes and voices one story (the newest from the first source) and the outro, so you can hear the text and the voices. Skips selection, mixing and publishing. | About 10 cents |
| `run` | Builds today's episode step by step and publishes it to the enabled targets. A second `run` on the same day continues a failed episode from the failed step. | Paid |
| `publish` | Publishes a built episode to the enabled targets it has not reached yet. `--day YYYY-MM-DD` picks the episode; the default is the latest. Builds nothing. With no target on, it sends nothing and prints that the episode is built. | Free |
| `ui` | Opens the settings page in the browser. Ctrl+C stops it. | Free; three buttons on the page spend money |

`run`, `sample` and `publish` start with this free check and stop if it finds a problem, before any paid call. `sample` and `run --no-publish` publish nothing, so they leave out the checks of the showcase clone and the Telegram token.

## Options of `run`

- `--redo STEP` builds again from `collect`, `select`, `script`, `voice` or `mix`, deleting the results of that step and the later ones. It refuses once the episode is published anywhere.
- `--resume YYYY-MM-DD` continues the unfinished episode of that day. Without it, `run` continues only today's episode and leaves an older unfinished one as it is, so week-old news cannot go out unnoticed.
- `--no-publish` builds the episode and stops before publishing.
- `--scheduled` is for the Windows scheduled task: it builds on time and asks before building a missed episode. It refuses the other three options. See [Publishing and scheduling](publishing.md#scheduling).

## One episode a day

A podcast gets one episode per day. Once today's episode is built, another `run` stops with "already built", with one exception: if publishing failed or `--no-publish` skipped it, `run` runs only the publish step. To build the episode again, use `--redo`.

With every publishing target off, `run` builds the episode, sends it nowhere and still counts its publish step as done. To send that episode out later, turn on a target and run `publish`.

If the latest earlier episode is unfinished, or built but its publishing failed, `run` prints a warning with the command that finishes it: `run --resume <date>` or `publish --day <date>`.

## Where the files go

```
episodes/<podcast id>/<YYYY-MM-DD>/
  items.json       the news that was collected
  selected.json    the stories that were chosen
  script/          one file per written segment
  script.json      the whole script
  meta.json        title, description, length
  audio/           one file per voiced segment
  episode.mp3      the finished episode
  published.json   where the episode has been published
  state.json       which steps are done
  run.log          what happened, with the keys masked
episodes/<podcast id>/sample/sample.mp3
cache/voices/      the phrases played by the Listen buttons
cache/last-run.log the output of the last run started from the settings page
```
