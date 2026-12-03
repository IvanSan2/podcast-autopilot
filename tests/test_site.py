import json
import shutil
import subprocess
from datetime import date

import pytest
from defusedxml import ElementTree as DET

from podcast_autopilot import site
from podcast_autopilot.episode import Episode

from conftest import git, make_config

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def site_cfg(tmp_path, *, cover=True, owner_email="", profanity="none", language="en", **podcast):
    data = {"id": "demo", "title": "Demo Podcast", "language": language, "about": "internal instruction", **podcast}
    if cover:
        (tmp_path / "cover.jpg").write_bytes(b"jpeg")
        data["cover"] = "cover.jpg"
    return make_config(
        podcast=data, tone={"profanity": profanity},
        publish={"site": {"enabled": True, "repo_path": "showcase", "base_url": "https://example.test/pod",
                          "owner_email": owner_email, "category": "News"}})


def entry(day, title="Title", **kw):
    return {"day": day, "title": title, "description": "About it", "file": f"episodes/{day}.mp3",
            "bytes": 1234, "seconds": 61.7, "published": "Sun, 06 Dec 2026 08:00:00 +0000",
            "guid": f"https://example.test/pod/episodes/{day}.mp3", **kw}


def channel(cfg, episodes):
    return DET.fromstring(site.build_feed(cfg, episodes)).find("channel")


def built_episode(tmp_path, day=date(2026, 12, 6), title="Hello"):
    ep = Episode.create(tmp_path / "episodes", "demo", day)
    ep.write_json("meta.json", {"title": title, "description": "d", "seconds": 90.5, "bytes": 5})
    ep.write_bytes("episode.mp3", b"audio")
    return ep


def pushed_list(remote) -> list[dict]:
    return json.loads(git("show", "HEAD:episodes.json", cwd=remote))


def fail_pushes(remote):
    """Make the remote unreachable; returns the function that puts it back."""
    gone = remote.with_name("gone.git")
    remote.rename(gone)
    return lambda: gone.rename(remote)


def test_add_episode(tmp_path):
    repo = tmp_path / "repo"
    mp3 = tmp_path / "in.mp3"
    mp3.write_bytes(b"audio")
    assert site.add_episode(repo, entry("2026-12-06"), mp3) is True
    assert (repo / "episodes" / "2026-12-06.mp3").read_bytes() == b"audio"
    assert site.add_episode(repo, entry("2026-12-06"), mp3) is False
    assert [e["day"] for e in json.loads((repo / "episodes.json").read_text("utf-8"))] == ["2026-12-06"]


def test_feed_tags(tmp_path):
    cfg = site_cfg(tmp_path)
    ch = channel(cfg, [entry("2026-12-06")])
    assert ch.findtext("title") == "Demo Podcast"
    assert ch.findtext("link") == "https://example.test/pod/"
    assert ch.findtext("language") == "en"
    assert ch.findtext("description") == "internal instruction"
    assert ch.find(ITUNES + "image").get("href") == "https://example.test/pod/cover.jpg"
    assert ch.find(ITUNES + "category").get("text") == "News"
    assert ch.findtext(ITUNES + "explicit") == "false"
    assert ch.findtext(ITUNES + "author") == "Demo Podcast"
    item = ch.find("item")
    enc = item.find("enclosure")
    assert enc.get("url") == "https://example.test/pod/episodes/2026-12-06.mp3"
    assert enc.get("length") == "1234" and enc.get("type") == "audio/mpeg"
    guid = item.find("guid")
    assert guid.text == "https://example.test/pod/episodes/2026-12-06.mp3" and guid.get("isPermaLink") == "false"
    assert item.findtext("pubDate") == "Sun, 06 Dec 2026 08:00:00 +0000"
    assert item.findtext(ITUNES + "duration") == "61"


def test_public_description_wins_over_about(tmp_path):
    cfg = site_cfg(tmp_path, description="Public words")
    assert channel(cfg, []).findtext("description") == "Public words"
    assert "Public words" in site.build_index(cfg, [])


def test_no_cover_no_image_tag(tmp_path):
    assert channel(site_cfg(tmp_path, cover=False), []).find(ITUNES + "image") is None


def test_owner_email_only_when_set(tmp_path):
    ch = channel(site_cfg(tmp_path, owner_email="me@example.test"), [])
    assert ch.find(ITUNES + "owner").findtext(ITUNES + "email") == "me@example.test"
    assert channel(site_cfg(tmp_path), []).find(ITUNES + "owner") is None


@pytest.mark.parametrize("profanity, expected", [("none", "false"), ("mild", "true"), ("allowed", "true")])
def test_explicit_follows_profanity(tmp_path, profanity, expected):
    assert channel(site_cfg(tmp_path, profanity=profanity), []).findtext(ITUNES + "explicit") == expected


