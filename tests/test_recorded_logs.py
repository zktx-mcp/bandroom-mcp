"""Recorded logs: inputs recorded through the write rules give the same rows, the same song and the same MIDI.

Each `golden/<name>_input.json` holds the changes sent to be recorded, with their authors and times; together the
logs use every event type. Recording a log gives `<name>_events.json` (the rows as a project database stores
them), `<name>_state.json` (the song after the last row), `<name>_steps.json` (a hash of the song after each row)
and `<name>.mid`. `basic` is a short song; `full_song` builds one with structure, tracks, clips, tempo, effects
and reverts; `time_sig_key` changes the title, key, time signature and their changes mid-song, with a new time
signature and a moved section that change written notes; `song_meta` sets the song's other information;
`note_tails` holds notes that ring past their section, same-pitch notes that overlap, and a tempo change between
beats; `track_changes` renames, locks, unlocks and deletes tracks; `tags` writes and moves tags and memos around
a renamed section, a renamed track and an undo; `sounds` chooses a variation by bank, drum kits, a second drum
track and instruments that change mid-song; `channel` tunes tracks, sends mode messages, gives an instrument by
its numbers and writes key pressure, NRPN values and a shape per point.

A failure lists every file that changed and what changed in it. After an intended change, write the expected
files again with ``BANDROOM_UPDATE_GOLDEN=1 pytest tests/test_recorded_logs.py`` and inspect the diff.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from bandroom.core import history
from bandroom.core.events import EventStore
from bandroom.core.fold import fold
from bandroom.core.state import EVENT_TYPES, state_hash
from bandroom.dsl.compile_notes import NOTE_FIELDS
from bandroom.export.smf import export_bytes
from bandroom.midi.compare import compare
from bandroom.midi.read import read_midi

from .conftest import GOLDEN, record

NAMES = sorted(path.name.removesuffix("_input.json") for path in GOLDEN.glob("*_input.json"))
FULL_SONG_TYPES = {"project_created", "library_added", "structure_set", "tempo_set", "effects_set", "track_created", "track_updated", "clips_written", "reverted"}
SHOWN = 10  # differences listed per file


def expected_rows(name: str) -> list[dict[str, Any]]:
    """The rows a log is expected to record (what the test of each log compares against)."""
    return json.loads((GOLDEN / f"{name}_events.json").read_text(encoding="utf-8"))


def recorded(tmp_path: Path, name: str) -> EventStore:
    store = EventStore.open(tmp_path / f"{name}.db")
    record(store, name)
    return store


def rows_of(store: EventStore) -> list[dict[str, Any]]:
    return [asdict(row) for row in store.events()]


def rows_text(rows: list[dict[str, Any]]) -> str:
    return "[\n" + ",\n".join("  " + json.dumps(row, ensure_ascii=False, sort_keys=True) for row in rows) + "\n]\n"


def value_differences(expected: Any, actual: Any, where: str = "") -> list[str]:
    """Where two JSON values differ, as paths into them."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        return [line for key in sorted(set(expected) | set(actual), key=str) for line in value_differences(expected.get(key, "<absent>"), actual.get(key, "<absent>"), f"{where}.{key}")]
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [line for i, (e, a) in enumerate(zip(expected, actual)) for line in value_differences(e, a, f"{where}[{i}]")]
    return [] if expected == actual else [f"{where or '.'}: expected {json.dumps(expected, ensure_ascii=False)}, got {json.dumps(actual, ensure_ascii=False)}"]


def midi_differences(expected: bytes, actual: bytes) -> list[str]:
    meaning = [str(d) for d in compare(read_midi(expected), read_midi(actual))]
    return meaning or ["the same events, laid out in other bytes"]


def changed(file: str, actual: bytes, differences: Callable[[bytes], list[str]]) -> list[str]:
    """What changed in one expected file, or nothing; with BANDROOM_UPDATE_GOLDEN=1, writes it instead."""
    path = GOLDEN / file
    if os.environ.get("BANDROOM_UPDATE_GOLDEN") == "1":
        path.write_bytes(actual)
        return []
    expected = path.read_bytes()
    if actual == expected:
        return []
    found = differences(expected)
    return [f"{file}:", *(f"  {line}" for line in found[:SHOWN]), *([f"  ... and {len(found) - SHOWN} more"] if len(found) > SHOWN else [])]


def json_changes(actual: Any) -> Callable[[bytes], list[str]]:
    return lambda expected: value_differences(json.loads(expected), actual)


