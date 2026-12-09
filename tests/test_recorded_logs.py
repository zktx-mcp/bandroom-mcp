"""Recorded event logs replay to the same song and the same MIDI bytes.

Each `golden/<name>_events.json` holds event rows exactly as a project
database stores them: `full_song` uses every event type except `song_info_set`,
`time_sig_key` uses `song_info_set` (title, key, time signature and their changes
mid-song), and `note_tails` holds notes that ring past their section, same-pitch
notes that overlap, and a tempo change between beats; `track_changes` renames,
locks, unlocks and deletes tracks; `tags` writes tags and memos around a
copied section, a renamed track and an undo; `sounds` chooses a variation by
bank, drum kits, a second drum track and instruments that change mid-song. If a change to the code
makes these rows replay differently, songs people already made would change. Refresh the expected outputs only after an
intended change, with ``BANDROOM_UPDATE_GOLDEN=1 pytest tests/test_recorded_logs.py``,
and inspect the diff.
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

LOGS = {name: json.loads((GOLDEN / f"{name}_events.json").read_text(encoding="utf-8")) for name in ("full_song", "note_tails", "sounds", "tags", "time_sig_key", "track_changes")}
ROWS = LOGS["full_song"]
FULL_SONG_TYPES = {"project_created", "library_added", "structure_set", "tempo_set", "effects_set", "track_created", "track_updated", "clips_written", "reverted"}


def stored(tmp_path: Path, checkpoint_every: int = 0, rows: list | None = None) -> EventStore:
    """A project database holding the rows exactly as recorded, inserted directly so no write rule touches them."""
    path = tmp_path / "recorded.db"
    EventStore.open(path).close()  # creates the schema
    store = EventStore.open(path, checkpoint_every=checkpoint_every)
    store.conn.execute("BEGIN IMMEDIATE")
    for row in ROWS if rows is None else rows:
        store.conn.execute(
            "INSERT INTO events (revision, ts, author, type, target, payload, v) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["revision"], row["ts"], row["author"], row["type"], row["target"], json.dumps(row["payload"], ensure_ascii=False), row["v"]),
        )
    store.conn.execute("COMMIT")
    store.close()
    return EventStore.open(path, checkpoint_every=checkpoint_every)


def expect(name: str, data: bytes) -> None:
    golden = GOLDEN / name
    if os.environ.get("BANDROOM_UPDATE_GOLDEN") == "1":
        golden.write_bytes(data)
    assert data == golden.read_bytes(), f"{name} changed; a song recorded this way would replay differently"


def test_the_logs_cover_every_event_type_and_the_full_song_log_its_fields() -> None:
    assert {row["type"] for row in ROWS} == FULL_SONG_TYPES
    assert {row["type"] for rows in LOGS.values() for row in rows} == set(EVENT_TYPES)
    assert {row["v"] for row in ROWS} == {1}
    assert {row["author"] for row in ROWS} == {"system", "human", "ai.main"}
    assert {row["payload"].get("step") for row in ROWS if row["type"] == "reverted"} == {None, "undo", "redo"}

    def keys(type_: str) -> set[str]:
        return set().union(*(row["payload"] for row in ROWS if row["type"] == type_))

    assert keys("project_created") == {"title", "key", "bpm", "time_sig", "template"}
    assert keys("library_added") == {"item_id", "kind", "version", "body", "description"}
    assert {row["payload"]["kind"] for row in ROWS if row["type"] == "library_added"} >= {"agent", "instrument", "groove", "motif"}
    assert keys("structure_set") == {"sections", "chords", "tempo_map", "copy_of"}
    assert keys("tempo_set") == {"tempo_map"}
    assert keys("track_created") == {"track", "instrument", "style", "owner", "mix", "bend_range"}
    assert keys("track_updated") == {"track", "instrument", "style", "mix", "bend_range"}
    assert keys("clips_written") == {"track", "clips"}
    assert keys("reverted") == {"to_revision", "step"}
    tempos = [change for row in ROWS if row["type"] in ("structure_set", "tempo_set") for change in row["payload"]["tempo_map"]]
    assert set().union(*tempos) == {"bar", "beat", "bpm", "ramp"}
    clips = [entry for row in ROWS if row["type"] == "clips_written" for entry in row["payload"]["clips"]]
    assert set().union(*clips) == {"clip", "compiled_hash", "compiler"}
    assert set().union(*(entry["clip"] for entry in clips)) == {"section", "kind", "notes", "controllers", "bend", "pressure"}
    notes = [note for entry in clips for note in entry["clip"]["notes"]]
    assert set().union(*notes) == {"position", "pitch", "duration", "velocity", "release_velocity", "lyric"}
    automation = [curve for entry in clips for curve in entry["clip"].get("controllers", [])]
    assert {curve.get("shape", "linear") for curve in automation} == {"linear", "step", "smooth"}
    assert any(isinstance(curve["controller"], int) for curve in automation) and any(isinstance(curve["controller"], str) for curve in automation)
    effects = [row["payload"] for row in ROWS if row["type"] == "effects_set"]
    assert any(e.get("reverb") is None and "reverb" in e for e in effects)  # a whole effect back to its default
    assert any(None in (e.get("reverb") or {}).values() for e in effects)  # one setting back to its default


def test_the_full_song_log_replays_to_the_same_state_and_midi(tmp_path: Path) -> None:
    store = stored(tmp_path)
    try:
        state = store.state
        expect("full_song_state.json", (json.dumps(state, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8"))
        expect("full_song.mid", export_bytes(state).data)
        # Every step on the way too: later events overwrite earlier ones, so the end alone would not show a change in how one is applied.
        steps = [[revision, state_hash(store.state_at(revision))] for revision in range(1, len(ROWS) + 1)]
        expect("full_song_steps.json", (json.dumps(steps) + "\n").encode("utf-8"))
    finally:
        store.close()


@pytest.mark.parametrize("every", [1, 3, 7])
def test_every_point_replays_the_same_with_and_without_checkpoints(tmp_path: Path, every: int) -> None:
    store = stored(tmp_path, checkpoint_every=0)
    try:
        for revision in range(1, len(ROWS) + 1):  # write checkpoints as a long-lived project would have them
            if revision % every == 0:
                replay.save_checkpoint(store.conn, replay.replay(store.conn, upto=revision, use_checkpoints=False))
        for revision in range(1, len(ROWS) + 1):
            with_cp = replay.replay(store.conn, upto=revision)
            without = replay.replay(store.conn, upto=revision, use_checkpoints=False)
            assert state_hash(with_cp) == state_hash(without), revision
    finally:
        store.close()


def test_its_history_reads_back(tmp_path: Path) -> None:
    store = stored(tmp_path)
    try:
        listed = history.history(store, 0)
        assert len(listed["changes"]) == len(ROWS) and listed["created_at_revision"] == 2
        assert {row["revision"] for row in listed["changes"] if row.get("in_effect") is False}  # some changes were undone
        assert history.status(store)["revision"] == len(ROWS)
    finally:
        store.close()


def test_the_rows_alone_fold_to_the_same_states_without_a_database() -> None:
    rows = [(row["revision"], row["author"], row["type"], row["payload"]) for row in ROWS]
    steps = json.loads((GOLDEN / "full_song_steps.json").read_text(encoding="utf-8"))
    assert [[revision, state_hash(fold(rows, upto=revision))] for revision in range(1, len(rows) + 1)] == steps
    assert export_bytes(fold(rows)).data == (GOLDEN / "full_song.mid").read_bytes()


@pytest.mark.parametrize("name", sorted(LOGS))
def test_each_log_replays_to_the_same_song_and_midi(tmp_path: Path, name: str) -> None:
    rows = LOGS[name]
    store = stored(tmp_path, rows=rows)
    try:
        expect(f"{name}.mid", export_bytes(store.state).data)
        steps = [[revision, state_hash(store.state_at(revision))] for revision in range(1, len(rows) + 1)]
        expect(f"{name}_steps.json", (json.dumps(steps) + "\n").encode("utf-8"))
        folded = fold([(r["revision"], r["author"], r["type"], r["payload"]) for r in rows])
        assert state_hash(folded) == store.state_hash()
    finally:
        store.close()


def test_the_note_tails_log_holds_what_it_is_for() -> None:
    rows = LOGS["note_tails"]
    tempo = [change for row in rows if row["type"] == "structure_set" for change in row["payload"]["tempo_map"]]
    assert any(change.get("tick") for change in tempo)  # a tempo change between beats
    clips = {entry["clip"]["section"]: entry["clip"] for row in rows if row["type"] == "clips_written" for entry in row["payload"]["clips"]}
    a = clips["A"]["notes"]
    assert [n["pitch"] for n in a[:2]] == ["C4", "C4"]  # the second C4 starts while the first still sounds
    assert a[2]["position"] == "2:3:0" and a[2]["duration"] > 960  # rings past the end of the 2-bar section


def test_the_track_changes_log_holds_what_it_is_for() -> None:
    rows = LOGS["track_changes"]
    updates = [row["payload"] for row in rows if row["type"] == "track_updated"]
    assert {"new_name"} <= set().union(*updates) and {"owner"} <= set().union(*updates)
    assert [row["author"] for row in rows if row["type"] == "track_updated" and "owner" in row["payload"]] == ["human"] * 3
    assert [row["payload"] for row in rows if row["type"] == "track_deleted"] == [{"track": "Pad"}]