def test_newest_first(tmp_path):
    cfg = site_cfg(tmp_path)
    eps = [entry("2026-11-29", "Old"), entry("2026-12-06", "New")]
    assert [i.findtext("title") for i in channel(cfg, eps).findall("item")] == ["New", "Old"]
    html = site.build_index(cfg, eps)
    assert html.index("New") < html.index("Old")


def test_special_characters_survive(tmp_path):
    cfg = site_cfg(tmp_path)
    title = 'Tom & "Jerry" <b>\U0001F417'
    eps = [entry("2026-12-06", title, description="a < b & c")]
    assert channel(cfg, eps).find("item").findtext("title") == title
    html = site.build_index(cfg, eps)
    assert "&amp;" in html and "<b>" not in html


def test_index_has_player_per_episode(tmp_path):
    cfg = site_cfg(tmp_path)
    html = site.build_index(cfg, [entry("2026-12-06"), entry("2026-11-29")])
    assert html.count("<audio") == 2
    assert 'href="feed.xml"' in html and "https://example.test/pod/episodes/2026-12-06.mp3" in html
    assert 'lang="en"' in html and "dir=" not in html


def test_index_is_rtl_for_hebrew(tmp_path):
    assert 'dir="rtl"' in site.build_index(site_cfg(tmp_path, language="he"), [])


def test_push_commits_and_pushes(showcase):
    clone, remote = showcase
    (clone / "new.txt").write_text("hi")
    site.push(clone, "Episode x")
    assert git("log", "-1", "--format=%s", cwd=remote).strip() == "Episode x"
    assert git("log", "-1", "--format=%an", cwd=remote).strip() == "Test"
    site.push(clone, "nothing changed")  # no error, no empty commit
    assert git("rev-list", "--count", "HEAD", cwd=remote).strip() == "2"


def test_push_never_prompts(monkeypatch, tmp_path):
    seen = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw["env"]))
        return subprocess.CompletedProcess(cmd, 0, str(tmp_path) if "rev-parse" in cmd else "", "")

    monkeypatch.setattr(site.subprocess, "run", fake_run)
    site.push(tmp_path, "m")
    assert seen and all(env["GIT_TERMINAL_PROMPT"] == "0" for _, env in seen)
    assert all(not any(a.startswith(("user.", "--author")) or a == "-c" for a in cmd) for cmd, _ in seen)


def test_git_runs_without_a_window(monkeypatch, tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(site.subprocess, "run", run)
    site._git(tmp_path, "status")
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)  # pythonw has no console to share


def test_push_dry_run_changes_nothing(showcase):
    clone, remote = showcase
    (clone / "new.txt").write_text("hi")
    before = git("rev-parse", "HEAD", cwd=clone)
    site.push(clone, "m", dry_run=True)
    assert git("rev-parse", "HEAD", cwd=clone) == before
    assert git("rev-parse", "HEAD", cwd=remote) == before
    assert "new.txt" in git("status", "--porcelain", cwd=clone)


def test_push_failure_is_site_error(showcase, tmp_path):
    clone, remote = showcase
    remote.rename(tmp_path / "gone.git")
    with pytest.raises(site.SiteError):
        site.push(clone, "m")


def test_credentials_are_removed_from_errors():
    assert "secret" not in site._clean("fatal: unable to access 'https://bob:secret@github.com/x.git/'")


def test_publish_writes_everything(tmp_path, showcase):
    _, remote = showcase
    cfg = site_cfg(tmp_path)
    url = site.publish(cfg, built_episode(tmp_path), tmp_path)
    assert url == "https://example.test/pod/episodes/2026-12-06.mp3"
    repo = tmp_path / "showcase"
    for name in ("feed.xml", "index.html", "episodes.json", ".nojekyll", "cover.jpg", "episodes/2026-12-06.mp3"):
        assert (repo / name).exists(), name
    assert git("log", "-1", "--format=%s", cwd=remote).strip() == "Episode 2026-12-06: Hello"


def test_publish_twice_adds_once(tmp_path, showcase):
    cfg = site_cfg(tmp_path)
    ep = built_episode(tmp_path)
    site.publish(cfg, ep, tmp_path)
    site.publish(cfg, ep, tmp_path)
    assert len(json.loads((tmp_path / "showcase" / "episodes.json").read_text("utf-8"))) == 1


