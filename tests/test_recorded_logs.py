"""Recorded logs: inputs recorded through the write rules give the same rows, the same song and the same MIDI.

Each `golden/<name>_input.json` holds the changes sent to be recorded, with their authors and times; together the
logs use every event type. Recording a log gives `<name>_events.json` (the rows as a work file stores
them), `<name>_state.json` (the song after the last row), `<name>_steps.json` (a hash of the song after each row)
and `<name>.mid`. `import` records a track with an opaque event and a short bar. `basic` is a short song the person then locks; `full_song` builds one with structure, tracks, clips, tempo and
effects; `time_sig_key` changes the title, key, time signature and their changes mid-song, with a new time
signature and a section put between two that change written notes; `song_meta` sets the song's other information,
then plays fewer bars of a section and sets another aside, rebars the first, brings both back and deletes what a shorter
bar has no beat for; `written_form` keeps lengths written longer than they play, derived and given, and transposes a
section; `note_tails` holds notes that ring past their section, same-pitch notes that overlap, a tempo change between
beats, and a copy of one bar that cuts a curve; `track_changes` renames, locks, unlocks and deletes tracks; `tags` writes and moves tags and memos around
renamed sections and a track renamed and named back; `sounds` chooses a variation by bank, drum kits, a second drum
track and instruments that change mid-song; `channel` tunes tracks, sends mode messages and single channel messages, ends
a track before the song does, gives an instrument by its numbers and by the names the file has for it, says who wrote the
track and how a bar's signature is notated, writes key pressure, NRPN values, fine ones too, a shape per point and the
order of messages at one tick, and plays one track on three channels of two ports; `lyrics` makes a vocal track and writes its
words before any instrument track, makes two more vocal tracks (one with its own mix, its reverb, chorus and delay sends
too) and fits them as two verses to a melody written in two sections (with a held syllable, a note not sung, and marks
with a hint and with a language), makes them stale with a melody change, writes the melody back and clears the first
vocal track's words; then the person moves the volumes of the instrument track and a vocal track together in one change,
as the Mix view's linked volume does; the agent changes what sings the vocal tracks (voice, vocoder and lexicons of one,
voice color and pronunciation of the other); the agent changes one vocal track's delay send and takes its chorus
send back to the default, and the person sets the other's reverb send to zero; the agent writes the expression of
each verse's notes (a line over a passage, vibrato, a glide, a fixed pitch, colors and single sounds), takes some of one's
away and starts the other's over; last, a copy of both bars takes along what both verses sing, the person locks one, and a
copy naming the other, which sings nothing there, writes neither and is taken out of the song again; `synthesizer` sets what a song and its tracks reach on the synthesizer: every effect, every
kind of ``system_exclusive`` entry but the synthesizer's own settings, XG part settings, drum parts, the synthesizer's own
settings and a single key's bend; `placed_settings` changes inside the sections what a track's part and channel hold (a
random pan over the mix, the bend range under bends that hold, the octave's tuning, the mono and poly switch), the keys of
an XG drum setup and the synthesizer's own settings, the song's and a track's; `midi_edits` changes, deletes and copies
single written items and a bar of a track whose sound is from no General MIDI soundfont, the copy joining a curve, and
items of the song and of a section.

A failure lists every file that changed and what changed in it. After an intended change, write the expected files again
with ``BANDROOM_UPDATE_GOLDEN=1 node tests/pyodide.mjs <python site-packages dir> tests/test_recorded_logs.py -k <name>``
and inspect the diff.
"""

from __future__ import annotations

import hashlib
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
from bandroom.core.state import EVENT_TYPES, KEPT_SILENT, state_hash, written_entry
from bandroom.dsl.compile_notes import NOTE_FIELDS
from bandroom.export.effect_types import TYPED_BLOCKS
from bandroom.export.exclusive_entries import OCTAVE_TUNING, SONG_ENTRIES, TRACK_ENTRIES
from bandroom.export.smf import export_bytes
from bandroom.midi.compare import compare
from bandroom.midi.read import read_midi, with_ports

from .conftest import GOLDEN, fresh_log, record

