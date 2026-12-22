"""The work kept beside the events (``engine/work.mjs``, Node's own SQLite): sung lines and mutes, read with the events
revision they were read at, and kept only while the events are still at the revision a write was decided on."""

from __future__ import annotations

import hashlib
import sqlite3
import struct
import subprocess
from time import monotonic

import pytest

from bandroom import engine
from bandroom.engine import keep_mutes, keep_render, render_samples, work_look, work_read
from bandroom.errors import BandroomError

from .conftest import Session

SAMPLES = struct.pack("<4f", 0.0, 0.5, -0.5, 0.25)


def deadline() -> float:
    return monotonic() + 60


def line(revision_input: str = "a" * 64, samples: bytes = SAMPLES) -> dict:
    return {"lyrics": "lead", "track": 2, "input": revision_input, "identity": "b" * 64, "rate": 44100, "hop": 2, "start": 3, "frames": 2,
            "sha256": hashlib.sha256(samples).hexdigest(), "provenance": {"engine": "test", "voice": "singer", "vocoder": "vocoder"},
            "made": "2026-12-01T00:00:00.000Z"}


def test_a_line_and_a_mute_are_kept_only_at_the_revision_they_were_decided_on(song: Session) -> None:
    ws, store = song["ws"], song["store"]
    empty = work_read(ws, store, deadline())
    revision = store.state["revision"]
    assert (empty.revision, empty.renders, empty.mutes, empty.changes) == (revision, (), {}, {"renders": 0, "mutes": 0})

    kept = keep_render(ws, store, deadline(), revision, line(), SAMPLES)
    assert kept == 1 and render_samples(ws, store, deadline(), [1]) == {1: SAMPLES}
    again = keep_render(ws, store, deadline(), revision, line(), SAMPLES)  # the same input again: a new row, the newest
    assert again == 2
    # the same input fitted to another track (a refit undone finds either): both are read, each the newest of its key
    assert keep_render(ws, store, deadline(), revision, {**line(), "track": 3}, SAMPLES) == 3
    read = work_read(ws, store, deadline())
    assert [(r["id"], r["lyrics"], r["track"], r["input"], r["frames"]) for r in read.renders] == [(2, "lead", 2, "a" * 64, 2), (3, "lead", 3, "a" * 64, 2)]
    assert "samples" not in read.renders[0] and read.renders[0]["provenance"] == line()["provenance"] and read.changes == {"renders": 3, "mutes": 0}

    # the events moved on since it was decided: nothing is kept, and it says so
    assert keep_render(ws, store, deadline(), revision - 1, line("c" * 64), SAMPLES) is None
    assert keep_mutes(ws, store, deadline(), revision - 1, [{"kind": "track", "key": "2", "muted": True}]) is None
    assert work_look(ws, store, deadline()) == {"revision": revision, "changes": {"renders": 3, "mutes": 0}}

    # mutes: all or none, the newest setting of each key
    assert keep_mutes(ws, store, deadline(), revision, [{"kind": "track", "key": "2", "muted": True}, {"kind": "lyrics", "key": "lead", "muted": True}]) == 2
    assert keep_mutes(ws, store, deadline(), revision, [{"kind": "track", "key": "2", "muted": False}]) == 3
    assert work_read(ws, store, deadline()).mutes == {("track", "2"): False, ("lyrics", "lead"): True}

    # samples that are not the ones the row names are not kept; a line not kept is not found
    with pytest.raises(BandroomError) as refused:
        keep_render(ws, store, deadline(), revision, line(), SAMPLES[:-4] + struct.pack("<f", 1.0))
    assert refused.value.code == "ENGINE_FAILED"
    with pytest.raises(BandroomError) as missing:
        render_samples(ws, store, deadline(), [99])
    assert missing.value.code == "NO_SUCH_RENDER"
    assert work_read(ws, store, deadline()).changes == {"renders": 3, "mutes": 3}  # the refused line kept nothing

    # rows are kept as made
    with sqlite3.connect(ws.db_path) as conn:
        for statement in ("UPDATE renders SET lyrics = 'x'", "DELETE FROM renders", "UPDATE mutes SET muted = 1", "DELETE FROM mutes"):
            with pytest.raises(sqlite3.DatabaseError):
                conn.execute(statement)


def test_nothing_is_read_or_kept_for_a_folder_that_holds_another_project(song: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    ws, store = song["ws"], song["store"]
    # a write that did not finish may have been kept: not told as refused; a read that did not finish is a failure
    launch = engine.subprocess.run

    def out_of_time(command, *args, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(engine.subprocess, "run", out_of_time)
    for act, code in ((lambda: keep_mutes(ws, store, deadline(), store.state["revision"], [{"kind": "track", "key": "2", "muted": True}]), "WORK_UNCONFIRMED"),
                      (lambda: work_read(ws, store, deadline()), "ENGINE_FAILED")):
        with pytest.raises(BandroomError) as failed:
            act()
        assert failed.value.code == code
    monkeypatch.setattr(engine.subprocess, "run", launch)

    opened, store.log_file = store.log_file, (0, 0)  # the folder's log is not the one this store has open
    try:
        for act in (lambda: work_read(ws, store, deadline()), lambda: keep_render(ws, store, deadline(), store.state["revision"], line(), SAMPLES)):
            with pytest.raises(BandroomError) as refused:
                act()
            assert refused.value.code == "PROJECT_REPLACED"
    finally:
        store.log_file = opened
    assert work_read(ws, store, deadline()).renders == ()