def test_unpushed_earlier_episode_does_not_go_out_with_a_later_one(tmp_path, showcase):
    clone, remote = showcase
    cfg = site_cfg(tmp_path)
    restore = fail_pushes(remote)
    with pytest.raises(site.SiteError):
        site.publish(cfg, built_episode(tmp_path, date(2026, 11, 29), "Old one"), tmp_path)
    restore()
    site.publish(cfg, built_episode(tmp_path), tmp_path)
    assert [e["day"] for e in pushed_list(remote)] == ["2026-12-06"]
    assert "Old one" not in git("show", "HEAD:feed.xml", cwd=remote)
    assert "2026-11-29" not in git("log", "--all", "--name-only", "--format=", cwd=remote)  # nor in the history
    assert not (clone / "episodes" / "2026-11-29.mp3").exists()


def test_rebuilt_episode_replaces_its_unpushed_attempt(tmp_path, showcase):
    clone, remote = showcase
    cfg = site_cfg(tmp_path)
    ep = built_episode(tmp_path)
    restore = fail_pushes(remote)
    with pytest.raises(site.SiteError):
        site.publish(cfg, ep, tmp_path)
    restore()
    listed = json.loads((clone / "episodes.json").read_text("utf-8"))
    listed[0]["published"] = stamp = "Sun, 06 Dec 2026 08:00:00 +0000"  # the stamp of the failed attempt
    (clone / "episodes.json").write_text(json.dumps(listed), encoding="utf-8")
    ep.write_json("meta.json", {"title": "Rebuilt", "description": "d", "seconds": 91.0, "bytes": 9})
    ep.write_bytes("episode.mp3", b"new audio")  # as after run --redo
    site.publish(cfg, ep, tmp_path)
    [entry_] = pushed_list(remote)
    assert (entry_["title"], entry_["bytes"], entry_["published"]) == ("Rebuilt", 9, stamp)
    assert git("show", "HEAD:episodes/2026-12-06.mp3", cwd=remote) == "new audio"
    assert "Rebuilt" in git("show", "HEAD:feed.xml", cwd=remote)


def upstream_change(tmp_path, remote):
    """A commit made elsewhere, such as the CNAME file GitHub adds for a custom domain."""
    other = tmp_path / "other"
    git("clone", str(remote), str(other), cwd=tmp_path)
    (other / "CNAME").write_text("pod.example.test")
    git("add", "-A", cwd=other)
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "domain", cwd=other)
    git("push", cwd=other)


def test_publish_refuses_a_clone_behind_its_upstream(tmp_path, showcase):
    clone, remote = showcase
    upstream_change(tmp_path, remote)
    git("fetch", cwd=clone)  # known to the clone, not merged into it
    with pytest.raises(site.SiteError, match="behind its upstream branch.*git pull"):
        site.publish(site_cfg(tmp_path), built_episode(tmp_path), tmp_path)
    assert sorted(p.name for p in clone.iterdir()) == [".git", "README"]  # nothing written
    assert git("show", "HEAD:CNAME", cwd=remote) == "pod.example.test"


def test_publish_goes_on_after_the_pull_it_asks_for(tmp_path, showcase):
    clone, remote = showcase
    cfg, ep = site_cfg(tmp_path), built_episode(tmp_path)
    restore = fail_pushes(remote)
    with pytest.raises(site.SiteError):
        site.publish(cfg, ep, tmp_path)  # leaves a commit that is not pushed
    restore()
    upstream_change(tmp_path, remote)
    git("fetch", cwd=clone)  # ahead and behind at once: a plain pull may refuse to choose how to join them
    with pytest.raises(site.SiteError, match="git pull --no-rebase"):
        site.publish(cfg, ep, tmp_path)
    git("pull", "--no-rebase", "--no-edit", cwd=clone)
    site.publish(cfg, ep, tmp_path)
    assert git("show", "HEAD:CNAME", cwd=remote) == "pod.example.test"
    assert [e["day"] for e in pushed_list(remote)] == ["2026-12-06"]


@pytest.mark.parametrize("stale", ["../outside.mp3", "<absolute>", "README", "episodes/sub"])
def test_unpushed_entry_removes_only_its_own_audio(tmp_path, showcase, stale):
    clone, remote = showcase
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"not ours")
    (clone / "episodes" / "sub").mkdir(parents=True)
    listed = entry("2026-11-29", file=str(outside) if stale == "<absolute>" else stale)  # as after a hand edit
    (clone / "episodes.json").write_text(json.dumps([listed]), encoding="utf-8")
    site.publish(site_cfg(tmp_path), built_episode(tmp_path), tmp_path)
    assert outside.exists() and (clone / "README").exists()
    assert [e["day"] for e in pushed_list(remote)] == ["2026-12-06"]