@pytest.mark.parametrize("name", NAMES)
def test_each_log_records_and_replays_the_same(tmp_path: Path, name: str) -> None:
    store = recorded(tmp_path, name)
    try:
        rows = rows_of(store)
        steps = [[revision, state_hash(store.state_at(revision))] for revision in range(1, len(rows) + 1)]
        problems = [
            *changed(f"{name}_events.json", rows_text(rows).encode("utf-8"), json_changes(rows)),
            *changed(f"{name}_state.json", (json.dumps(store.state, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8"), json_changes(store.state)),
            *changed(f"{name}_steps.json", (json.dumps(steps) + "\n").encode("utf-8"), json_changes(steps)),
            *changed(f"{name}.mid", export_bytes(store.state).data, lambda expected: midi_differences(expected, export_bytes(store.state).data)),
        ]
        folded = fold([(row["revision"], row["author"], row["type"], row["payload"]) for row in rows])
        if state_hash(folded) != store.state_hash():
            problems.append("the rows alone fold to another song than the database replays")
    finally:
        store.close()
    assert not problems, f"{name} records or replays differently:\n" + "\n".join(problems)


def test_the_logs_cover_every_event_type_and_the_full_song_log_its_fields() -> None:
    ROWS = expected_rows("full_song")
    assert {row["type"] for row in ROWS} == FULL_SONG_TYPES
    assert {row["type"] for rows in map(expected_rows, NAMES) for row in rows} == set(EVENT_TYPES)
    assert {row["author"] for row in ROWS} == {"system", "human", "ai.main"}
    assert {row["payload"].get("step") for row in ROWS if row["type"] == "reverted"} == {None, "undo", "redo"}

    def keys(type_: str) -> set[str]:
        return set().union(*(row["payload"] for row in ROWS if row["type"] == type_))

    assert keys("project_created") == {"title", "key", "bpm", "time_sig", "template"}
    assert keys("library_added") == {"item_id", "kind", "version", "body", "description"}
    assert {row["payload"]["kind"] for row in ROWS if row["type"] == "library_added"} >= {"agent", "instrument", "groove", "motif"}
    assert keys("structure_set") == {"sections", "chords", "tempo_map", "copy_of"}
    assert keys("tempo_set") == {"tempo_map"}
    assert keys("track_created") == {"track", "instrument", "library", "style", "owner", "mix", "bend_range"}
    assert keys("track_updated") == {"track", "instrument", "library", "style", "mix", "bend_range"}
    assert keys("clips_written") == {"track", "clips"}
    assert keys("reverted") == {"to_revision", "step"}
    tempos = [change for row in ROWS if row["type"] in ("structure_set", "tempo_set") for change in row["payload"]["tempo_map"]]
    assert set().union(*tempos) == {"bar", "beat", "bpm", "ramp"}
    clips = [entry for row in ROWS if row["type"] == "clips_written" for entry in row["payload"]["clips"]]
    assert set().union(*clips) == {"clip", "compiled_hash", "compiler"}
    assert set().union(*(entry["clip"] for entry in clips)) == {"section", "kind", "notes", "controllers", "bend", "pressure"}
    notes = [note for entry in clips for note in entry["clip"]["notes"]]
    assert set().union(*notes) == set(NOTE_FIELDS)  # every field a note takes
    automation = [curve for entry in clips for curve in entry["clip"].get("controllers", [])]
    assert {curve.get("shape", "linear") for curve in automation} == {"linear", "step", "smooth"}
    assert any(isinstance(curve["controller"], int) for curve in automation) and any(isinstance(curve["controller"], str) for curve in automation)
    effects = [row["payload"] for row in ROWS if row["type"] == "effects_set"]
    assert any(e.get("unset") == ["reverb"] for e in effects)  # a whole effect back to its default
    assert any(None in (e.get("reverb") or {}).values() for e in effects)  # one setting back to its default
    # Clips compiled again on new bars record what they compile to now, after a new meter or a moved section.
    assert any("compiled" in row["payload"] for row in expected_rows("time_sig_key") if row["type"] == "song_info_set")
    assert any("compiled" in row["payload"] for row in expected_rows("time_sig_key") if row["type"] == "structure_set")
    assert any("location" in row["payload"] for row in expected_rows("tags") if row["type"] == "tag_updated")  # a tag moved


def test_the_full_song_history_reads_back(tmp_path: Path) -> None:
    store = recorded(tmp_path, "full_song")
    try:
        listed = history.history(store, 0)
        assert len(listed["changes"]) == len(expected_rows("full_song")) and listed["created_at_revision"] == 2
        assert {row["revision"] for row in listed["changes"] if row.get("in_effect") is False}  # some changes were undone
        assert history.status(store)["revision"] == len(expected_rows("full_song"))
    finally:
        store.close()


def test_the_note_tails_log_holds_what_it_is_for() -> None:
    rows = expected_rows("note_tails")
    tempo = [change for row in rows if row["type"] == "structure_set" for change in row["payload"]["tempo_map"]]
    assert any(change.get("tick") for change in tempo)  # a tempo change between beats
    clips = {entry["clip"]["section"]: entry["clip"] for row in rows if row["type"] == "clips_written" for entry in row["payload"]["clips"]}
    a = clips["A"]["notes"]
    assert [n["pitch"] for n in a[:2]] == ["C4", "C4"]  # the second C4 starts while the first still sounds
    assert a[2]["position"] == "2:3:0" and a[2]["duration"] > 960  # rings past the end of the 2-bar section


def test_the_track_changes_log_holds_what_it_is_for() -> None:
    rows = expected_rows("track_changes")
    updates = [row["payload"] for row in rows if row["type"] == "track_updated"]
    assert {"new_name"} <= set().union(*updates) and {"owner"} <= set().union(*updates)
    assert [row["author"] for row in rows if row["type"] == "track_updated" and "owner" in row["payload"]] == ["human"] * 3
    assert [row["payload"] for row in rows if row["type"] == "track_deleted"] == [{"track": "Pad"}]