NAMES = sorted(path.name.removesuffix("_input.json") for path in GOLDEN.glob("*_input.json"))
FULL_SONG_TYPES = {"project_created", "library_added", "structure_set", "effects_set", "track_created", "track_updated", "clips_written"}
SHOWN = 10  # differences listed per file


def expected_rows(name: str) -> list[dict[str, Any]]:
    """The rows a log is expected to record (what the test of each log compares against)."""
    return json.loads((GOLDEN / f"{name}_events.json").read_text(encoding="utf-8"))


def recorded(tmp_path: Path, name: str) -> EventStore:
    store = fresh_log(tmp_path / f"{name}.bandroom")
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


def tempo_marks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every tempo mark the structure rows of a log record."""
    return [mark for row in rows if row["type"] == "structure_set" for section in row["payload"]["sections"].values() for mark in section.get("tempo_map", [])]


def test_the_logs_cover_every_event_type_and_the_full_song_log_its_fields() -> None:
    ROWS = expected_rows("full_song")
    assert {row["type"] for row in ROWS} == FULL_SONG_TYPES
    assert {row["type"] for rows in map(expected_rows, NAMES) for row in rows} == set(EVENT_TYPES)
    assert {row["author"] for row in ROWS} == {"system", "human", "ai.main"}

    def keys(type_: str) -> set[str]:
        return set().union(*(row["payload"] for row in ROWS if row["type"] == type_))

    assert keys("project_created") == {"title", "key", "bpm", "time_sig", "template"}
    assert keys("library_added") == {"item_id", "kind", "version", "body", "description"}
    assert {row["payload"]["kind"] for row in ROWS if row["type"] == "library_added"} >= {"agent", "instrument", "groove", "motif"}
    assert keys("structure_set") == {"sections", "order", "copy_of", "clips"}
    assert keys("track_created") == {"track", "instrument", "library", "port", "channel", "style", "owner", "mix", "bend_range"}
    assert keys("track_updated") == {"track", "instrument", "library", "style", "mix", "bend_range"}
    assert keys("clips_written") == {"track", "clips"}
    assert set().union(*tempo_marks(ROWS)) == {"bar", "beat", "bpm", "ramp"}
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
    # Clips compiled again on new bars record what they compile to now, after a section signature changes.
    assert any("clips" in row["payload"] for row in expected_rows("time_sig_key") if row["type"] == "structure_set")
    assert any("location" in row["payload"] for row in expected_rows("tags") if row["type"] == "tag_updated")  # a tag moved


def test_import_log_replays_the_original_file_with_its_short_bar():
    change = expected_rows("import")[-1]["payload"]
    assert change["sha256"] == hashlib.sha256((GOLDEN / "import.mid").read_bytes()).hexdigest()
    song = expected_state("import")
    assert song["structure"]["sections"]["A"]["file_stop"] == [1, 120]
    assert song["tracks"]["A"]["owner"] == "human"
    assert song["tracks"]["A"]["file_events"][0]["meta"] == 96


def test_the_full_song_history_reads_back(tmp_path: Path) -> None:
    store = recorded(tmp_path, "full_song")
    try:
        listed = history.history(store, 0)
        assert len(listed["changes"]) == len(expected_rows("full_song")) == listed["revision"]
    finally:
        store.close()


def test_the_note_tails_log_holds_what_it_is_for() -> None:
    rows = expected_rows("note_tails")
    assert any(mark.get("tick") for mark in tempo_marks(rows))  # a tempo change between beats
    clips = {entry["clip"]["section"]: entry["clip"] for row in rows if row["type"] == "clips_written" for entry in row["payload"]["clips"]}
    a = clips["A"]["notes"]
    assert [n["pitch"] for n in a[:2]] == ["C4", "C4"]  # the second C4 starts while the first still sounds
    assert a[2]["position"] == "2:3:0" and a[2]["duration"] > 960  # rings past the end of the 2-bar section
    tail = next(row["payload"]["clips"]["Keys"]["Tail"]["clip"] for row in rows if "copy_of" in row["payload"])  # the copy of A's bar 2
    assert [(n["position"], n["duration"]) for n in tail["notes"]] == [("1:3:0", a[2]["duration"])]
    cut, last = tail["controllers"][0]["points"]
    # the line from 50 at 1:1:0 to 100 at 2:4:0 goes on through the copied bar as it did in A
    assert (cut["position"], cut["from"], cut["to"]) == ("1:1:0", [-1920, 50], [1440, 100]) and last == ["1:4:0", 100]


def test_the_track_changes_log_holds_what_it_is_for() -> None:
    rows = expected_rows("track_changes")
    updates = [row["payload"] for row in rows if row["type"] == "track_updated"]
    assert {"new_name"} <= set().union(*updates) and {"owner"} <= set().union(*updates)
    assert [row["author"] for row in rows if row["type"] == "track_updated" and "owner" in row["payload"]] == ["human"] * 3
    assert [row["payload"] for row in rows if row["type"] == "track_deleted"] == [{"track": "Pad"}]


def given_rows(name: str) -> list[dict[str, Any]]:
    """The changes a log sends to be recorded (`<name>_input.json`)."""
    return json.loads((GOLDEN / f"{name}_input.json").read_text(encoding="utf-8"))


def expected_state(name: str) -> dict[str, Any]:
    return json.loads((GOLDEN / f"{name}_state.json").read_text(encoding="utf-8"))


def test_the_lyrics_log_copies_what_vocal_tracks_sing_and_leaves_a_locked_one() -> None:
    given, rows = given_rows("lyrics"), expected_rows("lyrics")
    both, beside = (next(row for row in rows if name in row["payload"].get("copy_of", {})) for name in ("A3", "A5"))
    lock = next(row for row in rows if row["type"] == "track_updated" and row["payload"].get("owner") == "human")
    assert both["revision"] < lock["revision"] < beside["revision"] and lock["payload"]["track"] == "verse2"
    # a copy of the bars both sing in writes the words, marks, fit and expression of both
    assert set(both["payload"]["vocals"]) == {"verse1", "verse2"}
    assert {"text", "marks", "fit", "expression"} <= set(both["payload"]["vocals"]["verse1"])
    # one that names a vocal track with nothing in the bars copied writes neither it nor the locked one
    named = next(row for entry in given if entry["type"] == "structure_set" for row in entry["payload"].get("sections", []) if row["name"] == "A5")
    assert named["copy_tracks"] == ["Vocal", "verse1"] and "vocals" not in beside["payload"]


def test_the_channel_log_holds_the_names_and_numbers_a_file_carries() -> None:
    rows = [row["payload"] for row in expected_rows("channel")]
    assert any({"midi_instrument_name", "file_author"} <= set(row) for row in rows)
    assert any("midi_instrument_name" in change for row in rows for change in row.get("instrument_changes", []))
    assert any("notated_32nds_per_quarter" in section.get("metronome", {}) for row in rows for section in row.get("sections", {}).values())
    assert any(curve.get("fine") for row in rows for entry in row.get("clips", []) for curve in entry["clip"].get("parameters", []))
    # one track on three channels of two ports: each is set up, and each part of what it plays goes where the log says
    assert any(row.get("setup_channels") == [{"channel": 3}, {"channel": 1, "port": 2}] and "channel_prefixes" in row for row in rows)
    lead = with_ports(read_midi((GOLDEN / "channel.mid").read_bytes()).track(1))
    played = [(event.kind, port, event.channel) for event, port in lead if event.kind in ("program_change", "note_on", "pitchwheel")]
    assert {kind: {(port, channel) for one, port, channel in played if one == kind} for kind, *_ in played} == {
        "program_change": {(1, 0), (1, 2), (2, 0)}, "note_on": {(1, 0), (1, 2), (2, 0)}, "pitchwheel": {(1, 0), (1, 2)}}


def test_the_midi_edits_log_holds_what_it_is_for() -> None:
    """Each edit records what it reached whole, a copied bar cuts the move that crosses it and joins the curve there, and
    the track of an unmarked sound starts with the neutral mix, under the sound's own name."""
    patched = [row["payload"] for row in expected_rows("midi_edits") if row["type"] == "midi_patched"]
    assert [{name: row[name] for name in ("changed", "deleted", "copied") if name in row} for row in patched] == [
        {"changed": 2, "deleted": 1}, {"copied": 3}, {"changed": 2, "deleted": 1, "copied": 1}]
    assert set(patched[1]["clips"]["Keys"]) == {"B"} and len(patched[1]["joined"]) == 1
    assert {"song_positions", "track_positions", "marks"} <= set(patched[2]) and "clips" not in patched[2]
    clips = expected_state("midi_edits")["clips"]["Keys"]
    a, b = clips["A"]["clip"], clips["B"]["clip"]
    assert [(note["pitch"], note["velocity"], note.get("lyric")) for note in a["notes"]] == [("C4", 80, None), ("G4", 50, "hold")]
    assert [(note["pitch"], note["position"], note["duration"]) for note in b["notes"]] == [("C5", "1:1:0", 960), ("G4", "2:1:0", 960)]
    curve, = b["controllers"]
    cut, = [point for point in curve["points"] if isinstance(point, dict)]
    assert (cut["position"], cut["from"], cut["to"]) == ("2:1:0", [-1920, 40], [960, 110])  # A's own move, from bar 2 on
    start = {event.get("control"): event.get("value") for event in read_midi((GOLDEN / "midi_edits.mid").read_bytes()).track(1) if event.kind == "control_change" and event.tick == 0}
    assert (start[7], start[10], start[91]) == (100, 64, 40)


