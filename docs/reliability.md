# Reliability and limits

## What the steps do

1. **collect** reads each configured RSS feed and public Telegram channel back over the last `period_days` days and drops repeats.
2. **select** shows the text model the 200 newest stories and asks it to pick the `news_count` most interesting ones and their running order.
3. **script** has the text model write the dialogue one segment at a time: an introduction, one segment per story, a conclusion and an outro. Then it asks for the episode title and description.
4. **voice** sends each segment to a speech model. In `dialogue` mode one request voices a whole segment with both hosts; in `per_line` mode each line is its own request.
5. **mix** joins the segments with ffmpeg, lays the background music under them at -15 dB if you set one, and writes a 96 kbit/s MP3. A limiter holds speech and music together under full scale.
6. **publish** adds the episode to the showcase site and posts it to a Telegram channel. Both targets are off until you switch them on.

All model calls go through OpenRouter.

## How a run survives trouble

- The text model answers against a strict JSON schema. The program then checks each answer. For a script segment it checks the speakers, the number and length of the turns, that both hosts speak, that no host has three turns in a row, the length in words (at most 1,100, so the segment fits one speech request) and the writing system. The episode title must fit on one line of 120 characters. An empty answer or one that is not JSON counts as rejected too. The program sends a rejected answer back with the list of problems, up to three attempts in all.
- Network errors and the HTTP answers 429, 500, 502, 503 and 504 get up to three attempts with growing pauses. Text and speech requests wait up to 10 minutes for an answer, since voicing a long segment takes over a minute. The Telegram post gets one attempt, so a lost answer cannot cause a second post.
- Each step writes its result to the episode folder through a temporary file and a rename, so a half-written file never looks finished. A failed run continues from the failed step and does not pay again for the steps before it. The script step also saves each segment as soon as it is written.
- On a resumed run, the voice step voices only the segments that have no usable audio yet. It checks each new file against the length of its text, so a cut-off answer counts as a failure.
- A lock file, `episodes/<podcast id>/run.lock`, lets one `run`, `publish` or `sample` work on a podcast at a time.
- `published.json` records each target as soon as it succeeds. A repeated `publish` skips the targets already done, and a failure on one target does not stop the other.
- `run`, `sample` and `publish` start with the free pre-flight check and stop if it finds a problem, before any paid call. A command that publishes nothing leaves out the publishing checks.
- Error messages and logs mask the keys. Each episode keeps its own `run.log`.

## Limits

- Exactly two hosts.
- RSS sources must be RSS 2.0. An Atom feed gives no stories, and `run` logs a warning that names the source.
- The program uses the article text the feed carries. When a feed has only a summary, the hosts discuss the summary; the program does not fetch the article page.
- Telegram sources must be public channels. The program reads their `t.me/s/` web preview.
- The program registers the schedule on Windows only. On Linux and macOS you add the cron line yourself.
- The episode is mono.
- The program does not check the cover image's size or format.
- The feed follows Apple's public podcast requirements. It has not been checked against Spotify's documentation.
- If the program dies after Telegram accepts a post and before `published.json` records it, the next `publish` posts the episode again.
- The speech models have been judged by ear in Russian only.
- The conclusion includes one fact from the model's general knowledge. The prompt limits it to well-known facts about the main story's topic, with no figures or dates beyond the news, and it can still be wrong.
- A model's price per token does not tell you what an episode costs. A model that reasons before it answers bills the reasoning as output: one measured ten-minute episode cost about 90 cents and took 24 minutes to build with Grok 4.7.
- A setting of `profanity: allowed` permits swearing and does not make the hosts swear. In a test, both Claude Opus 5.5 and Grok 4.7 swore once the tone was `edgy` and `tone.notes` asked for it.
