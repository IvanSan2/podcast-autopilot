import os
from datetime import date, datetime

import pytest

from podcast_autopilot import episode as episode_module
from podcast_autopilot.episode import Episode, StepError, find_episode, latest_episode


def test_create(tmp_path):
    ep = Episode.create(tmp_path, "city-news", date(2026, 12, 6))
    assert ep.dir == tmp_path / "city-news" / "2026-12-06" and ep.state["status"] == "building"
    assert ep.state["day"] == "2026-12-06" and ep.state["planned_for"] is None
    assert Episode(ep.dir).state == ep.state


def test_create_stores_planned_for_and_refuses_existing(tmp_path):
    when = datetime(2026, 12, 6, 8, 0)
    ep = Episode.create(tmp_path, "p", date(2026, 12, 6), when)
    assert ep.state["planned_for"] == when.isoformat()
    with pytest.raises(StepError):
        Episode.create(tmp_path, "p", date(2026, 12, 6))


def test_json_roundtrip_unicode(ep):
    ep.write_json("items.json", {"t": "Хайфа"})
    assert ep.read_json("items.json") == {"t": "Хайфа"}
    assert "Хайфа" in ep.path("items.json").read_text(encoding="utf-8")


def test_atomic_write(ep, monkeypatch):
    ep.write_json("items.json", {"v": 1})

    def boom(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(episode_module.os, "replace", boom)
    with pytest.raises(OSError):
        ep.write_json("items.json", {"v": 2})
    with pytest.raises(OSError):
        ep.write_bytes("episode.mp3", b"x")
    assert ep.read_json("items.json") == {"v": 1}
    assert not ep.has("episode.mp3")
    assert sorted(p.name for p in ep.dir.iterdir()) == ["items.json", "state.json"]


def test_has_ignores_temp_files(ep):
    (ep.dir / ".items.json.tmp").write_text("{}")
    assert not ep.has("items.json")


def test_status_transitions(ep):
    ep.mark_failed("voice", "boom")
    assert ep.state["status"] == "failed" and ep.state["failed_step"] == "voice"
    assert ep.state["error"] == "boom"
    ep.mark_building()
    assert ep.state["status"] == "building" and ep.state["failed_step"] is None
    assert ep.state["error"] is None
    ep.mark_built()
    assert ep.state["status"] == "built"
    ep.mark_published()
    assert ep.state["status"] == "published"


def _fill(ep):
    for name in ("items.json", "selected.json", "script.json", "meta.json", "episode.mp3", "published.json"):
        ep.write_bytes(name, b"{}")
    for d in ("script", "audio"):
        ep.path(d).mkdir()
        (ep.path(d) / "x").write_bytes(b"1")


def test_invalidate_from_script(ep):
    _fill(ep)
    ep.mark_failed("mix", "x")
    ep.invalidate_from("script")
    for name in ("script", "script.json", "meta.json", "audio", "episode.mp3"):
        assert not ep.has(name)
    assert ep.has("items.json") and ep.has("selected.json")
    assert ep.state["status"] == "building"


def test_invalidate_from_collect_removes_all_but_published(ep):
    _fill(ep)
    ep.invalidate_from("collect")
    assert not ep.has("items.json") and not ep.has("selected.json")
    assert ep.has("published.json")


def test_invalidate_never_touches_published(ep):
    _fill(ep)
    ep.mark_failed("mix", "x")
    for step in ("collect", "select", "script", "voice", "mix"):
        ep.invalidate_from(step)
        assert ep.has("published.json")
    ep.mark_published()
    with pytest.raises(StepError):
        ep.invalidate_from("script")
    assert ep.has("published.json")


def test_step_done_is_recorded(ep):
    assert not ep.step_done("collect")
    ep.mark_step_done("collect")
    ep.mark_step_done("collect")
    ep.mark_failed("select", "boom")
    ep.mark_building()
    assert ep.step_done("collect") and not ep.step_done("select")
    assert Episode(ep.dir).state["done"] == ["collect"]


def test_invalidate_forgets_the_step_and_later_ones(ep):
    for step in ("collect", "select", "script", "voice", "mix"):
        ep.mark_step_done(step)
    ep.invalidate_from("script")
    assert ep.state["done"] == ["collect", "select"]


def test_invalidate_rejects_unknown_step(ep):
    for bad in ("publish", "nope"):
        with pytest.raises(ValueError):
            ep.invalidate_from(bad)


def test_find_and_latest(tmp_path):
    assert find_episode(tmp_path, "p", date(2026, 12, 6)) is None
    assert latest_episode(tmp_path, "p") is None
    Episode.create(tmp_path, "p", date(2026, 12, 6))
    Episode.create(tmp_path, "p", date(2026, 12, 20))
    Episode.create(tmp_path, "p", date(2026, 12, 13))
    (tmp_path / "p" / "sample").mkdir()
    (tmp_path / "p" / "skipped.json").write_text("{}")
    (tmp_path / "p" / "2027-01-01").write_text("a file, not an episode")
    assert find_episode(tmp_path, "p", date(2026, 12, 13)).dir.name == "2026-12-13"
    assert find_episode(tmp_path, "p", date(2026, 12, 7)) is None
    assert latest_episode(tmp_path, "p").dir.name == "2026-12-20"


def test_publish_error_keeps_status(ep):
    ep.mark_built()
    ep.set_publish_error("down")
    assert ep.state["status"] == "built" and ep.state["failed_step"] == "publish" and ep.state["error"] == "down"
    ep.set_publish_error(None)
    assert ep.state["failed_step"] is None and ep.state["error"] is None


def test_invalidate_refuses_when_something_was_published(ep):
    ep.write_bytes("episode.mp3", b"x")
    ep.mark_built()
    ep.write_json("published.json", {})
    ep.invalidate_from("script")  # nothing recorded: allowed
    ep.write_bytes("episode.mp3", b"x")
    ep.mark_built()
    ep.write_json("published.json", {"site": {"url": "u"}})
    before = ep.state
    with pytest.raises(StepError, match="already published"):
        ep.invalidate_from("script")
    assert ep.state == before and ep.has("episode.mp3")


def test_write_waits_for_a_reader_to_let_go(ep, monkeypatch):
    """On Windows a file that someone has open for reading cannot be replaced; the status page reads often."""
    real, waits, refusals = os.replace, [], [PermissionError("in use"), PermissionError("in use")]

    def replace(src, dst):
        if refusals:
            raise refusals.pop()
        real(src, dst)

    monkeypatch.setattr(episode_module.os, "replace", replace)
    monkeypatch.setattr(episode_module.time, "sleep", waits.append)
    ep.write_json("selected.json", [1, 2])
    assert ep.read_json("selected.json") == [1, 2] and len(waits) == 2


def test_write_gives_up_on_a_file_that_stays_locked(ep, monkeypatch):
    ep.write_json("selected.json", ["old"])

    def replace(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr(episode_module.os, "replace", replace)
    monkeypatch.setattr(episode_module.time, "sleep", lambda seconds: None)
    with pytest.raises(PermissionError):
        ep.write_json("selected.json", ["new"])
    assert ep.read_json("selected.json") == ["old"]
    assert [p.name for p in ep.dir.iterdir() if p.name.startswith(".")] == []  # no temporary file left
