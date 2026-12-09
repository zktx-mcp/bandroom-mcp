"""An AI builds a song with the MCP tools alone: structure, tracks, notes."""

from __future__ import annotations

import time

from bandroom.workspace import MAIN_AGENT_ID

from .conftest import error, payload, tool
from .midi_view import named, written


NOTES_A = [
    {"position": "1:1:7", "pitch": "C4", "duration": 444, "velocity": 82},
    {"position": "1:2:0", "pitch": "E4", "duration": "4n", "velocity": 74},
    {"position": "2:1:0", "pitch": "G4", "duration": "2n", "velocity": 90, "lyric": "la\n"},
]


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
    clips = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    assert clips["written"] == [{"section": "A", "notes": 3, "range": "C4-G4", "lyrics": 1, "automation": []}]
    payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]}))

    # Off-grid ticks survive, and the song reads back as written.
    notes = payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]
    assert notes[0] == ["1:1:7", "C4", 444, 82]
    # common.mid followed every write: both tracks, the flute's program, the drum channel.
    midi = written(empty["ws"].common_mid)
    lead, drums = named(midi, "Lead"), named(midi, "Drums")
    assert midi.track_count == 3 and [m.program for _, m in lead if m.type == "program_change"] == [73]
    assert {m.channel for _, m in drums if m.type == "note_on"} == {9}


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
    shorter = error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}]}))
    assert (shorter["code"], shorter["where"]) == ("STRUCTURE_CONFLICT", "Lead@A.notes[2]")  # the note in bar 2
    gone = error(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 4}]}))
    assert (gone["code"], gone["where"]) == ("STRUCTURE_CONFLICT", "Lead@A")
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
    refused = error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}, token="player-token"))
    assert refused["code"] == "NOT_OWNER" and "ai.main" in refused["hint"]  # who owns the track


# A song of the size the speed limits are set for: 32 bars, 8 tracks, eighth notes in every bar.
REFERENCE_FORM = [("Intro", 4), ("Verse", 8), ("Chorus", 8), ("Verse", 8), ("Outro", 4)]
REFERENCE_TRACKS = [
    ("Drums", "drums"), ("Bass", "Electric Bass (finger)"), ("Piano", "Acoustic Grand Piano"), ("Guitar", "Electric Guitar (clean)"),
    ("Strings", "String Ensemble 1"), ("Lead", "Flute"), ("Pad", "Pad 2 (warm)"), ("Organ", "Drawbar Organ"),
]


def reference_clips(drums: bool) -> list[dict]:
    clips = []
    for section, bars in dict(REFERENCE_FORM).items():
        notes = [
            {"position": f"{bar}:{beat}:{half * 240}", "pitch": 36 + beat % 2 * 2 if drums else 48 + (bar * 3 + beat) % 24, "duration": "8n", "velocity": 70 + (beat * 7 + half * 5) % 40}
            for bar in range(1, bars + 1) for beat in range(1, 5) for half in (0, 1)
        ]
        clip = {"section": section, "kind": "notes", "notes": notes}
        if not drums:
            clip["controllers"] = [{"controller": "expression", "points": [[f"{bar}:1:0", 60 + bar * 3] for bar in range(1, bars + 1)]}]
        clips.append(clip)
    return clips


def test_writing_a_tracks_clips_on_a_full_song_takes_under_300_ms(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": name, "bars": bars} for name, bars in REFERENCE_FORM]}))
    for track, instrument in REFERENCE_TRACKS:
        payload(tool(empty, "create_track", {"track": track, "instrument": instrument}))
        payload(tool(empty, "write_clips", {"track": track, "clips": reference_clips(instrument == "drums")}))
    assert empty["store"].state["structure"] and len(empty["store"].state["tracks"]) == 8
    clips = reference_clips(drums=False)
    took = []
    for velocity in (90, 91, 92):  # each call changes a note, so each compiles and saves the track again
        clips[0]["notes"][0]["velocity"] = velocity
        start = time.perf_counter()
        payload(tool(empty, "write_clips", {"track": "Piano", "clips": clips}))  # the whole call: compile, record, common.mid
        took.append(time.perf_counter() - start)
    assert min(took) < 0.3, f"write_clips took {[round(t * 1000) for t in took]} ms"