def test_the_written_form_log_holds_what_it_is_for() -> None:
    """A's written length is derived (only what plays was lowered), B's is given with both numbers, and A is transposed."""
    given = [row for entry in given_rows("written_form") if entry["type"] == "structure_set" for row in entry["payload"].get("sections", [])]
    assert not any("written_bars" in row for row in given if row["name"] == "A")
    b = next(row for row in given if row["name"] == "B" and "written_bars" in row)
    transposed = [row for row in given if "transpose" in row]
    assert b["bars"] < b["written_bars"] and [row["name"] for row in transposed] == ["A"]

    sections = expected_state("written_form")["structure"]["sections"]
    assert sections["A"]["written_bars"] > sections["A"]["bars"] and sections["A"]["tempo_map"][-1]["bar"] > sections["A"]["bars"]  # derived, kept with its marks
    assert (sections["B"]["bars"], sections["B"]["written_bars"]) == (b["bars"], b["written_bars"])  # given
    assert sections["A"]["transpose"] == transposed[0]["transpose"]
    # Only the notes A plays sound, transposed: C4 and E4 a semitone up; the G4 written past A's played bars stays silent.
    keys = [event.values for event in read_midi((GOLDEN / "written_form.mid").read_bytes()).track(1) if event.kind == "note_on"]
    assert [dict(values)["note"] for values in keys] == [60 + 1, 64 + 1]


