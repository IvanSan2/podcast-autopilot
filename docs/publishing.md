# Publishing and scheduling

Both publishing targets are off by default. Turn them on under `publish` in the settings file or on the settings page, then run `check`. An episode built while both were off goes out with `publish`.

## Showcase site

The showcase is a separate public git repository served by GitHub Pages, which keeps the MP3 files out of the code repository. To set it up:

1. Create a public repository and turn on GitHub Pages for the branch you will push to.
2. Clone it next to this project, for example to `../my-podcast-site`. It must be a repository of its own: `check` refuses the code repository. The clone needs push credentials that work without a prompt. The program runs plain `git push` and holds no GitHub token.
3. In the clone, set the commit author. The program commits with the clone's own settings and refuses a clone without them, so your global git identity never appears in the public history:

   ```bash
   git config user.name "Your Name"
   git config user.email "you@example.com"
   ```

4. Give the branch an upstream. A clone of a repository that already has a commit has one. In a new, empty repository, commit a first file, such as a README, and push it once with `git push -u origin HEAD`.
5. Set `publish.site.repo_path` to the clone and `publish.site.base_url` to its Pages address. `check` checks the steps above and runs `git push --dry-run` in the clone.

Each publish copies the episode to `episodes/<YYYY-MM-DD>.mp3` in the clone, updates `episodes.json`, rebuilds `feed.xml` (RSS 2.0 with `itunes:` tags) and `index.html` (the episode list with a player), copies the cover, commits and pushes.

Set `podcast.cover` before you submit the feed: Apple Podcasts and Spotify require a cover image. The feed is public, and so is `publish.site.owner_email` if you set it. Submit the feed address, `<base_url>/feed.xml`, once to Spotify, Apple Podcasts and YouTube. They pick up new episodes from the feed.

### After a failed push

Before it writes anything, the publish step compares the clone with the upstream branch. If an earlier push failed, it removes what that push left behind, so the failed episode never goes out together with a later one; run `publish --day <date>` to publish it. A rebuilt episode of the same day replaces its unpushed version.

### If you change the showcase yourself

Keep the clone in step with GitHub:

- A clone that lacks a commit of its upstream branch is refused, for example after GitHub added a `CNAME` file for a custom domain. Run `git pull --no-rebase` in the clone.
- Push your own changes before the next publish. Whatever is not pushed by then goes out with the next episode, inside that episode's commit, and that includes files you have not committed. One exception: an episode you added to `episodes.json` by hand and never pushed is taken off the list, as the leftover of a failed push would be.

## Telegram

Create a bot with `@BotFather` and add it to your channel as an admin that can post. Put `TELEGRAM_BOT_TOKEN` in `.env` and set `publish.telegram.channel` to the channel's `@name`. The bot posts the MP3 with a caption of the episode title, the description and, when the site is on, its address. Telegram accepts files up to 50 MB from bots.

## Scheduling

**Windows.** On the settings page, turn on "Build on a schedule", pick the weekdays, the time and "every N weeks", and save. The page registers a Task Scheduler task named `PodcastAutopilot-<podcast id>` that runs `run --scheduled` without a console window while you are signed in. The task also starts on battery power and keeps running if you unplug the laptop. Turning the schedule off and saving removes the task. No command registers or removes it; only Save on the page does.

If the computer was off at the planned time, the task starts when it can and asks in a message box before building the missed episode. A run more than 15 minutes late counts as missed. After a No, the program records the skip and does not ask about that date again. A failed scheduled run shows its error in a message box.

**Linux and macOS.** The program registers nothing. Add a line to your crontab with `crontab -e`; the settings page shows the line with your paths. For Sundays at 08:00:

```
0 8 * * sun cd /home/you/podcast-autopilot && /home/you/podcast-autopilot/.venv/bin/python -m podcast_autopilot run --config /home/you/podcast-autopilot/config.yaml
```

Use plain `run` here: `--scheduled` needs Windows message boxes. Cron does not catch up on a time the computer missed.
