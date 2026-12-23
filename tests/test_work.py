"""The work kept beside the events (``engine/work.mjs``, Node's own SQLite): vocal renders, what each lyrics part was
rendered with, mutes and sing requests, read with the events revision they were read at, and kept only while the events
are still at the revision a write was decided on."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
from pathlib import Path
from time import monotonic

import pytest

from bandroom import engine, host
from bandroom.core.events import EventStore
from bandroom.engine import keep_mutes, keep_render, render_evidence, render_samples, work_look, work_read
from bandroom.errors import BandroomError
from bandroom.workspace import Workspace

from .conftest import Session
from .support import work_file

SAMPLES = struct.pack("<4f", 0.0, 0.5, -0.5, 0.25)
# facts of what a part was rendered with, by name, as ``core.singing.known`` names them: the store keeps them as given
SINGER, TENOR, VOCODER = '["voice","singer","engine"]', '["voice","tenor","engine"]', '["vocoder","vocoder","models","vocoder"]'


def deadline() -> float:
    return monotonic() + 60


def render_row(made_from: str = "a" * 64, samples: bytes = SAMPLES) -> dict:
    """A whole part's render as ``core.singing.kept`` makes one (``samples``: its waveform)."""
    return {"lyrics": "lead", "track": 2, "input": made_from, "identity": "b" * 64, "rate": 44100, "hop": 2, "start": 3, "frames": 2,
            "sha256": hashlib.sha256(samples).hexdigest(), "provenance": {"engine": "test", "voice": "singer", "vocoder": "vocoder"},
            "known": {SINGER: '"test"', VOCODER: '"one"'}, "evidence": {"phrases": []}, "made": "2026-12-01T00:00:00.000Z"}


def changes(renders: int = 0, mutes: int = 0) -> dict[str, int]:
    """The newest row id of each table of the work, as a poll compares them: no sing request or step here."""
    return {"renders": renders, "mutes": mutes, "requests": 0, "steps": 0}


