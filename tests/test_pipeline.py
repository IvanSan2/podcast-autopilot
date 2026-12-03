import json
import logging
import os
import shutil
from datetime import date, datetime, timedelta, timezone

import pytest

from podcast_autopilot import audio, openrouter, pipeline, prompts, sources
from podcast_autopilot.episode import Episode, StepError, find_episode, latest_episode
from conftest import make_config
from test_script import answer
from test_sources import entry, rss_page

TODAY = date(2026, 12, 6)
YESTERDAY = date(2026, 12, 5)


def run(cfg, project_dir, *, today=TODAY, **kwargs):
    return pipeline.run_episode(cfg, project_dir, today=today, **kwargs)


def episode_of(project_dir, day):
    return find_episode(project_dir / "episodes", "demo", day)


def files_of(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_runs_steps_in_order_and_ends_built(cfg, tmp_path, preflight_ok, stub_steps):
    when = datetime(2026, 12, 6, 8, 0)
    ep = run(cfg, tmp_path, planned_for=when)
    assert pipeline.ORDER == ["collect", "select", "script", "voice", "mix", "publish"]
    assert stub_steps.calls == pipeline.ORDER
    assert ep.dir == tmp_path / "episodes" / "demo" / "2026-12-06"
    assert ep.state["status"] == "built" and ep.state["planned_for"] == when.isoformat()
    assert ep.state["done"] == pipeline.ORDER and ep.has("episode.mp3")
    assert "mix" in ep.path("run.log").read_text(encoding="utf-8")


def test_failure_stops_and_records(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["voice"] = StepError("speech quota exceeded")
    with pytest.raises(StepError, match="speech quota exceeded"):
        run(cfg, tmp_path)
    assert stub_steps.calls == ["collect", "select", "script", "voice"]
    ep = episode_of(tmp_path, TODAY)
    assert ep.state["status"] == "failed" and ep.state["failed_step"] == "voice"
    assert ep.state["error"] == "speech quota exceeded"
    assert ep.state["done"] == ["collect", "select", "script"]
    assert "speech quota exceeded" in ep.path("run.log").read_text(encoding="utf-8")
    assert logging.getLogger("podcast_autopilot").handlers == []


def test_unexpected_error_is_wrapped(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["select"] = KeyError("picks")
    with pytest.raises(StepError, match="KeyError"):
        run(cfg, tmp_path)
    assert stub_steps.calls == ["collect", "select"]
    state = episode_of(tmp_path, TODAY).state
    assert state["failed_step"] == "select" and "KeyError" in state["error"]


def test_rerun_same_day_resumes(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["voice"] = StepError("down")
    with pytest.raises(StepError):
        run(cfg, tmp_path)
    stub_steps.calls.clear()
    ep = run(cfg, tmp_path)
    assert stub_steps.calls == ["voice", "mix", "publish"]
    assert ep.state["status"] == "built" and ep.state["failed_step"] is None and ep.state["error"] is None


def test_older_unfinished_is_not_resumed(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["script"] = StepError("down")
    with pytest.raises(StepError):
        run(cfg, tmp_path, today=YESTERDAY)
    old = episode_of(tmp_path, YESTERDAY)
    before = files_of(old.dir)
    stub_steps.calls.clear()
    ep = run(cfg, tmp_path)
    assert ep.dir.name == "2026-12-06" and ep.state["status"] == "built"
    assert stub_steps.calls == pipeline.ORDER
    assert files_of(old.dir) == before and old.state["status"] == "failed"
    assert "--resume 2026-12-05" in ep.path("run.log").read_text(encoding="utf-8")


def test_resume_day_continues_old_episode(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["voice"] = StepError("down")
    with pytest.raises(StepError):
        run(cfg, tmp_path, today=YESTERDAY)
    stub_steps.calls.clear()
    ep = run(cfg, tmp_path, resume_day=YESTERDAY)
    assert ep.dir.name == "2026-12-05" and ep.state["status"] == "built"
    assert stub_steps.calls == ["voice", "mix", "publish"]
    assert episode_of(tmp_path, TODAY) is None
    with pytest.raises(StepError, match="2026-12-01"):
        run(cfg, tmp_path, resume_day=date(2026, 12, 1))


def test_redo_reruns_from_step(cfg, tmp_path, preflight_ok, stub_steps):
    run(cfg, tmp_path)
    stub_steps.calls.clear()
    ep = run(cfg, tmp_path, redo="script")
    assert stub_steps.calls == ["script", "voice", "mix", "publish"]
    assert ep.state["status"] == "built" and ep.state["done"] == pipeline.ORDER


def test_built_today_refuses_second_run(cfg, tmp_path, preflight_ok, stub_steps):
    run(cfg, tmp_path)
    stub_steps.calls.clear()
    with pytest.raises(StepError, match="already built"):
        run(cfg, tmp_path)
    assert stub_steps.calls == []
    assert episode_of(tmp_path, TODAY).state["status"] == "built"


def test_preflight_lists_all_problems(tmp_path, preflight_ok, monkeypatch):
    cfg = make_config(podcast={"music": "music.mp3", "cover": "cover.jpg"},
                      hosts=[{"name": "Ann", "voices": {"dialogue": "Nobody", "per_line": "jessica"}},
                             {"name": "Bob", "voices": {"dialogue": "Puck", "per_line": "liam"}}])
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "ffmpeg" else f"C:/tools/{name}.exe")
    found = pipeline.preflight(cfg, tmp_path, publish=True)
    assert len(found) == 4, found
    for word in ("ffmpeg", "Nobody", "music.mp3", "cover.jpg"):
        assert sum(word in p for p in found) == 1, (word, found)

    # without a key the voices cannot be listed: the key is reported instead
    monkeypatch.delenv("OPENROUTER_API_KEY")
    preflight_ok.calls.clear()
    found = pipeline.preflight(cfg, tmp_path, publish=True)
    assert len(found) == 4 and "OPENROUTER_API_KEY" in found[0], found
    assert preflight_ok.calls == []

    # relative media paths are read from the project folder
    (tmp_path / "music.mp3").write_bytes(b"x")
    (tmp_path / "cover.jpg").write_bytes(b"x")
    assert len(pipeline.preflight(cfg, tmp_path, publish=True)) == 2


def test_preflight_checks_voice_of_selected_mode_only(tmp_path, preflight_ok):
    hosts = [{"name": "Ann", "voices": {"dialogue": "Kore", "per_line": "ghost"}},
             {"name": "Bob", "voices": {"dialogue": "Puck", "per_line": "liam"}}]
    dialogue = make_config(hosts=hosts)
    assert pipeline.preflight(dialogue, tmp_path, publish=True) == []
    assert preflight_ok.calls == [dialogue.models.voice_dialogue]

    per_line = make_config(hosts=hosts, models={"voice_mode": "per_line"})
    preflight_ok.calls.clear()
    found = pipeline.preflight(per_line, tmp_path, publish=True)
    assert len(found) == 1 and "ghost" in found[0] and "Ann" in found[0], found
    assert preflight_ok.calls == [per_line.models.voice_per_line]


SHARED_VOICE = [{"name": "Ann", "voices": {"dialogue": "Kore", "per_line": "jessica"}},
                {"name": "Bob", "voices": {"dialogue": "Kore", "per_line": "jessica"}}]


def test_preflight_requires_different_dialogue_voices(tmp_path, preflight_ok, monkeypatch):
    cfg = make_config(hosts=SHARED_VOICE)
    found = pipeline.preflight(cfg, tmp_path, publish=True)
    assert len(found) == 1 and "'Kore'" in found[0] and "different" in found[0], found

    # the check needs no key and no listing of voices
    monkeypatch.delenv("OPENROUTER_API_KEY")
    preflight_ok.calls.clear()
    found = pipeline.preflight(cfg, tmp_path, publish=True)
    assert len(found) == 2 and "OPENROUTER_API_KEY" in found[0] and "'Kore'" in found[1], found
    assert preflight_ok.calls == []


def test_same_voice_is_fine_in_per_line_mode(tmp_path, preflight_ok):
    cfg = make_config(hosts=SHARED_VOICE, models={"voice_mode": "per_line"})
    assert pipeline.preflight(cfg, tmp_path, publish=True) == []


def test_preflight_refuses_segments_longer_than_one_speech_request(tmp_path, preflight_ok):
    # 30 minutes in 3 stories: 900 words a story, which the checks would let grow past 10 minutes of audio
    [problem] = pipeline.preflight(make_config(podcast={"target_minutes": 30, "news_count": 3}), tmp_path,
                                   publish=False)
    assert "900 words" in problem and "podcast.target_minutes (now 30)" in problem
    assert "podcast.news_count (now 3)" in problem
    # 60 minutes: the conclusion alone is too long, and more stories would not help
    [problem] = pipeline.preflight(make_config(podcast={"target_minutes": 60, "news_count": 12}), tmp_path,
                                   publish=False)
    assert "conclusion" in problem and "target_minutes" in problem and "news_count" not in problem
    assert pipeline.preflight(make_config(podcast={"target_minutes": 30, "news_count": 4}), tmp_path,
                              publish=False) == []  # 675 words a story


def test_preflight_reports_voices_that_cannot_be_listed(cfg, tmp_path, preflight_ok, monkeypatch):
    def down(model):
        raise openrouter.OpenRouterError(f"{model}: HTTP 503")

    monkeypatch.setattr(openrouter, "list_voices", down)
    found = pipeline.preflight(cfg, tmp_path, publish=True)
    assert len(found) == 1 and "HTTP 503" in found[0], found


def test_preflight_blocks_run_before_any_step(cfg, tmp_path, preflight_ok, stub_steps, fake_llm, fake_http,
                                              monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(openrouter, "speech", lambda *a, **k: pytest.fail("paid speech call"))
    with pytest.raises(StepError) as err:
        run(cfg, tmp_path)
    for word in ("OPENROUTER_API_KEY", "ffmpeg", "ffprobe"):
        assert word in str(err.value)
    with pytest.raises(StepError, match="OPENROUTER_API_KEY"):
        pipeline.run_sample(cfg, tmp_path)
    assert stub_steps.calls == [] and fake_llm.calls == [] and fake_http.calls == []
    assert [p.name for p in (tmp_path / "episodes" / "demo").iterdir()] == ["run.lock"]  # no episode, no sample


def sample_ready(fake_http, fake_llm, fake_speech):
    """Two sources configured; the first feed has an old, a newer and the newest story. Returns the config."""
    cfg = make_config(podcast={"target_minutes": 2},
                      sources={"rss": ["https://a.example/feed", "https://b.example/feed"], "telegram": ["chan"]})
    now = datetime.now(timezone.utc)
    fake_http.add("GET", "https://a.example/feed", content=rss_page([
        entry(1, now - timedelta(days=2), title="Old ferry", description="Ferry text"),
        entry(2, now - timedelta(hours=3), title="Harbour opens", description="Harbour text"),
        entry(3, now - timedelta(days=30), title="Ancient news"),
    ]))
    budget = prompts.words_budget(cfg)
    fake_llm.answers += [answer(budget["news"]), answer(budget["outro"])]
    fake_speech.seconds = 10.0
    return cfg


def test_sample(tmp_path, fake_llm, fake_speech, preflight_ok, fake_http):
    cfg = sample_ready(fake_http, fake_llm, fake_speech)
    path = pipeline.run_sample(cfg, tmp_path)
    folder = tmp_path / "episodes" / "demo" / "sample"
    assert path == folder / "sample.mp3"
    assert audio.duration(path) == pytest.approx(20.0, abs=0.5)
    assert len(fake_http.calls) == 1  # only the first source
    assert [c["system"] for c in fake_llm.calls] == [prompts.system_prompt(cfg, "news"),
                                                     prompts.system_prompt(cfg, "outro")]
    news_user, outro_user = (c["user"] for c in fake_llm.calls)
    assert "Harbour opens" in news_user and "Harbour text" in news_user and "Old ferry" not in news_user
    assert "<dialogue>" in outro_user
    assert len(fake_speech.calls) == 2
    script = json.loads((folder / "script.json").read_text(encoding="utf-8"))
    assert [s["kind"] for s in script["segments"]] == ["news", "outro"]
    assert script["segments"][0]["turns"] == answer(prompts.words_budget(cfg)["news"])["turns"]
    assert sorted(p.name for p in (tmp_path / "episodes" / "demo").iterdir()) == ["run.lock", "sample"]  # no episode


def test_sample_overwrites_previous_sample(tmp_path, fake_llm, fake_speech, preflight_ok, fake_http):
    folder = tmp_path / "episodes" / "demo" / "sample"
    folder.mkdir(parents=True)
    (folder / "sample.mp3").write_bytes(b"old junk")
    (folder / "00_news.mp3").write_bytes(b"a segment from the other voice mode")
    cfg = sample_ready(fake_http, fake_llm, fake_speech)
    path = pipeline.run_sample(cfg, tmp_path)
    assert audio.duration(path) == pytest.approx(20.0, abs=0.5)
    assert sorted(p.name for p in folder.iterdir()) == ["00_news.wav", "01_outro.wav", "sample.mp3", "script.json"]


def test_sample_takes_first_telegram_channel_without_rss(tmp_path, preflight_ok, fake_llm, monkeypatch):
    cfg = make_config(sources={"rss": [], "telegram": ["first", "second"]})
    asked = []
    monkeypatch.setattr(sources, "fetch_telegram", lambda channel, since: asked.append(channel) or [])
    with pytest.raises(StepError, match="no news"):
        pipeline.run_sample(cfg, tmp_path)
    assert asked == ["first"] and fake_llm.calls == []


def test_redo_of_half_published_episode_is_refused(cfg, tmp_path, preflight_ok, stub_steps):
    ep = run(cfg, tmp_path)
    ep.write_json("published.json", {"site": {"url": "u"}})
    before = files_of(ep.dir)
    stub_steps.calls.clear()
    with pytest.raises(StepError, match="already published"):
        run(cfg, tmp_path, redo="script")
    assert stub_steps.calls == [] and files_of(ep.dir) == {**before, "run.log": files_of(ep.dir)["run.log"]}


def test_already_built_hints_fit_the_case(cfg, tmp_path, preflight_ok, stub_steps):
    ep = run(cfg, tmp_path)  # publish ran with nothing to publish
    with pytest.raises(StepError, match="already built.*publish.*--redo") as err:
        run(cfg, tmp_path)
    ep.write_json("published.json", {"site": {"url": "u"}})
    with pytest.raises(StepError, match="already built") as err:
        run(cfg, tmp_path)
    assert "--redo" not in str(err.value) and "publish" in str(err.value)
    ep.mark_published()
    with pytest.raises(StepError, match="already built") as err:
        run(cfg, tmp_path)
    assert "--redo" not in str(err.value) and "already published" in str(err.value)


IN_PROGRESS = rf"another run is in progress for this podcast \(process {os.getpid()}\)"


def test_second_run_is_refused_while_the_lock_is_held(cfg, tmp_path, preflight_ok, stub_steps):
    lock = tmp_path / "episodes" / "demo" / "run.lock"
    with pipeline.run_lock(tmp_path, "demo"):
        held = lock.read_bytes()
        with pytest.raises(StepError, match=IN_PROGRESS):
            run(cfg, tmp_path)
        assert lock.read_bytes() == held  # the refused run changed no file
    assert stub_steps.calls == [] and preflight_ok.calls == []  # refused before the pre-flight check
    assert [p.name for p in lock.parent.iterdir()] == ["run.lock"]  # no episode folder


def test_lock_is_released_after_a_failed_run(cfg, tmp_path, preflight_ok, stub_steps):
    stub_steps.fail["voice"] = StepError("down")
    with pytest.raises(StepError, match="down"):
        run(cfg, tmp_path)
    with pipeline.run_lock(tmp_path, "demo"):
        pass
    stub_steps.calls.clear()
    assert run(cfg, tmp_path).state["status"] == "built"
    assert stub_steps.calls == ["voice", "mix", "publish"]


def test_publish_and_sample_take_the_same_lock(cfg, tmp_path, preflight_ok, stub_steps, fake_llm, fake_http):
    run(cfg, tmp_path, publish=False)
    stub_steps.calls.clear()
    preflight_ok.calls.clear()
    with pipeline.run_lock(tmp_path, "demo"):
        with pytest.raises(StepError, match=IN_PROGRESS):
            pipeline.publish_episode(cfg, tmp_path)
        with pytest.raises(StepError, match=IN_PROGRESS):
            pipeline.run_sample(cfg, tmp_path)
    assert stub_steps.calls == [] and preflight_ok.calls == [] and fake_llm.calls == [] and fake_http.calls == []
    assert not (tmp_path / "episodes" / "demo" / "sample").exists()


def test_lock_file_is_not_an_episode(tmp_path):
    root = tmp_path / "episodes"
    with pipeline.run_lock(tmp_path, "demo"):
        assert latest_episode(root, "demo") is None
        ep = Episode.create(root, "demo", TODAY)
        assert latest_episode(root, "demo").dir == ep.dir
