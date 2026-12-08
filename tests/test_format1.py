"""Logs recorded in format 1 replay to the same song and the same MIDI bytes.

`golden/format1_events.json` holds every event type and every field format 1
records, as the rows are stored. It is a fixed record of that format: if a
change to the code makes these rows replay differently, songs people already
made would change. Refresh the expected outputs only after an intended change,
with ``BANDROOM_UPDATE_GOLDEN=1 pytest tests/test_format1.py``, and inspect the diff.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from bandroom.core import history, replay
from bandroom.core.fold import fold
from bandroom.core.events import EventStore
from bandroom.core.state import EVENT_TYPES, state_hash
from bandroom.export.smf import export_bytes

from .conftest import GOLDEN

ROWS = json.loads((GOLDEN / "format1_events.json").read_text(encoding="utf-8"))
# Logs recorded later, each fixed in the same way: event types added after format1's snapshot.
LATER = {"song": json.loads((GOLDEN / "song_events.json").read_text(encoding="utf-8"))}
FORMAT1_TYPES = {"project_created", "palette_added", "skeleton_set", "tempo_set", "effects_set", "track_created", "track_updated", "clips_written", "reverted"}


def stored(tmp_path: Path, checkpoint_every: int = 0, rows: list | None = None) -> EventStore:
    """A project database holding the rows exactly as recorded, written without going through today's rules."""
    path = tmp_path / "format1.db"
    EventStore.open(path).close()  # creates the schema
    store = EventStore.open(path, checkpoint_every=checkpoint_every)
    store.conn.execute("BEGIN IMMEDIATE")
    for row in ROWS if rows is None else rows:
        store.conn.execute(
            "INSERT INTO events (seq, ts, actor, type, target, payload, v) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["seq"], row["ts"], row["actor"], row["type"], row["target"], json.dumps(row["payload"], ensure_ascii=False), row["v"]),
        )
    store.conn.execute("COMMIT")
    store.close()
    return EventStore.open(path, checkpoint_every=checkpoint_every)


def expect(name: str, data: bytes) -> None:
    golden = GOLDEN / name
    if os.environ.get("BANDROOM_UPDATE_GOLDEN") == "1":
        golden.write_bytes(data)
    assert data == golden.read_bytes(), f"{name} changed; a song recorded in format 1 would now differ"


def test_the_log_covers_the_whole_format() -> None:
    assert {row["type"] for row in ROWS} == FORMAT1_TYPES
    later = {row["type"] for rows in LATER.values() for row in rows}
    assert FORMAT1_TYPES | later == set(EVENT_TYPES)  # every event type is in some golden log
    assert {row["v"] for row in ROWS} == {1}
    assert {row["actor"] for row in ROWS} == {"system", "human", "ai.main"}
    assert {row["payload"].get("kind") for row in ROWS if row["type"] == "reverted"} == {None, "undo", "redo"}

    def keys(type_: str) -> set[str]:
        return set().union(*(row["payload"] for row in ROWS if row["type"] == type_))

    assert keys("project_created") == {"title", "key", "bpm", "time_sig", "template"}
    assert keys("palette_added") == {"item_id", "kind", "version", "body", "note"}
    assert {row["payload"]["kind"] for row in ROWS if row["type"] == "palette_added"} >= {"performer", "instrument", "groove", "motif"}
    assert keys("skeleton_set") == {"sections", "harmony", "tempo_map", "copies"}
    assert keys("tempo_set") == {"tempo_map"}
    assert keys("track_created") == {"track_id", "instrument", "persona", "owner", "mix", "bend_range"}
    assert keys("track_updated") == {"track_id", "instrument", "persona", "mix", "bend_range"}
    assert keys("clips_written") == {"track", "clips"}
    assert keys("reverted") == {"to_seq", "kind"}
    tempos = [change for row in ROWS if row["type"] in ("skeleton_set", "tempo_set") for change in row["payload"]["tempo_map"]]
    assert set().union(*tempos) == {"bar", "beat", "bpm", "ramp"}
    clips = [entry for row in ROWS if row["type"] == "clips_written" for entry in row["payload"]["clips"]]
    assert set().union(*clips) == {"clip", "compiled_hash", "compiler"}
    assert set().union(*(entry["clip"] for entry in clips)) == {"section", "kind", "notes", "controls", "bend", "pressure"}
    notes = [note for entry in clips for note in entry["clip"]["notes"]]
    assert set().union(*notes) == {"at", "pitch", "dur", "vel", "off_vel", "lyric"}
    curves = [curve for entry in clips for curve in entry["clip"].get("controls", [])]
    assert {curve.get("shape", "linear") for curve in curves} == {"linear", "step", "smooth"}
    assert any(isinstance(curve["control"], int) for curve in curves) and any(isinstance(curve["control"], str) for curve in curves)
    effects = [row["payload"] for row in ROWS if row["type"] == "effects_set"]
    assert any(e.get("reverb") is None and "reverb" in e for e in effects)  # a whole effect back to its default
    assert any(None in (e.get("reverb") or {}).values() for e in effects)  # one setting back to its default