def test_unpushed_entry_cannot_remove_a_published_episode(tmp_path, showcase):
    clone, remote = showcase
    cfg = site_cfg(tmp_path)
    site.publish(cfg, built_episode(tmp_path, date(2026, 11, 29)), tmp_path)
    listed = json.loads((clone / "episodes.json").read_text("utf-8"))
    listed.append(entry("2026-11-30", file="episodes/2026-11-29.mp3"))  # a hand edit that names another day's audio
    (clone / "episodes.json").write_text(json.dumps(listed), encoding="utf-8")
    site.publish(cfg, built_episode(tmp_path), tmp_path)
    assert git("show", "HEAD:episodes/2026-11-29.mp3", cwd=remote) == "audio"
    assert [e["day"] for e in pushed_list(remote)] == ["2026-11-29", "2026-12-06"]


def test_publish_needs_an_upstream_branch(tmp_path, showcase):
    clone, _ = showcase
    git("branch", "--unset-upstream", cwd=clone)
    with pytest.raises(site.SiteError, match="no upstream branch.*git push -u origin"):
        site.publish(site_cfg(tmp_path), built_episode(tmp_path), tmp_path)
    assert sorted(p.name for p in clone.iterdir()) == [".git", "README"]  # nothing written


def test_publish_needs_a_local_author(tmp_path, showcase):
    clone, _ = showcase
    git("config", "user.name", "Name Never Printed", cwd=clone)
    git("config", "--unset", "user.email", cwd=clone)
    with pytest.raises(site.SiteError) as err:
        site.publish(site_cfg(tmp_path), built_episode(tmp_path), tmp_path)
    assert "git config user.name" in str(err.value) and "git config user.email" in str(err.value)
    assert "Never Printed" not in str(err.value)
    assert sorted(p.name for p in clone.iterdir()) == [".git", "README"]


def test_publish_refuses_the_code_repository(tmp_path, showcase):
    clone, _ = showcase
    project = clone / "project"  # the settings file inside the showcase, as if it were the code repository
    project.mkdir()
    cfg = make_config(publish={"site": {"enabled": True, "repo_path": "..", "base_url": "https://example.test/"}})
    with pytest.raises(site.SiteError, match="code repository"):
        site.publish(cfg, built_episode(project), project)
    assert not (clone / "episodes.json").exists()


def _failing_git(monkeypatch, stderr):
    monkeypatch.setattr(site.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", stderr))


def test_credentials_are_removed_before_truncating(monkeypatch, tmp_path):
    # the last 500 characters start inside the URL, so a late scrub would no longer see "://"
    _failing_git(monkeypatch, "A" * 1000 + "https://bob:secret@host/x.git " + "B" * 480)
    with pytest.raises(site.SiteError) as err:
        site._git(tmp_path, "push")
    assert "secret" not in str(err.value) and "bob" not in str(err.value)


def test_credentials_with_at_sign_leave_no_tail():
    cleaned = site._clean("fatal: https://user:p@ss@host/x.git failed")
    assert "p@ss" not in cleaned and "ss@" not in cleaned and "host/x.git" in cleaned


def test_publish_refuses_a_missing_showcase(tmp_path):
    cfg = site_cfg(tmp_path)
    with pytest.raises(site.SiteError, match="showcase"):
        site.publish(cfg, built_episode(tmp_path), tmp_path)
    assert not (tmp_path / "showcase").exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_push_refuses_a_folder_inside_another_repository(tmp_path, dry_run):
    outer = tmp_path / "outer"
    outer.mkdir()
    git("init", cwd=outer)
    git("config", "user.name", "Test", cwd=outer)
    git("config", "user.email", "test@example.invalid", cwd=outer)
    (outer / "a.txt").write_text("a")
    git("add", "-A", cwd=outer)
    git("commit", "-m", "first", cwd=outer)
    sub = outer / "showcase"
    sub.mkdir()
    (sub / "feed.xml").write_text("x")
    with pytest.raises(site.SiteError, match="showcase"):
        site.push(sub, "m", dry_run=dry_run)
    assert git("rev-list", "--count", "HEAD", cwd=outer).strip() == "1"
    assert git("diff", "--cached", "--name-only", cwd=outer).strip() == ""


@pytest.mark.parametrize("text", ["not json", '{"a": 1}', '[{"title": "x"}]', "[1]"])
def test_invalid_episodes_json_is_site_error(tmp_path, text):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "episodes.json").write_text(text, encoding="utf-8")
    mp3 = tmp_path / "in.mp3"
    mp3.write_bytes(b"a")
    with pytest.raises(site.SiteError, match="episodes.json is not valid"):
        site.add_episode(repo, entry("2026-12-06"), mp3)
    assert (repo / "episodes.json").read_text(encoding="utf-8") == text
