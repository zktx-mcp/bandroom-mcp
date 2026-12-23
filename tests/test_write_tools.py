"""An AI builds a song with the MCP tools alone: structure, tracks, notes."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from bandroom.core.tracks import set_track
from bandroom.workspace import MAIN_AGENT_ID

from .conftest import new_occurrences, error, opened, payload, reference_clips, reference_song, tool
from .midi_view import exported, named, song_bytes, track


NOTES_A = [
    {"position": "1:1:7", "pitch": "C4", "duration": 444, "velocity": 82},
    {"position": "1:2:0", "pitch": "E4", "duration": "4n", "velocity": 74},
    {"position": "2:1:0", "pitch": "G4", "duration": "2n", "velocity": 90, "lyric": "la\n"},
]


def build(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute", "style": "airy"}))
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))


def test_ai_builds_a_song_from_nothing(empty) -> None:
    structure = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")}))
    assert [(s["section"], s["bars"]) for s in structure["occurrences"]] == [("A", 2), ("B", 1), ("A", 2)] and structure["bar_count"] == 5
    lead = payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute", "style": "airy"}))
    assert lead["instrument_name"] == "Flute" and lead["drums"] is False and lead["owner"] == MAIN_AGENT_ID
    drums = payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    assert drums["drums"] is True and drums["instrument"].startswith("gm.drum_kit")
    clips = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    assert clips["written"] == [{"section": "A", "notes": 3, "range": "C4-G4", "note_lyrics": 1, "automation": []}]
    payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]}))

    # Off-grid ticks survive, and the song reads back as written.
    notes = payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]
    assert notes[0] == ["1:1:7", "C4", 444, 82]
    # The song's MIDI has every write: both tracks, the flute's program, the drum channel. No file was written for it.
    assert not Path(str(empty["ws"].common_mid)).exists()
    midi = exported(empty)
    lead, drums = named(midi, "Lead"), named(midi, "Drums")
    assert midi.track_count == 3 and [m.program for _, m in lead if m.type == "program_change"] == [73]
    assert {m.channel for _, m in drums if m.type == "note_on"} == {9}


def test_clips_need_structure_and_tracks(empty) -> None:
    clip = {"section": "A", "kind": "notes", "notes": NOTES_A}
    assert error(tool(empty, "create_track", {"track": "Lead", "instrument": "Kazoo"}))["code"] == "BAD_INSTRUMENT"
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": 73}))
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))["code"] == "NO_STRUCTURE"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    assert error(tool(empty, "write_clips", {"track": "Bass", "clips": [clip]}))["code"] == "TRACK_MISSING"
    assert error(tool(empty, "create_track", {"track": "Lead", "instrument": 0}))["code"] == "TRACK_EXISTS"


def test_a_wrong_note_writes_nothing_and_says_where(empty) -> None:
    build(empty)
    revision = empty["store"].latest_revision()
    bad = [*NOTES_A, {"position": "3:1:0", "pitch": "C4", "duration": "4n"}]  # bar 3 of a 2-bar section
    err = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "B", "kind": "notes", "notes": NOTES_A[:1]}, {"section": "A", "kind": "notes", "notes": bad}]}))
    assert err["code"] == "COMPILE_ERROR" and err["where"] == "Lead@A.notes[3]" and err["hint"]
    assert empty["store"].latest_revision() == revision  # the good clip in the same call was not written either


def test_structure_changes_keep_the_notes_a_shorter_or_missing_section_has_no_place_for(empty) -> None:
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")}))
    assert shorter["not_played"] == ["chords.A: bar 2", "Lead@A: notes[2]"]  # the note in bar 2
    gone = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 4}], "occurrences": new_occurrences("B")}))
    assert gone["not_played"] == ["chords.A: all (section A is out of the song)", "Lead@A: all (section A is out of the song)"]
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}, {"name": "B", "bars": 2}], "occurrences": new_occurrences("A", "B"), "occurrence_settings": [{"occurrence": {"last": "B"}, "tempo_map": [{"bar": 1, "bpm": 80}]}]}))
    assert [(s["section"], s["bars"]) for s in longer["occurrences"]] == [("A", 4), ("B", 2)] and "not_played" not in longer
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["notes"] == NOTES_A


def test_only_the_main_ai_builds(empty) -> None:
    build(empty)
    empty["store"].append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    from bandroom.workspace import read_json, write_json

    config = read_json(empty["ws"].config_path)
    config["agents"]["ai.second"] = {"token": "player-token"}
    write_json(empty["ws"].config_path, config)
    assert error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}, token="player-token"))["code"] == "NOT_MAIN"
    assert error(tool(empty, "create_track", {"track": "Bass", "instrument": 33}, token="player-token"))["code"] == "NOT_MAIN"
    clip = {"section": "A", "kind": "notes", "notes": NOTES_A}
    refused = error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}, token="player-token"))
    assert refused["code"] == "NOT_OWNER" and "ai.main" in refused["hint"]  # who owns the track


def test_writing_a_tracks_clips_on_a_full_song_takes_under_300_ms(empty) -> None:
    reference_song(empty)
    set_track(empty["store"], "human", "Piano", owner=MAIN_AGENT_ID)  # the person hands it to the main agent
    assert empty["store"].state["structure"] and len(empty["store"].state["tracks"]) == 8
    clips = reference_clips(drums=False)
    took = []
    for velocity in (90, 91, 92):  # each call changes a note, so each compiles and saves the track again
        clips[0]["notes"][0]["velocity"] = velocity
        start = time.perf_counter()
        payload(tool(empty, "write_clips", {"track": "Piano", "clips": clips}))  # the whole call: compile, record, answer
        took.append(time.perf_counter() - start)
    assert min(took) < 0.3, f"write_clips took {[round(t * 1000) for t in took]} ms"


def rebar(empty, section, time_sig):
    return payload(tool(empty, "set_structure", {
        "sections": [{"name": section, "time_sig": time_sig}],
        "time_sig_resolution": [{"section": section, "choice": "rebar"}],
    }))


def write_hits(empty, entries):
    markers = [{**address, "text": text} for address, text, _ in entries]
    changes = [{**address, "instrument": instrument} for address, _, instrument in entries]
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "set_song_info", {"markers": markers}))
    payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": changes}))
    return markers, [{**address, "instrument": f"gm.{instrument.lower()}@1"} for address, _, instrument in entries]


def read_hits(empty):
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    return song["markers"], lead["instrument_changes"]


def hit_messages(empty):
    midi = exported(empty)
    markers = [(at, m.text) for at, m in track(midi, 0) if m.type == "marker" and m.text.startswith("hit")]
    programs = [(at, m.program) for at, m in named(midi, "Lead") if m.type == "program_change"]
    return markers, programs


def test_rebar_keeps_song_and_track_items_on_unavailable_beats(empty):
    sections = [{"name": "A", "bars": 1}, {"name": "W", "bars": 1, "time_sig": "3/4"}, {"name": "Z", "bars": 1}]
    a, w, z = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("A", "W", "Z"),
    }))["occurrences"]
    written_hits = write_hits(empty, [({"bar": 1, "beat": 4}, "hit", "Oboe")])
    moved = payload(tool(empty, "set_structure", {"occurrences": [w, a, z]}))
    off = ["markers[0] at bar 1", "Lead.instrument_changes[0] at bar 1"]
    assert moved["not_played"] == off

    redrawn = rebar(empty, "Z", "2/4")
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])

    restored = payload(tool(empty, "set_structure", {"occurrences": [a, w, z]}))
    assert restored["returned"] == off
    tick = 3 * 480  # beat 4 of the first 4/4 bar
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


def test_rebar_keeps_the_written_address_when_a_later_bar_is_renumbered(empty):
    sections = [{"name": "A", "bars": 2, "time_sig": "2/4"}, {"name": "W", "bars": 1, "time_sig": "3/4"}, {"name": "Z", "bars": 1}]
    a, z, w = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("A", "Z", "W"),
    }))["occurrences"]
    written_hits = write_hits(empty, [({"bar": 3, "beat": 4, "tick": 17}, "hit", "Oboe")])
    off = ["markers[0] at bar 3", "Lead.instrument_changes[0] at bar 3"]
    assert payload(tool(empty, "set_structure", {"occurrences": [a, w, z]}))["not_played"] == off

    redrawn = rebar(empty, "A", "4/4")
    assert [(row["section"], row["start_bar"]) for row in redrawn["occurrences"]] == [("A", 1), ("W", 2), ("Z", 3)]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])

    # W regains beat 4 at bar 2. The song address at bar 3 has been valid since the rebar.
    widened = payload(tool(empty, "set_structure", {"sections": [{"name": "W", "time_sig": "4/4"}]}))
    assert widened["not_played"] == off and "returned" not in widened
    payload(tool(empty, "set_structure", {"occurrences": [a, w]}))
    restored = payload(tool(empty, "set_structure", {"occurrences": [a, w, *new_occurrences("Z")]}))
    assert restored["returned"] == off
    tick = (4 + 4 + 3) * 480 + 17  # A and W, then beat 4 of Z at the written song address
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


@pytest.mark.parametrize("next_signature", ["4/4", "3/4"])
def test_rebar_keeps_an_address_when_its_bar_is_redrawn_into_the_next_section(empty, next_signature):
    sections = [{"name": "A", "bars": 4, "time_sig": "3/4"}, {"name": "C", "bars": 4}]
    c, a = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("C", "A"),
    }))["occurrences"]
    written_hits = write_hits(empty, [({"bar": 4, "beat": 4}, "hit", "Oboe")])
    off = ["markers[0] at bar 4", "Lead.instrument_changes[0] at bar 4"]
    assert payload(tool(empty, "set_structure", {
        "occurrences": [a, c], "sections": [{"name": "C", "time_sig": next_signature}],
    }))["not_played"] == off

    redrawn = rebar(empty, "A", "6/4")
    assert [(row["section"], row["start_bar"]) for row in redrawn["occurrences"]] == [("A", 1), ("C", 3)]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])

    # When C lacks beat 4, widening it creates the written address on its second bar.
    if next_signature == "3/4":
        restored = payload(tool(empty, "set_structure", {"sections": [{"name": "C", "time_sig": "4/4"}]}))
        assert restored["returned"] == off
        tick = (2 * 6 + 4 + 3) * 480
        assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


def test_rebar_preserves_distinct_written_addresses_across_a_bar_merge(empty):
    sections = [{"name": name, "bars": 1} for name in ("P", "Z", "Y")]
    sections += [{"name": "A", "bars": 2, "time_sig": "2/4"}, {"name": "W", "bars": 1, "time_sig": "3/4"}]
    p, z, y, a, w = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("P", "Z", "Y", "A", "W"),
    }))["occurrences"]
    written_hits = write_hits(empty, [
        ({"bar": 2, "beat": 4}, "hit at two", "Clarinet"),
        ({"bar": 3, "beat": 4}, "hit at three", "Oboe"),
    ])
    off = [
        "markers[0] at bar 2", "markers[1] at bar 3",
        "Lead.instrument_changes[0] at bar 2", "Lead.instrument_changes[1] at bar 3",
    ]
    assert payload(tool(empty, "set_structure", {"occurrences": [a, w, p, z, y]}))["not_played"] == off

    redrawn = rebar(empty, "A", "4/4")
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])

    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "W", "time_sig": "4/4"}]}))
    assert restored["returned"] == ["markers[0] at bar 2", "Lead.instrument_changes[0] at bar 2"]
    assert restored["not_played"] == ["markers[1] at bar 3", "Lead.instrument_changes[1] at bar 3"]
    tick = (4 + 3) * 480  # A, then beat 4 of W
    assert hit_messages(empty) == ([(tick, "hit at two")], [(0, 73), (tick, 71)])


def test_rebar_preserves_silence_at_an_address_shared_with_a_played_entry(empty):
    sections = [{"name": "A", "bars": 4, "time_sig": "3/4"}, {"name": "C", "bars": 4}]
    c, a = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("C", "A"),
    }))["occurrences"]
    first, shared = {"bar": 2, "beat": 4}, {"bar": 3, "beat": 4}
    write_hits(empty, [
        (first, "hit at two", "Clarinet"),
        (shared, "hit at three", "Oboe"),
        ({"bar": 4, "beat": 3}, "hit at three", "Oboe"),
    ])
    payload(tool(empty, "set_structure", {"occurrences": [a, c]}))

    redrawn = rebar(empty, "A", "4/4")
    off = [
        "markers[0] at bar 2", "markers[2] at bar 3",
        "Lead.instrument_changes[0] at bar 2", "Lead.instrument_changes[2] at bar 3",
    ]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert song["not_played"] == off[:2]
    assert lead["not_played"] == ["instrument_changes[0] at bar 2", "instrument_changes[2] at bar 3"]
    assert payload(tool(empty, "get_state", {}))["not_played_count"] == 4
    markers, changes = song["markers"], lead["instrument_changes"]
    assert markers == [{**first, "text": "hit at two"}] + [{**shared, "text": "hit at three"}] * 2
    assert changes == [{**first, "instrument": "gm.clarinet@1"}] + [{**shared, "instrument": "gm.oboe@1"}] * 2
    tick = (3 * 3 + 2) * 480  # the played event's original bar 4 beat 3 on 3/4
    assert hit_messages(empty) == ([(tick, "hit at three")], [(0, 73), (tick, 68)])
    assert error(tool(empty, "set_song_info", {"markers": markers}))["code"] == "NO_CHANGE"
    assert error(tool(empty, "set_track", {"track": "Lead", "instrument_changes": changes}))["code"] == "NO_CHANGE"
    with opened(empty["ws"]) as replayed:
        assert payload(tool(replayed, "get_state", {"detail": "song"}))["not_played"] == off[:2]
        assert read_hits(replayed) == (markers, changes)

    # Drop both slots by trimming the order, then reopen with an ordinary edit.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "occurrences": [a]}))
    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    assert restored["returned"] == [
        "markers[0] at bar 2", "markers[1] at bar 3", "markers[2] at bar 3",
        "Lead.instrument_changes[0] at bar 2", "Lead.instrument_changes[1] at bar 3",
    ]
    assert restored["not_played"] == ["Lead.instrument_changes[2] at bar 3"]
    two = (4 + 3) * 480
    assert hit_messages(empty) == (
        [(two, "hit at two"), (tick, "hit at three"), (tick, "hit at three")],
        [(0, 73), (two, 71), (tick, 68)],
    )


def test_repeated_rebars_preserve_the_written_beat_until_an_ordinary_edit_returns_it(empty):
    sections = [{"name": "A", "bars": 4, "time_sig": "3/4"}, {"name": "C", "bars": 4}]
    c, a = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("C", "A"),
    }))["occurrences"]
    written_hits = write_hits(empty, [({"bar": 3, "beat": 4}, "hit", "Oboe")])
    payload(tool(empty, "set_structure", {"occurrences": [a, c]}))

    off = ["markers[0] at bar 3", "Lead.instrument_changes[0] at bar 3"]
    for time_sig in ("6/4", "3/4"):
        redrawn = rebar(empty, "A", time_sig)
        assert redrawn["not_played"] == off and "returned" not in redrawn
        assert read_hits(empty) == written_hits
        assert hit_messages(empty) == ([], [(0, 73)])

    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "4/4"}]}))
    assert restored["returned"] == off
    tick = (2 * 4 + 3) * 480
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


def test_rebar_to_one_bar_keeps_all_written_beats_ticks_and_list_order(empty):
    sections = [{"name": "A", "bars": 4, "time_sig": "3/4"}, {"name": "C", "bars": 4}]
    _, a = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("C", "A"),
    }))["occurrences"]
    written_hits = write_hits(empty, [
        ({"bar": 3, "beat": 4}, "hit at three", "Clarinet"),
        ({"bar": 4, "beat": 4}, "hit at four", "Oboe"),
        ({"bar": 4, "beat": 4, "tick": 5}, "hit just after", "Flute"),
    ])
    payload(tool(empty, "set_structure", {"occurrences": [a]}))
    off = [
        "markers[0] at bar 3", "markers[1] at bar 4", "markers[2] at bar 4",
        "Lead.instrument_changes[0] at bar 3", "Lead.instrument_changes[1] at bar 4", "Lead.instrument_changes[2] at bar 4",
    ]
    redrawn = rebar(empty, "A", "12/4")
    assert redrawn["bar_count"] == 1
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])

    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4, "time_sig": "4/4"}]}))
    assert restored["returned"] == off
    third, fourth = (2 * 4 + 3) * 480, (3 * 4 + 3) * 480
    assert hit_messages(empty) == (
        [(third, "hit at three"), (fourth, "hit at four"), (fourth + 5, "hit just after")],
        [(0, 73), (third, 71), (fourth, 68), (fourth + 5, 73)],
    )


def test_rebar_does_not_play_a_kept_entry_from_past_the_song_end(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "occurrences": new_occurrences("A")}))
    written_hits = write_hits(empty, [({"bar": 4, "beat": 2}, "hit", "Oboe")])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))

    redrawn = rebar(empty, "A", "2/4")
    assert redrawn["bar_count"] == 4
    off = ["markers[0] at bar 4", "Lead.instrument_changes[0] at bar 4"]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])
    # the new grid has bar 4 beat 2, yet the marker stays silent there: an empty list keeps it, and the refusal names it
    # and how to take it away without saying the song has no place for it
    kept = error(tool(empty, "set_song_info", {"markers": []}))
    assert kept["code"] == "NO_CHANGE" and "markers[0] at bar 4" in kept["hint"], kept
    assert "unset takes a kept list" in kept["hint"] and "no place" not in kept["hint"], kept

    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}]}))
    assert restored["returned"] == off
    tick = (3 * 2 + 1) * 480
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


def test_rebar_keeps_a_tick_offset_that_exceeds_the_old_beat(empty):
    sections = [{"name": "A", "bars": 1, "time_sig": "4/8"}, {"name": "C", "bars": 1}]
    _, a = payload(tool(empty, "set_structure", {
        "sections": sections, "occurrences": new_occurrences("C", "A"),
    }))["occurrences"]
    written_hits = write_hits(empty, [({"bar": 1, "beat": 2, "tick": 300}, "hit", "Oboe")])
    payload(tool(empty, "set_structure", {"occurrences": [a]}))

    redrawn = rebar(empty, "A", "2/4")
    off = ["markers[0] at bar 1", "Lead.instrument_changes[0] at bar 1"]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == written_hits
    assert hit_messages(empty) == ([], [(0, 73)])

    # Closing a position kept by rebar needs no loss resolution.
    narrowed = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "4/8"}]}))
    assert narrowed["not_played"] == off and "returned" not in narrowed
    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "2/4"}]}))
    assert restored["returned"] == off
    tick = 480 + 300
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


@pytest.mark.parametrize(("field", "value"), [("tempo_map", {"bpm": 80}), ("key_changes", {"key": "G"})])
def test_delete_resolution_can_also_unset_the_affected_list(empty, field, value):
    selector = {"last": "A"}
    payload(tool(empty, "set_structure", {
        "sections": [{"name": "A", "bars": 2}],
        "occurrences": new_occurrences("A"),
        "occurrence_settings": [{"occurrence": selector, field: [{"bar": 1, **value}, {"bar": 2, "beat": 4, **value}]}],
    }))
    edit = {
        "sections": [{"name": "A", "time_sig": "3/4"}],
        "occurrence_settings": [{"occurrence": selector, "unset": [field]}],
    }
    before = empty["store"].latest_revision()
    refusal = error(tool(empty, "set_structure", edit))
    assert refusal["code"] == "TIME_SIG_RESOLUTION_REQUIRED"
    assert f"{field}[1]" in refusal["affected"][0]["items"][0]
    assert empty["store"].latest_revision() == before
    changed = payload(tool(empty, "set_structure", {
        **edit, "time_sig_resolution": [{"section": "A", "choice": "delete"}],
    }))
    assert changed["revision"] == before + 1
    assert changed["deleted"] == refusal["affected"][0]["items"]
    state = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert (state["time_sig"], state["occurrence_settings"]) == ("3/4", [])
    resolved_midi = song_bytes(empty)
    payload(tool(empty, "revert"))
    restored = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert restored["time_sig"] == "4/4" and len(restored["occurrence_settings"][0][field]) == 2
    payload(tool(empty, "revert", {"to_revision": changed["revision"]}))
    redone = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert (redone["time_sig"], redone["occurrence_settings"]) == ("3/4", [])
    assert song_bytes(empty) == resolved_midi


def test_a_trimmed_signature_change_is_reported_and_returns_on_extension(empty):
    change = {"bar": 3, "time_sig": "3/4"}
    payload(tool(empty, "set_structure", {
        "sections": [{"name": "A", "bars": 3, "time_sig_changes": [change]}],
        "occurrences": new_occurrences("A"),
    }))
    shortened = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert shortened["not_played"] == ["A: time_sig_changes[0]"]
    assert payload(tool(empty, "get_state"))["not_played_count"] == 1
    state = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert state["time_sig_changes"] == [change]
    extended = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    assert extended["returned"] == shortened["not_played"]
    assert "not_played" not in extended
    midi = exported(empty)
    assert [(t, m.numerator, m.denominator) for t, m in track(midi, 0) if m.type == "time_signature"] == [
        (0, 4, 4), (3840, 3, 4),
    ]


def test_rebar_uses_stored_signature_changes_unless_cleared(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    rebar = {"time_sig_resolution": [{"section": "A", "choice": "rebar"}]}
    payload(tool(empty, "set_structure", {**rebar, "sections": [{"name": "A", "time_sig": "3/4"}]}))
    redrawn = payload(tool(empty, "set_structure", {**rebar, "sections": [{"name": "A", "time_sig": "4/4"}]}))
    assert redrawn["bar_count"] == 3
    midi = exported(empty)
    assert [(t, m.numerator, m.denominator) for t, m in track(midi, 0) if m.type == "time_signature"] == [
        (0, 4, 4), (1920, 2, 4),
    ]
    payload(tool(empty, "revert"))
    uniform = payload(tool(empty, "set_structure", {
        **rebar, "sections": [{"name": "A", "time_sig": "4/4", "unset": ["time_sig_changes"]}],
    }))
    assert uniform["bar_count"] == 2
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["time_sig_changes"] == []


@pytest.mark.parametrize(("args", "code", "where"), [
    ({"sections": [{"name": "A", "bars": 1}]}, "BAD_PAYLOAD", "occurrences"),
    ({"occurrences": [{"section": "A"}]}, "BAD_SECTION", "occurrences[0].id"),
    ({"occurrences": new_occurrences("Absent")}, "BAD_SECTION", "occurrences[0].section"),
    ({"occurrence_settings": [{"occurrence": {"id": 5}}]}, "BAD_SECTION", "occurrence_settings[0].occurrence.id"),
    ({"occurrence_settings": [{"occurrence": {"last": "A"}, "transpose": 1.5}]}, "BAD_PAYLOAD", "occurrence_settings[0].transpose"),
    ({"occurrence_settings": [{"occurrence": {"last": "A"}, "repeat_bars": {"from_bar": 1, "to_bar": 2, "count": 0}}]},
     "BAD_SECTION", "occurrence_settings[0].repeat_bars.count"),
    ({"occurrence_settings": [{"occurrence": {"last": "A"}, "appended_bars": {"bars": 0}}]},
     "BAD_SECTION", "occurrence_settings[0].appended_bars.bars"),
    ({"sections": [{"name": "A", "pedal_lifts": []}]}, "UNKNOWN_ARGUMENT", "sections[0].pedal_lifts"),
])
def test_structure_errors_locate_the_value_and_give_a_next_step(empty, args, code, where):
    if where != "occurrences":
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    refusal = error(tool(empty, "set_structure", args))
    assert (refusal["code"], refusal["where"]) == (code, where)
    assert refusal["hint"] and "Piano, Lead Vox" not in refusal["hint"]


def test_a_repeat_sent_back_with_its_count_as_a_float_is_the_repeat_kept(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    last = {"last": "A"}
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": last, "repeat_bars": {"from_bar": 1, "to_bar": 2, "count": 2}}]}))
    resent = {"occurrence": last, "repeat_bars": {"from_bar": 1, "to_bar": 2, "count": 2.0}}  # as a client may send 2 back
    assert error(tool(empty, "set_structure", {"occurrence_settings": [resent]}))["code"] == "NO_CHANGE"
    payload(tool(empty, "set_structure", {"occurrence_settings": [{**resent, "transpose": 1}]}))
    recorded = empty["store"].events()[-1].payload["occurrence_settings"][0]["repeat_bars"]  # as the log replays it
    assert recorded == {"from_bar": 1, "to_bar": 2, "count": 2} and type(recorded["count"]) is int
