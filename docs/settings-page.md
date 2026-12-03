# The settings page

`python -m podcast_autopilot ui` starts a Streamlit page on 127.0.0.1, so only this computer can open it. Streamlit's usage statistics are off. The page edits the settings file given with `--config` in seven sections: Podcast, Hosts, Tone, Sources, Models, Publishing and Schedule. An eighth, Status, follows the latest episode.

The page never shows or edits the keys. Its Publishing section says only whether `OPENROUTER_API_KEY` and `TELEGRAM_BOT_TOKEN` are set.

## Save

**Save** validates the form and writes the settings file. It rewrites the whole file, so comments in it are lost. The sample and the build use the saved settings; the page says so while you have unsaved changes.

If you edit the settings file by hand while the page is open, reload the page before you save. Without the reload the page still holds the values from before your edit, and Save writes them back.

## Cover and music

**Browse…**, under Cover file and Music file, opens the file window of this computer and puts the chosen path into the field: a relative path for a file in the project folder, the full path for a file anywhere else. The page then shows the cover or plays the music, and marks a path that names no file. If the window cannot open, as on a system without Tk, type the path.

## Models and voices

**Text model** and **Voice model** are lists of models that each passed a short run with this program.

- The text list shows each model's level (Top, Mid or Budget) and its price per million tokens, "in" for the text the model reads and "out" for the text it writes. It also takes the id of any other OpenRouter model you type in.
- The voice list holds both kinds of speech model, "Both hosts in one request" and "Line by line", with a rough price for a minute of audio. Choosing a model also sets the voice mode.
- The prices come from OpenRouter's catalogue each time the page opens.

The hosts' voices sit right below the voice model, because each model family has its own voices. When you choose another voice model, the voices follow it: a voice the new model also has stays, and any other is replaced by a voice from the new model's list, of the podcast's language where the names carry one (`ru-RU-…`). Coming back to a model brings back the voices chosen for it, for as long as the page is open. The settings file keeps one voice per host for each voice mode.

The page marks a voice from the settings file that the model does not have, and says so when a model lists no voice for the podcast's language.

**Listen**, next to each voice, speaks the preview phrase in it. The first listen of a voice is a paid speech request of under a cent; repeats play from `cache/voices/` for free.

## Sample, build and publish

- **Sample fragment** makes a sample from the saved settings (about 10 cents) and plays it with the dialogue text.
- **Build episode now** runs the pre-flight check, asks you to confirm and starts `run` as a separate process. Closing the page does not stop it. Its output goes to `cache/last-run.log`.
- **Publish last built episode** does the same for `publish`. Its confirmation names the day and title of the latest episode, the one `publish` takes, so you can see when it is weeks old.

## Status

The Status section follows the latest episode by itself, whoever started the run: the page, the command line or the scheduled task. It redraws every two seconds while an episode is being built and every ten seconds otherwise.

It shows a progress bar, each step with what it has done and how long it took (news items collected, stories chosen, which segment is being written or voiced), and the last lines of the run log. Then it plays the episode, or the latest sample.

A build that has written nothing to its folder for two minutes says how long it has been quiet. After 31 minutes of silence, longer than a segment normally takes even with retries, the episode is shown as not finished: the run that was building it has most likely died.

## The schedule

On Windows, Save registers the weekly task when the schedule is on and you switched it on or changed its days, time, interval or the podcast id. Save removes the task when you switch the schedule off. If registration fails, the page saves the schedule as off and says why.

Only Save touches the task, and it compares the form with the file. If you edit `schedule` in the settings file by hand, Task Scheduler keeps the old task. To apply the edit, reload the page, switch "Build on a schedule" the other way and save, then switch it back and save again.

On Linux and macOS the section shows the cron line to add yourself. See [Publishing and scheduling](publishing.md#scheduling).