def test_a_render_and_a_mute_are_kept_only_at_the_revision_they_were_decided_on(song: Session) -> None:
    ws, store = song["ws"], song["store"]
    empty = work_read(ws, store, deadline())
    revision = store.state["revision"]
    assert (empty.revision, empty.renders, empty.mutes, empty.changes, empty.known) == (revision, (), {}, changes(), {})

    kept = keep_render(ws, store, deadline(), revision, render_row(), SAMPLES)
    assert kept == 1 and render_samples(ws, store, deadline(), [1]) == {1: (render_row()["sha256"], SAMPLES)}
    # one render per lyrics part: another (here of another input, fitted to another track) takes its place with an id of
    # its own, and the one it took the place of is read no more
    other = struct.pack("<4f", 0.25, 0.0, 0.0, 0.0)
    assert keep_render(ws, store, deadline(), revision, {**render_row("c" * 64, other), "track": 3, "known": {VOCODER: '"two"', TENOR: '"test"'}}, other) == 2
    read = work_read(ws, store, deadline())
    assert [(r["id"], r["lyrics"], r["track"], r["input"], r["frames"]) for r in read.renders] == [(2, "lead", 3, "c" * 64, 2)]
    # what it was made with is kept with the waveform, and only the row is read with the song
    assert not {"samples", "provenance", "evidence"} & set(read.renders[0]) and read.changes == changes(2)
    with work_file(ws) as conn:
        assert [json.loads(row["provenance"]) for row in conn.execute("SELECT provenance FROM renders")] == [render_row()["provenance"]]
    with pytest.raises(BandroomError) as replaced:
        render_samples(ws, store, deadline(), [1])
    assert replaced.value.code == "NO_SUCH_RENDER"
    # what the part was rendered with outlives the render it came with: the newest value of each fact
    assert read.known == {"lead": {SINGER: '"test"', VOCODER: '"two"', TENOR: '"test"'}}
    # a render's row and evidence grow with the part, past what a process argument holds: they go with the samples
    long = {**render_row(), "evidence": {"phrases": [{"pitch": [60.25] * 250_000}]}}
    assert keep_render(ws, store, deadline(), revision, long, SAMPLES) == 3
    assert render_evidence(ws, store, deadline(), 3) == long["evidence"]

    # the events moved on since it was decided: nothing is kept, and it says so
    assert keep_render(ws, store, deadline(), revision - 1, render_row("c" * 64), SAMPLES) is None
    assert keep_mutes(ws, store, deadline(), revision - 1, [{"kind": "track", "key": "2", "muted": True}]) is None
    assert work_look(ws, store, deadline()) == {"revision": revision, "changes": changes(3)}

    # mutes: all or none, the newest setting of each key
    assert keep_mutes(ws, store, deadline(), revision, [{"kind": "track", "key": "2", "muted": True}, {"kind": "lyrics", "key": "lead", "muted": True}]) == 2
    assert keep_mutes(ws, store, deadline(), revision, [{"kind": "track", "key": "2", "muted": False}]) == 3
    assert work_read(ws, store, deadline()).mutes == {("track", "2"): False, ("lyrics", "lead"): True}

    # fewer samples than the row names are not kept; a render not kept is not found
    with pytest.raises(BandroomError) as refused:
        keep_render(ws, store, deadline(), revision, render_row(), SAMPLES[:-4])
    assert refused.value.code == "ENGINE_FAILED"
    with pytest.raises(BandroomError) as missing:
        render_samples(ws, store, deadline(), [99])
    assert missing.value.code == "NO_SUCH_RENDER"
    assert work_read(ws, store, deadline()).changes == changes(3, 3)  # the refused render kept nothing

    # samples kept that are not the ones their row names are never given as that render
    with work_file(ws) as conn:
        conn.run("UPDATE renders SET sha256 = ? WHERE id = 3", ["0" * 64])
    with pytest.raises(BandroomError) as altered:
        render_samples(ws, store, deadline(), [3])
    assert altered.value.code == "ENGINE_FAILED"


def test_nothing_is_read_or_kept_for_a_folder_that_holds_another_project(song: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws, store = song["ws"], song["store"]
    revision = store.state["revision"]
    mute = [{"kind": "track", "key": "2", "muted": True}]
    # a write the work's store did not finish may have been kept: not told as refused, unless the store says nothing
    # was; a read that did not finish is a failure
    worked = host.Db.work
    for stopped, write_code in ((host.HostError("the work's store stopped"), "WORK_UNCONFIRMED"), (host.WorkExit(engine.WORK_NOT_WRITTEN, "not written"), "ENGINE_FAILED")):
        def failing(self, job, data=None, stopped=stopped):
            raise stopped

        monkeypatch.setattr(host.Db, "work", failing)
        for act, code in ((lambda: keep_mutes(ws, store, deadline(), revision, mute), write_code), (lambda: work_read(ws, store, deadline()), "ENGINE_FAILED")):
            with pytest.raises(BandroomError) as failed:
                act()
            assert failed.value.code == code
    monkeypatch.setattr(host.Db, "work", worked)

    # the folder holds another project now (a copy of this one swapped in while it was open): nothing is read from or
    # kept in that project's work for this one
    root = Path(str(ws.root))
    shutil.copytree(root, tmp_path / "copy")
    root.rename(tmp_path / "aside")
    (tmp_path / "copy").rename(root)
    for act in (lambda: work_read(ws, store, deadline()), lambda: keep_render(ws, store, deadline(), revision, render_row(), SAMPLES),
                lambda: keep_mutes(ws, store, deadline(), revision, mute)):
        with pytest.raises(BandroomError) as refused:
            act()
        assert refused.value.code == "PROJECT_REPLACED"
    there = EventStore.open(Workspace(root).found())
    kept_there = work_read(there.ws, there, deadline())
    assert (kept_there.renders, kept_there.mutes) == ((), {})