def test_it_replays_to_the_same_song_and_the_same_midi(tmp_path: Path) -> None:
    store = stored(tmp_path)
    try:
        state = store.state
        expect("format1_state.json", (json.dumps(state, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8"))
        expect("format1.mid", export_bytes(state).data)
        # Every step on the way too: later events overwrite earlier ones, so the end alone would not show a change in how one is applied.
        steps = [[seq, state_hash(store.state_at(seq))] for seq in range(1, len(ROWS) + 1)]
        expect("format1_steps.json", (json.dumps(steps) + "\n").encode("utf-8"))
    finally:
        store.close()


@pytest.mark.parametrize("every", [1, 3, 7])
def test_every_point_replays_the_same_with_and_without_checkpoints(tmp_path: Path, every: int) -> None:
    store = stored(tmp_path, checkpoint_every=0)
    try:
        for seq in range(1, len(ROWS) + 1):  # write checkpoints as a long-lived project would have them
            if seq % every == 0:
                replay.save_checkpoint(store.conn, replay.replay(store.conn, upto=seq, use_checkpoints=False))
        for seq in range(1, len(ROWS) + 1):
            with_cp = replay.replay(store.conn, upto=seq)
            without = replay.replay(store.conn, upto=seq, use_checkpoints=False)
            assert state_hash(with_cp) == state_hash(without), seq
    finally:
        store.close()


def test_its_history_reads_back(tmp_path: Path) -> None:
    store = stored(tmp_path)
    try:
        listed = history.history(store, 0)
        assert len(listed["changes"]) == len(ROWS) and listed["created_at_seq"] == 2
        assert {row["seq"] for row in listed["changes"] if row.get("in_effect") is False}  # some changes were undone
        assert history.status(store)["seq"] == len(ROWS)
    finally:
        store.close()


def test_the_rows_alone_fold_to_the_same_states_without_a_database() -> None:
    rows = [(row["seq"], row["actor"], row["type"], row["payload"]) for row in ROWS]
    steps = json.loads((GOLDEN / "format1_steps.json").read_text(encoding="utf-8"))
    assert [[seq, state_hash(fold(rows, upto=seq))] for seq in range(1, len(rows) + 1)] == steps
    assert export_bytes(fold(rows)).data == (GOLDEN / "format1.mid").read_bytes()


@pytest.mark.parametrize("name", sorted(LATER))
def test_later_logs_replay_to_the_same_song_and_midi(tmp_path: Path, name: str) -> None:
    rows = LATER[name]
    store = stored(tmp_path, rows=rows)
    try:
        expect(f"{name}.mid", export_bytes(store.state).data)
        steps = [[seq, state_hash(store.state_at(seq))] for seq in range(1, len(rows) + 1)]
        expect(f"{name}_steps.json", (json.dumps(steps) + "\n").encode("utf-8"))
        folded = fold([(r["seq"], r["actor"], r["type"], r["payload"]) for r in rows])
        assert state_hash(folded) == store.state_hash()
    finally:
        store.close()