def test_the_synthesizer_log_holds_what_it_is_for() -> None:
    """Every kind of entry (with the placed settings log's) and every effect with types, by the tables that send them, and
    the other fields of the song, a track and a clip that reach the synthesizer; an effect on a track names it by its id,
    whatever it is called."""
    rows, state = expected_rows("synthesizer"), expected_state("synthesizer")
    entries = [entry for row in [*rows, *expected_rows("placed_settings")] for entry in row["payload"].get("system_exclusive", [])]
    assert set().union(*entries) == {"section", "bar", "beat", *SONG_ENTRIES, *TRACK_ENTRIES}
    # what an entry of a track may give of its settings, the tables' newest rows and a key of an XG drum setup with them
    given = [entry["settings"] for entry in entries if "settings" in entry]
    assert {"bend_range", OCTAVE_TUNING, "synthesizer"} <= set().union(*given)
    assert {"pan", "poly"} <= set().union(*(settings.get("gs", {}) for settings in given)) & set().union(*(settings.get("xg", {}) for settings in given))
    keys = [key for entry in entries if "xg_setup" in entry.get("drum_keys", {}) for key in entry["drum_keys"]["keys"]]
    assert {"pitch_coarse", "pitch_fine", "level", "pan", "to_reverb", "to_chorus", "to_variation"} <= set().union(*keys)
    assert set().union(*(row["payload"] for row in rows if row["type"] == "effects_set")) == {"reverb", *TYPED_BLOCKS, "unset"}
    of_tracks = [row["payload"] for row in rows if row["type"] in ("track_created", "track_updated")]
    assert {"gs", "xg", "synthesizer"} <= set().union(*of_tracks) and any("part_mode" in given.get("xg", {}) for given in of_tracks)
    assert any("key_bend" in entry["clip"] for row in rows if row["type"] == "clips_written" for entry in row["payload"]["clips"])
    assert state["song"]["synthesizer"] == {"custom_vibrato": True, "fine_tuning": -3.5, "reverb_gain": 0, "retrigger": True}
    lead = state["tracks"]["Air"]["id"]
    placed = [entry["effects"]["xg_insertion1"]["track"] for entry in state["song"]["system_exclusive"] if "xg_insertion1" in entry.get("effects", {})]
    assert state["effects"]["xg_insertion1"]["track"] == lead and placed == [None, lead]


