"""An AI builds a song with the MCP tools alone: structure, tracks, notes."""

from __future__ import annotations

import mido
import pytest

from bandroom.core.events import EventStore
from bandroom.workspace import MAIN_AGENT_ID, load_config

from .test_server import error, payload, tool

NOTES_A = [
    {"position": "1:1:7", "pitch": "C4", "duration": 444, "velocity": 82},
    {"position": "1:2:0", "pitch": "E4", "duration": "4n", "velocity": 74},
    {"position": "2:1:0", "pitch": "G4", "duration": "2n", "velocity": 90, "lyric": "la\n"},
]


@pytest.fixture
def empty(project):
    """A fresh project: no structure, no tracks."""
    ws = project.workspace
    store = EventStore.open(ws.db_path)
    yield {"ws": ws, "store": store, "token": load_config(ws)["agents"][MAIN_AGENT_ID]["token"]}
    store.close()


def build(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "chords": {"A": "C | G"}}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute", "style": "airy"}))
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))


def test_ai_builds_a_song_from_nothing(empty) -> None:
    structure = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "chords": {"A": "C | G"}}))
    assert structure["form"] == "A2 B1 A2" and structure["bar_count"] == 5
    lead = payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute", "style": "airy"}))
    assert lead["instrument_name"] == "Flute" and lead["drums"] is False and lead["owner"] == MAIN_AGENT_ID
    drums = payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    assert drums["drums"] is True and drums["instrument"].startswith("gm.drum_kit")
    written = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    assert written["written"] == [{"section": "A", "notes": 3, "range": "C4-G4", "lyrics": 1, "automation": []}]
    payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]}))

    # Off-grid ticks survive, and the song reads back as written.
    notes = payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]
    assert notes[0] == ["1:1:7", "C4", 444, 82]
    # common.mid followed every write: both tracks, the flute's program, the drum channel.
    midi = mido.MidiFile(empty["ws"].common_mid)
    assert [t.name for t in midi.tracks[1:]] == ["Lead", "Drums"]
    assert [m.program for m in midi.tracks[1] if m.type == "program_change"] == [73]
    assert {m.channel for m in midi.tracks[2] if m.type == "note_on"} == {9}


def test_clips_need_structure_and_tracks(empty) -> None:
    clip = {"section": "A", "kind": "notes", "notes": NOTES_A}
    assert error(tool(empty, "create_track", {"track": "Lead", "instrument": "Kazoo"}))["code"] == "BAD_INSTRUMENT"
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": 73}))
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))["code"] == "NO_STRUCTURE"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert error(tool(empty, "write_clips", {"track": "Bass", "clips": [clip]}))["code"] == "TRACK_MISSING"
    assert error(tool(empty, "create_track", {"track": "Lead", "instrument": 0}))["code"] == "TRACK_EXISTS"


def test_a_wrong_note_writes_nothing_and_says_where(empty) -> None:
    build(empty)
    revision = empty["store"].latest_revision()
    bad = [*NOTES_A, {"position": "3:1:0", "pitch": "C4", "duration": "4n"}]  # bar 3 of a 2-bar section
    err = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "B", "kind": "notes", "notes": NOTES_A[:1]}, {"section": "A", "kind": "notes", "notes": bad}]}))
    assert err["code"] == "COMPILE_ERROR" and err["where"] == "Lead@A.notes[3]" and err["hint"]
    assert empty["store"].latest_revision() == revision  # the good clip in the same call was not written either


def test_structure_changes_that_break_clips_are_refused(empty) -> None:
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    err = error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}]}))
    assert err["code"] == "STRUCTURE_CONFLICT" and "Lead" in err["message"]
    assert error(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 4}]}))["code"] == "STRUCTURE_CONFLICT"
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}, {"name": "B", "bars": 2}], "tempo_map": [{"bar": 5, "bpm": 80}]}))
    assert longer["form"] == "A4 B2"


def test_only_the_main_ai_builds(empty) -> None:
    build(empty)
    empty["store"].append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    from bandroom.workspace import read_json, write_json

    config = read_json(empty["ws"].config_path)
    config["agents"]["ai.second"] = {"token": "player-token"}
    write_json(empty["ws"].config_path, config)
    assert error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}, token="player-token"))["code"] == "NOT_MAIN"
    assert error(tool(empty, "create_track", {"track": "Bass", "instrument": 33}, token="player-token"))["code"] == "NOT_MAIN"
    clip = {"section": "A", "kind": "notes", "notes": NOTES_A}
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}, token="player-token"))["code"] == "NOT_OWNER"
