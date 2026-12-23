"""Letting an AI listen: the person's listening permission, and the common audio output the tool ``listen`` gives in its
answer only, with nothing of it kept. The engine's part is left out here (``silence``): the output the song processor
makes, and an engine failure, are checked where the engine runs (``tests/waiting/listening.py``, whose helpers these
tests share)."""

from __future__ import annotations

import errno
import json
import os
import shutil
from pathlib import Path

import pytest

from bandroom import listening
from bandroom.workspace import Workspace, write_json

from .authority_support import ask, request, start
from .conftest import opened, tool
from .waiting.listening import allow, given, listening_files, refused, refused_in_studio, shown


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def silence(monkeypatch, frames, then=None):
    """The engine's part left out: ``frames`` frames of silence, made after ``then`` if any."""

    async def made(ws, played, start, end, deadline, *, sung=(), mute=None):
        if then:
            then()
        return frames, bytes(8 * frames), []

    monkeypatch.setattr(listening, "common_audio", made)


def not_made(monkeypatch, why):
    """The engine's part must not be asked for: a call fails the test."""
    monkeypatch.setattr(listening, "common_audio", lambda *args, **kwargs: pytest.fail(why))


def test_without_the_persons_permission_nothing_is_made_or_given(project, empty, tmp_path, monkeypatch):
    ws = empty["ws"]
    start(empty, 1)
    # a new project starts with it on, and says so; the person turns it off before anything is asked
    assert project.listening == listening.STARTS_ON and shown(empty) is True
    assert allow(empty, False) == {"allowed": False}
    not_made(monkeypatch, "made without permission")
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_NOT_ALLOWED")
    assert allow(empty) == {"allowed": True} and shown(empty) is True
    copy = tmp_path / "copy"
    shutil.copytree(str(ws.root), copy)
    with opened(Workspace(copy).found()) as other:
        assert listening.status(other["ws"], other["store"])["allowed"] is False  # a copied folder does not inherit it
        other["store"].latest_revision()  # the copy's song read, as a page showing it has it
        other_page = other["store"].shown  # a page still showing the copied project's song at this address
    assert allow(empty, False) == {"allowed": False} and shown(empty) is False
    refused_in_studio(empty, {"allowed": "yes"}, "BAD_ARGUMENT")
    refused_in_studio(empty, {"allowed": True, "project": other_page}, "PROJECT_REPLACED")
    assert shown(empty) is False

    # kept, but its file cannot be looked up: not told as a setting either way, and nothing is given
    allow(empty)
    folder = _file(ws.dot) / "listening"
    mode = folder.stat().st_mode
    folder.chmod(0o600)  # no search permission in the folder
    try:
        assert shown(empty) is None
        refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_FAILED")
    finally:
        folder.chmod(mode)
    assert shown(empty) is True

    # kept, but not read back after the person's change: an error, not a setting
    read = listening.read_json

    def failing(path):
        if path.name == "permission.json":
            raise OSError(errno.EIO, "Input/output error")
        return read(path)

    monkeypatch.setattr(listening, "read_json", failing)
    refused_in_studio(empty, {"allowed": True}, "LISTENING_FAILED")
    assert shown(empty) is None
    monkeypatch.setattr(listening, "read_json", read)
    assert shown(empty) is True

    # not of the shape Bandroom keeps: not read as off either
    kept_bytes = (folder / "permission.json").read_bytes()
    write_json(folder / "permission.json", {"allowed": True})
    assert shown(empty) is None
    (folder / "permission.json").write_bytes(kept_bytes)

    # linked to another place, outside the project or onto another of its files: nothing is read or written through it
    dot = _file(ws.dot)
    outside = tmp_path / "outside"
    shutil.move(dot / "listening", outside)
    os.symlink(outside, dot / "listening")
    assert shown(empty) is None
    refused_in_studio(empty, {"allowed": True}, "LISTENING_LINKED")
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_LINKED")
    assert sorted(path.name for path in outside.iterdir()) == ["permission.json"]
    (dot / "listening").unlink()
    (dot / "listening").mkdir()
    marker = _file(ws.root) / "marker.txt"
    marker.write_bytes(b"marker")
    os.symlink(marker, dot / "listening" / "permission.json")
    refused_in_studio(empty, {"allowed": True}, "LISTENING_LINKED")
    assert marker.read_bytes() == b"marker"


def test_a_folder_that_holds_another_project_now_is_not_listened_for(empty, tmp_path, monkeypatch):
    """Projects swapped while this one's song stayed open: the permission of the folder's project now is not taken
    for the one whose song is read."""
    ws = empty["ws"]
    start(empty, 1)
    copy = tmp_path / "copy"
    shutil.copytree(str(ws.root), copy)
    with opened(Workspace(copy).found()) as other:
        other["store"].latest_revision()  # the copy's song read: the page shows its project and work
        assert listening.set_allowed(other["ws"], other["store"], True, other["store"].shown) == {"allowed": True}
    ask(empty, "set_song_info", title="Only in the original")  # a revision the copy does not have, seen by the main agent
    root, dot, cache = _file(ws.root), _file(ws.dot), _file(ws.cache_dir)
    root.rename(tmp_path / "aside")
    copy.rename(root)
    seen = (cache / "seen.json").read_bytes()
    not_made(monkeypatch, "made for another project")
    refused(tool(empty, "listen", {"bars": "1"}), "PROJECT_REPLACED")
    refused_in_studio(empty, {"allowed": False}, "PROJECT_REPLACED")
    status, answer, _ = request(empty, "status")  # the page's status names nothing of the folder's project now
    assert (status, json.loads(answer)["error"]["code"]) == (400, "PROJECT_REPLACED")
    assert sorted(path.name for path in (dot / "listening").iterdir()) == ["permission.json"]
    assert (cache / "seen.json").read_bytes() == seen  # nor is the original's revision taken as seen there


def test_a_permission_withdrawn_while_the_audio_is_made_gives_nothing(empty, monkeypatch):
    start(empty, 1)
    allow(empty)
    # a folder that takes no change: the person's change is not kept, and that is what is said; listening writes
    # nothing there, so the audio is still given
    folder = _file(empty["ws"].dot) / "listening"
    mode = folder.stat().st_mode
    folder.chmod(0o555)
    silence(monkeypatch, 4)
    try:
        given(tool(empty, "listen", {"bars": "1"}))
        refused_in_studio(empty, {"allowed": False}, "LISTENING_FAILED")
        assert shown(empty) is True
    finally:
        folder.chmod(mode)
    page = empty["store"].shown
    silence(monkeypatch, 4, then=lambda: listening.set_allowed(empty["ws"], empty["store"], False, page))
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_NOT_ALLOWED")
    assert listening_files(empty) == ["permission.json"]


def test_an_output_is_given_in_its_answer_only(empty, monkeypatch):
    """Each answer carries its own audio and the work it was made from; nothing of it is kept, and the studio serves
    no list or replay of outputs."""
    start(empty, 1)
    allow(empty)
    silence(monkeypatch, 4)
    first, data = given(tool(empty, "listen", {"bars": "1"}))
    second, same = given(tool(empty, "listen", {"bars": "1"}))
    assert same == data and first["work"] == second["work"] == empty["store"].shown["work"]
    assert listening_files(empty) == ["permission.json"]
    for path in ("listening", "listening/output?output_id=1"):
        status, answer, _ = request(empty, path)
        assert (status, json.loads(answer)["error"]["code"]) == (404, "NOT_FOUND")
