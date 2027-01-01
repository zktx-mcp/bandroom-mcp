"""Project-wide manual decisions through the same MCP calls used by both installations."""

import errno
from pathlib import Path

import pytest

from bandroom import host, manuals

from .conftest import error, new_project, opened, payload, tool


def preview(session, name):
    return payload(tool(session, "get_guide", {"manual": name}))


def decide(session, item, decision="adopt"):
    return tool(session, "update_manual", {"manual": item["manual"], "offer": item["offer"], "decision": decision})


def test_an_offer_belongs_to_the_project_and_the_compared_texts(song, monkeypatch):
    ws = song["ws"]
    root = Path(str(ws.root))
    name = "play-instruments"
    path = root / preview(song, name)["path"]
    original = path.read_text(encoding="utf-8")
    local = original + "\nMy own method.\n"
    path.write_text(local, encoding="utf-8")
    assert preview(song, name)["status"] == "local"

    # Simulate only the installed source changing. The project copy and record are real files.
    supply = manuals.guide_path("skills", name, "SKILL.md")
    installed = original + "\nAn additional instruction.\n"
    read = host.read_text
    monkeypatch.setattr(host, "read_text", lambda p, **kw: installed if p == supply else read(p, **kw))
    offered = preview(song, name)
    assert (offered["status"], offered["local"], offered["proposal"]) == ("available", "edited", installed)
    assert local not in str(offered)
    payload(decide(song, offered, "defer"))
    payload(tool(song, "create_work", {"file": "Next.bandroom"}))
    payload(tool(song, "open_work", {"file": "Next.bandroom"}))
    with opened(ws) as fresh:
        assert payload(tool(fresh, "get_guide"))["manuals"][name]["status"] == "deferred"
        assert path.read_text(encoding="utf-8") == local
        installed += "A different proposal.\n"
        assert error(decide(fresh, offered))["code"] == "MANUAL_CHANGED"
        different = preview(fresh, name)
        assert different["status"] == "available"
        path.unlink()
        assert error(decide(fresh, different))["code"] == "MANUAL_CHANGED" and not path.exists()
        missing = preview(fresh, name)
        assert missing["local"] == "deleted"
        payload(decide(fresh, missing, "defer"))
        before = payload(tool(fresh, "get_state", {"file": "Next.bandroom"}))
        payload(decide(fresh, missing))  # a refusal alone did not change either text
        assert path.read_text(encoding="utf-8") == installed
        assert preview(fresh, name)["status"] == "current"
        assert payload(tool(fresh, "get_state", {"file": "Next.bandroom"})) == before


def test_setup_preserves_existing_material_and_guide_updates_are_separate(tmp_path):
    root = tmp_path / "song"
    name = "balance-and-save"
    skill = root / "skills/system" / name / "SKILL.md"
    personal = root / "skills/user" / name / "SKILL.md"
    presets = root / "presets.json"
    for path in (skill, personal):
        path.parent.mkdir(parents=True)
        path.write_text(f"# {path.parent.parent.name}\n", encoding="utf-8")
    presets.write_bytes(b'{"mix":{"Quiet":{"mix":{"volume":42}}}}')
    saved = {p: p.read_bytes() for p in (personal, presets)}
    made = new_project(tmp_path)
    assert made.manual_warnings
    with opened(made.workspace) as session:
        entry = preview(session, name)
        assert entry["local"] == "untracked" and skill.read_bytes() == b"# system\n"
        guide = root / "AGENTS.md"
        supplied = guide.read_bytes()
        guide.write_bytes(supplied.replace(b"Bandroom project", b"Personal version"))
        old = preview(session, "project")
        assert old["local"] == "edited"
        payload(decide(session, entry))
        assert b"Personal version" in guide.read_bytes()
        assert skill.read_text(encoding="utf-8") == entry["proposal"]
        guide.write_bytes(b"Intro\r\n" + guide.read_bytes() + b"After\n")
        payload(decide(session, old))
        assert guide.read_bytes() == b"Intro\r\n" + supplied + b"After\n"
        assert all(path.read_bytes() == data for path, data in saved.items())


def test_after_the_text_was_installed_only_its_record_is_completed(empty, monkeypatch, caplog):
    ws = empty["ws"]
    name = "shape-vocals"
    path = Path(str(ws.system_skills)) / name / "SKILL.md"
    path.unlink()
    # A project without the last-supply facts, as in a project made without manuals.
    record = Path(str(ws.manuals_path))
    record.unlink()
    offer = preview(empty, name)
    rename = host.rename

    def refuse_record(source, target):
        if target == ws.manuals_path:
            raise PermissionError(errno.EACCES, "Permission denied", "private-path")
        rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(host, "rename", refuse_record)
        refused = error(decide(empty, offer))
    assert refused["code"] == "MANUAL_FAILED" and "recording" in refused["message"] and "Permission denied" in refused["message"]
    assert "private-path" in caplog.text and "private-path" not in str(refused)
    assert not record.exists() and path.read_text(encoding="utf-8") == offer["proposal"]
    installed = host.lstat(path)
    now = preview(empty, name)
    assert now["status"] == "matching"
    payload(decide(empty, now))
    assert preview(empty, name)["status"] == "current" and host.lstat(path) == installed


@pytest.mark.parametrize("entry", ["skills", "skills/system", "skills/system/play-instruments"])
def test_a_link_to_another_folder_is_never_used_for_manuals(tmp_path, entry):
    other = tmp_path / "elsewhere"
    other.mkdir()
    link = tmp_path / "song" / entry
    link.parent.mkdir(parents=True)
    link.symlink_to(other, target_is_directory=True)
    made = new_project(tmp_path)
    assert made.manual_warnings and link.is_symlink() and not list(other.iterdir())
    with opened(made.workspace) as session:
        listed = payload(tool(session, "get_guide"))
        assert listed["manuals"]["play-instruments"]["error"]["code"] == "MANUAL_FAILED"
        assert payload(tool(session, "join"))["song"]["title"] == "Test Song"


def test_an_unreadable_record_blocks_decisions_but_not_composing(empty):
    name = "play-instruments"
    path = Path(str(empty["ws"].system_skills)) / name / "SKILL.md"
    path.write_bytes(b"Local text")
    offered = preview(empty, name)
    record = Path(str(empty["ws"].manuals_path))
    record.write_bytes(b"{")
    guide = payload(tool(empty, "get_guide"))
    assert guide["manuals_unavailable"]["code"] == "MANUAL_FAILED" and guide["text"]
    assert error(decide(empty, offered))["code"] == "MANUAL_FAILED"
    assert path.read_bytes() == b"Local text" and record.read_bytes() == b"{"


def test_existing_project_can_adopt_a_missing_manual_without_opening_a_work(empty):
    ws = empty["ws"]
    path = Path(str(ws.system_skills)) / "manage-presets" / "SKILL.md"
    path.unlink()
    Path(str(ws.manuals_path)).unlink()
    Path(str(ws.works_dir / "song.bandroom")).unlink()
    assert error(tool(empty, "join"))["code"] == "NO_WORK"
    assert error(tool(empty, "get_guide", {"manual": "../user/my-mix"}))["code"] == "BAD_ARGUMENT"
    offered = preview(empty, "manage-presets")
    assert offered["status"] == "available" and offered["local"] == "missing"
    assert error(decide(empty, offered, "yes"))["code"] == "BAD_ARGUMENT" and not path.exists()
    payload(decide(empty, offered))
    assert path.read_text(encoding="utf-8") == offered["proposal"]
    assert not Path(str(ws.dot / "active.json")).exists() and not list(Path(str(ws.works_dir)).iterdir())