def test_the_song_meta_log_holds_what_it_is_for() -> None:
    """With A's last bar not played, a rebar of A records the entries it moves and those it keeps silent at their written
    address (`kept_silent`), its clip rewrite without an author, and a warning for a tag; playing the bar again returns the
    silent entries; a delete records what it took away and its clip rewrite with its author."""
    given, rows = given_rows("song_meta"), expected_rows("song_meta")
    assert len(given) == len(rows)

    def chosen(entry: dict[str, Any]) -> set[str]:
        return {row["choice"] for row in entry["payload"].get("time_sig_resolution", [])}

    def listed(payload: dict[str, Any]) -> list[tuple[str | None, str, dict[str, Any]]]:
        """Every entry a structure row writes back, with whose list it is in: (track, or None for the song's; field; entry)."""
        song = [(None, field, item) for field, items in payload.get("song_positions", {}).items() for item in items]
        return song + [(track, field, item) for track, fields in payload.get("track_positions", {}).items() for field, items in fields.items() for item in items]

    rebar_at = max(i for i, entry in enumerate(given) if chosen(entry) == {"rebar"})
    rebar, returned = rows[rebar_at], rows[rebar_at + 1]["payload"]
    delete = next(row for entry, row in zip(given, rows) if chosen(entry) == {"delete"})

    moved = rebar["payload"]
    silent = [(owner, field, written_entry(item)) for owner, field, item in listed(moved) if item.get(KEPT_SILENT)]
    assert {owner for owner, *_ in silent} == {None, "Lead"}  # kept silent on the song and on the track
    assert any(owner == "Lead" and not item.get(KEPT_SILENT) for owner, _, item in listed(moved))  # and moved
    assert moved["clips"]["Lead"]["A"]["revision"] == rebar["revision"] and "clip" in moved["clips"]["Lead"]["A"] and "author" not in moved["clips"]["Lead"]["A"]
    assert moved["warnings"] == ["Review tag turn after rebar."] and "deleted" not in moved
    # Each silent entry comes back whole, in its own list, at the address it was written at.
    back = listed(returned)
    assert all(entry in back for entry in silent) and not any(item.get(KEPT_SILENT) for *_, item in back)

    assert delete["payload"]["deleted"] and "warnings" not in delete["payload"]
    assert {key: delete["payload"]["clips"]["Lead"]["A"][key] for key in ("revision", "author")} == {"revision": delete["revision"], "author": delete["author"]}

    state = expected_state("song_meta")
    clip = state["clips"]["Lead"]["A"]
    assert (clip["revision"], clip["author"]) == (delete["revision"], delete["author"]) and [note["pitch"] for note in clip["clip"]["notes"]] == ["D5"]
    for owner, field, item in silent:  # and stays in the song as it came back
        assert item in (state["song"] if owner is None else state["tracks"][owner])[field], (owner, field, item)
    kept = [item for owner in (state["song"], state["tracks"]["Lead"]) for value in owner.values() if isinstance(value, list) for item in value if isinstance(item, dict)]
    assert not any(item.get(KEPT_SILENT) for item in kept)
