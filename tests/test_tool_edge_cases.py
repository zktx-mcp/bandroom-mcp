"""Edges of the tools: history, chords text, songs with many tracks, effects, reading."""

from __future__ import annotations

import io

import mido

from bandroom.core.events import EventStore
from bandroom.core.gm import close_programs
from bandroom.core.views import timeline
from bandroom.export.smf import export_bytes
from bandroom.midi.numbers import PORTS

from .conftest import error, nothing_held, payload, tool
from .midi_view import exported, named, song_bytes


NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 960, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 2, "chords": "F | G"}], "order": ["A", "B"]}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(song, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def history_rows(song, limit=20) -> list[dict]:
    return payload(tool(song, "get_history", {"limit": limit}))["changes"]


# --- history ---------------------------------------------------------------


def test_history_tells_song_info_from_structure(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"bpm": 80}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bpm": 90}]}))
    rows = history_rows(empty, 2)
    assert [(c["type"], c["target"]) for c in rows] == [("structure_set", "structure"), ("song_info_set", "song_info")]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["starting_values"]["bpm"] == 80



def test_an_instrument_change_is_one_change(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "instrument": "Oboe"}))  # the oboe joins the library with the change
    assert [c["type"] for c in history_rows(empty, 2)] == ["track_updated", "clips_written"]
    # A new track with a new instrument is one change too.
    payload(tool(empty, "create_track", {"track": "Horn", "instrument": "French Horn"}))
    assert [c["type"] for c in history_rows(empty, 2)] == ["track_created", "track_updated"]


# --- structure --------------------------------------------------------------


def test_names_are_any_text_and_a_section_any_length(empty) -> None:
    """Names with spaces and signs are called as given, and a section may run past 256 bars."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "Verse 1", "bars": 300}, {"name": "Chorus: big!", "bars": 2}], "order": ["Verse 1", "Chorus: big!"]}))
    payload(tool(empty, "create_track", {"track": "Grand Piano", "instrument": "Acoustic Grand Piano"}))
    clips = [{"section": "Verse 1", "kind": "notes", "notes": [{**NOTE, "position": "300:1:0"}]}, {"section": "Chorus: big!", "kind": "notes", "notes": [NOTE]}]
    payload(tool(empty, "write_clips", {"track": "Grand Piano", "clips": clips}))
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "Chorus: big!"}))["start_bar"] == 301
    assert [n[0] for n in payload(tool(empty, "get_state", {"detail": "notes", "section": "Verse 1", "track": "Grand Piano"}))["notes"]] == ["300:1:0"]
    assert [t for t, m in named(exported(empty), "Grand Piano") if m.type == "note_on"] == [299 * 1920, 300 * 1920]


def test_reading_notes_gives_them_all(empty) -> None:
    """Notes are read on request, so none are left out, however many."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 300}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    read = lambda: payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]  # noqa: E731
    assert read() == []  # no clip yet
    notes = [{**NOTE, "position": f"{n // 4 + 1}:{n % 4 + 1}:0", "duration": 120} for n in range(1200)]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    assert [n[0] for n in read()] == [note["position"] for note in notes]


def test_the_order_the_summary_gives_can_be_sent_back(empty) -> None:
    build(empty)
    order = [row["section"] for row in payload(tool(empty, "get_state"))["sections"]]
    assert order == ["A", "B"] and error(tool(empty, "set_structure", {"order": order}))["code"] == "NO_CHANGE"


def test_chords_are_checked_where_they_are_written(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": 'A', "chords": '| C  G |  F |'}]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C G | F", "B": "F | G"}  # bar lines at the edges are not bars
    too_long = error(tool(empty, "set_structure", {"sections": [{"name": 'A', "chords": 'C | G | F'}]}))
    assert too_long["code"] == "BAD_CHORDS" and too_long["where"] == "sections[0].chords" and too_long["hint"]
    for wrong in ("Dm7:3 G7", "Dm7:3 G7:3", "Dm7:x G7:1"):
        err = error(tool(empty, "set_structure", {"sections": [{"name": 'A', "chords": f'C | {wrong}'}]}))
        assert err["code"] == "BAD_CHORDS" and err["where"] == "sections[0].chords.bar2"
    payload(tool(empty, "set_structure", {"sections": [{"name": 'A', "chords": 'C | Dm7:3 G7:1'}, {"name": 'B', "chords": 'F'}]}))  # fewer bars than the section is fine
    # A colon may belong to the chord's name; only a number after it counts as beats, and one chord fills its bar anyway.
    payload(tool(empty, "set_structure", {"sections": [{"name": 'A', "chords": 'C:maj7 A:min | G:7'}, {"name": 'B', "chords": 'F'}]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"]["A"] == "C:maj7 A:min | G:7"
    hint = error(tool(empty, "set_structure", {"sections": [{"name": 'A', "chords": 'C | D:min G:7'}]}))["hint"]
    assert "G7" in hint and "G:7" in hint  # the spelling it takes, next to the one given


def test_a_shorter_section_keeps_all_its_chords_and_plays_those_it_reaches(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4, "chords": "C | Am | F | G"}], "order": ["A"]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    assert shorter["not_played"] == ["chords.A: bars 3-4"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C | Am | F | G"}
    # Chords written for the shorter section replace the bars it has; the rest stay.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "Dm"}], "order": ["A"]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Dm |  | F | G"}
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "order": ["A"]}))
    assert "not_played" not in longer and longer["returned"] == ["chords.A: bars 3-4"]


def test_tempo_changes_follow_their_section_and_keep_the_trimmed_tail(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 4, "tempo_map": [{"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 60, "ramp": True}]}]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 2}], "order": ["B", "A"]}))
    assert shorter["not_played"] == ["B: tempo_map[0-1]"]
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "tempo_map": [{"bar": 2, "bpm": 100}]}]}))
    marks = payload(tool(empty, "get_state", {"detail": "section", "section": "B"}))["tempo_map"]
    assert marks == [{"bar": 2, "bpm": 100}, {"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 60, "ramp": True}]


def test_a_section_with_notes_or_automation_may_leave_and_comes_back_with_them(empty) -> None:
    build(empty)
    curve = {"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 90]]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "controllers": [curve]}]}))
    out = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 2}], "order": ["B"]}))
    assert [(row["section"], row["start_bar"], row["bars"]) for row in out["sections"]] == [("B", 1, 2)] and "Lead@A: all (section A is out of the song)" in out["not_played"]
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["controllers"] == [curve]
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    assert back["returned"] == ["chords.A: bars 1-2", "Lead@A: controllers[0].points[0-1]"] and "not_played" not in back
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["clips"]["Lead"]["automation"] == ["expression"]


def test_a_clip_read_whole_and_sent_back_keeps_its_kept_notes_and_points(empty) -> None:
    build(empty)  # A and B, 2 bars each
    clip = {
        "section": "A", "kind": "notes",
        "notes": [NOTE, {**NOTE, "position": "2:1:0", "pitch": "G4"}],
        "bend": [{"points": [["1:1:0", 0], ["2:1:0", 1]]}],
        "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 100]]}],
    }  # fmt: skip
    # The same note will also be kept in another section and on another track.
    other = {"section": "A", "kind": "notes", "notes": clip["notes"][1:]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip, {**other, "section": "B"}]}))
    payload(tool(empty, "create_track", {"track": "Bass", "instrument": 33}))
    payload(tool(empty, "write_clips", {"track": "Bass", "clips": [other]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))
    kept = "Lead@A: notes[1], controllers[0].points[1], bend[0].points[1]"
    assert {kept, "Lead@B: notes[0]", "Bass@A: notes[0]"}.issubset(shorter["not_played"])
    read = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    # Sent back as read, with the first note changed and the expression curve now in steps: taken as it is sent.
    sent = {**read, "notes": [{**read["notes"][0], "velocity": 40}, read["notes"][1]], "controllers": [{**read["controllers"][0], "shape": "step"}]}
    rewritten = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [sent]}))
    assert rewritten["not_played"] == [kept]
    # Left out, they stay too.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "velocity": 50}]}]}))
    now = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))
    assert now["clip"]["notes"] == [{**NOTE, "velocity": 50}, {**NOTE, "position": "2:1:0", "pitch": "G4"}]
    assert now["clip"]["bend"] == [{"points": [["2:1:0", 1]]}]
    # the kept point stays in the curve it was sent back in, moving on as it did before the curve was put in steps
    assert now["clip"]["controllers"] == [{"controller": "expression", "shape": "step", "points": [["2:1:0", 100, "linear"]]}]
    assert now["not_played"] == "notes[1], controllers[0].points[0], bend[0].points[0]"
    # A new note where the section has no place is still refused.
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:2:0"}]}]}))["code"] == "COMPILE_ERROR"
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    assert {"Lead@B: notes[0]", "Bass@A: notes[0]"}.issubset(longer["returned"])
    assert [n[0] for n in payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]] == ["1:1:0", "2:1:0"]


def test_a_clip_with_kept_parts_is_checked_as_any_other(empty) -> None:
    build(empty)
    clip = {"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:1:0"}, NOTE], "parameters": [{"nrpn": [1, 32], "points": [["2:1:0", 64]]}], "pressure": [{"points": [["2:1:0", 9]]}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    # Sent back exactly as read, a kept note first, it is no change.
    read = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [read]}))["code"] == "NO_CHANGE"
    for bad in ({"parameters": [{"nrpn": 5, "points": [["1:1:0", 1]]}]}, {"parameters": [{"points": [["1:1:0", 1]]}]}, {"pressure": [["1:1:0", 1]]}):
        assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], **bad}]}))["code"] == "COMPILE_ERROR"
    # No pressure curve written: the kept point stays in one of its own.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "pressure": None}]}))
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["pressure"] == [{"points": [["2:1:0", 9]]}]


def test_chords_read_with_a_section_out_of_the_song_can_be_sent_back(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"order": ["A"]}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert song["chords"] == {"A": "C | G", "B": "F | G"}
    read = [{"name": name, "chords": text} for name, text in song["chords"].items()]
    assert error(tool(empty, "set_structure", {"sections": read}))["code"] == "NO_CHANGE"
    done = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "chords": "Am | G"}, read[1]]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Am | G", "B": "F | G"} and "returned" not in done
    refused = error(tool(empty, "set_structure", {"sections": [{"name": "B", "chords": "D | G"}]}))
    assert refused["code"] == "BAD_SECTION" and refused["where"] == "sections[0].chords" and "not in the song" in refused["message"]
    assert error(tool(empty, "set_structure", {"sections": [{"name": "C", "bars": 2, "chords": "D"}]}))["code"] == "BAD_SECTION"
    payload(tool(empty, "set_structure", {"sections": [read[1], {"name": "C", "copy_of": "B"}], "order": ["A", "C"]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Am | G", "B": "F | G", "C": "F | G"}


def test_kept_twins_are_sent_back_one_for_one(empty) -> None:
    build(empty)
    e4 = lambda position: {**NOTE, "position": position}  # noqa: E731
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [e4("1:1:0"), e4("2:1:0"), e4("2:1:0")]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    # One of the two sent back as read: it is that one, and the other stays; the clip still has both.
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [e4("1:1:0"), e4("2:1:0")]}]}))["code"] == "NO_CHANGE"
    assert [n["position"] for n in payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["notes"]] == ["1:1:0", "2:1:0", "2:1:0"]
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    assert longer["returned"] == ["chords.A: bar 2", "Lead@A: notes[1-2]"]


def test_kept_points_at_one_tick_keep_their_order_when_some_are_sent_back(empty) -> None:
    build(empty)  # A and B, 2 bars each
    source, first, final = ["1:1:0", 20], ["2:1:0", 100], ["2:1:0", 36]

    def write(*points):
        clip = {"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [{"controller": "expression", "points": list(points)}]}
        return tool(empty, "write_clips", {"track": "Lead", "clips": [clip]})

    payload(write(source, first, final))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    # One kept point sent back, or both in the other order, marks a place each: the kept points fill them in their order.
    for echo in ([source, final], [source, final, first]):
        assert error(write(*echo))["code"] == "NO_CHANGE"
    payload(write(["1:1:0", 40], final))
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["controllers"][0]["points"] == [["1:1:0", 40], first, final]


def test_what_is_still_past_the_end_is_not_returned(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    notes = [{**NOTE, "position": f"{bar}:1:0"} for bar in (1, 2, 3, 4)]
    marks = [{"section": "A", "bar": bar, "text": "mark"} for bar in (2, 3, 3)]  # twins on bar 3
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    payload(tool(empty, "set_song_info", {"markers": marks}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    two = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    assert two["returned"] == ["markers[0] at bar 2 of A", "Lead@A: notes[1]"]
    assert two["not_played"] == ["markers[1] at bar 3 of A", "markers[2] at bar 3 of A", "Lead@A: notes[2-3]"]
    three = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}], "order": ["A"]}))
    assert three["returned"] == ["markers[1] at bar 3 of A", "markers[2] at bar 3 of A", "Lead@A: notes[2]"]


def test_the_same_thing_kept_in_two_places_returns_to_each(empty) -> None:
    """Two tracks, two sections, the song's and a track's lists, and two lists of the song, each holding the same thing."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    note, text = {**NOTE, "position": "2:1:0"}, [{"section": "B", "bar": 2, "text": "same"}]
    for track in ("Lead", "Double"):
        payload(tool(empty, "create_track", {"track": track, "instrument": "Flute"}))
        payload(tool(empty, "write_clips", {"track": track, "clips": [{"section": section, "kind": "notes", "notes": [note]} for section in ("A", "B")]}))
    payload(tool(empty, "set_track", {"track": "Lead", "texts": text}))
    payload(tool(empty, "set_song_info", {"texts": text, "markers": text}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    each = ["markers[0] at bar 2 of B", "texts[0] at bar 2 of B", "Lead.texts[0] at bar 2 of B", *(f"{track}@{section}: notes[0]" for track in ("Lead", "Double") for section in ("A", "B"))]
    assert sorted(longer["returned"]) == sorted(shorter["not_played"]) == sorted(each)


def test_a_clips_kept_part_is_given_whatever_its_track_is_called(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "new_name": "Lead: solo"}))
    payload(tool(empty, "write_clips", {"track": "Lead: solo", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:1:0"}]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead: solo"}))["not_played"] == "notes[0]"


def test_a_kept_point_keeps_the_shape_it_moves_on_with(empty) -> None:
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [
        {"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 100], ["2:3:0", 80]]}]}]}))  # fmt: skip
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [
        {"controller": "expression", "points": [["1:1:0", 60]], "shape": "step"}]}]}))  # fmt: skip
    curve = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["controllers"][0]
    assert curve == {"controller": "expression", "shape": "step", "points": [["1:1:0", 60], ["2:1:0", 100, "linear"], ["2:3:0", 80, "linear"]]}


def test_a_kept_part_sent_back_is_known_by_its_value_however_its_numbers_are_written(empty) -> None:
    build(empty)  # A and B, 2 bars each
    clip = {"section": "A", "kind": "notes", "notes": [NOTE], "bend": [{"points": [["1:1:0", 0], ["2:1:0", 1.0]]}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "tempo_map": [{"bar": 2, "bpm": 90.0}]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}]}))  # bar 2 of each is gone
    # A client may send 1.0 back as 1, and 90.0 as 90: the same numbers.
    read = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    sent = {**read, "notes": [{**NOTE, "velocity": 40}], "bend": [{"points": [["1:1:0", 0], ["2:1:0", 1]]}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [sent]}))
    done = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "tempo_map": [{"bar": 1, "bpm": 72}, {"bar": 2, "bpm": 90}]}]}))
    assert done["not_played"] == ["chords.A: bar 2", "B: tempo_map[1]", "chords.B: bar 2", "Lead@A: bend[0].points[1]"]


def test_kept_points_go_back_in_time_order_however_their_positions_are_written(empty) -> None:
    build(empty)
    points = [["1:1:0", 30], ["2:2:-120", 60], ["2:1:420", 90]]  # 2:2:-120 is 60 ticks before 2:1:420
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "pressure": [{"points": points}]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "velocity": 40}]}]}))
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    assert back["returned"] == ["chords.A: bar 2", "Lead@A: pressure[0].points[0-1]"] and "not_played" not in back
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["pressure"] == [{"points": points[1:]}]


def test_a_note_written_before_a_beat_keeps_its_position_when_a_section_moves(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 1, "time_sig": "6/8"}, {"name": "A", "bars": 1}],
        "order": ["Intro", "A"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "1:2:-360"}]}]}))
    left = payload(tool(empty, "set_structure", {"order": ["A"]}))
    assert "not_played" not in left
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"][0][0] == "1:1:120"



def test_a_chord_returns_only_on_the_place_in_its_bar_it_had(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | Dm G"}], "order": ["A"]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    moved = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | F G Am C"}], "order": ["A"]}))
    assert "returned" not in moved  # G is on beat 2 now, Dm is gone
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | Dm G"}], "order": ["A"]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    same = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | F Am G C"}], "order": ["A"]}))
    assert same["returned"] == ["chords.A: bar 2"]  # G on beat 3, as it was


def test_get_state_counts_and_lists_each_thing_kept_a_tag_too(empty) -> None:
    build(empty)
    notes = [NOTE, {**NOTE, "position": "2:1:0"}, {**NOTE, "position": "2:3:0"}]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    payload(tool(empty, "create_tag", {"tag": "cue", "text": "cue here", "from_bar": 3, "to_bar": 4}))  # on B
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    assert payload(tool(empty, "get_state"))["not_played_count"] == 6  # two notes, G of A's bar 2, F and G of B, the tag
    assert payload(tool(empty, "get_state", {"detail": "song"}))["not_played"] == ["chords.A: bar 2", "chords.B: all (section B is out of the song)", "tag cue"]


def test_a_deleted_tag_is_neither_kept_nor_returned(empty) -> None:
    # Whether a tag is live is the tag module's rule: a deleted tag whose bars left the song is not counted as kept, and
    # does not come back when they do.
    build(empty)
    payload(tool(empty, "create_tag", {"tag": "cue", "text": "cue here", "from_bar": 3, "to_bar": 4}))  # on B
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    assert "tag cue" in payload(tool(empty, "get_state", {"detail": "song"}))["not_played"]
    payload(tool(empty, "delete_tag", {"tag": "cue"}))
    assert "tag cue" not in payload(tool(empty, "get_state", {"detail": "song"}))["not_played"]
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    assert "tag cue" not in back.get("returned", [])


def test_returned_lists_only_what_plays_again(empty) -> None:
    build(empty)
    end = {"section": "B", "bar": 2, "text": "end"}
    payload(tool(empty, "set_song_info", {"markers": [{"section": "A", "bar": 1, "text": "in"}, end]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))  # bar 2 of B is gone
    # A list sent back as read, the kept marker included, keeps it; nothing came back.
    rewrite = payload(tool(empty, "set_song_info", {"markers": [{"section": "A", "bar": 1, "text": "start"}, end]}))
    assert rewrite["not_played"][0] == "markers[1] at bar 2 of B" and "returned" not in rewrite
    gone = payload(tool(empty, "set_song_info", {"unset": ["markers"]}))
    assert "returned" not in gone
    # A copy of a section out of the song is a new section: nothing comes back, and the section stays kept under its
    # name, coming back with it when it is given again.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    payload(tool(empty, "create_tag", {"tag": "lift", "text": "lift here", "tracks": ["Lead"], "from_bar": 3, "to_bar": 4}))  # on B
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    copied = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "Bridge", "bars": 2, "copy_of": "B"}], "order": ["A", "Bridge"]}))
    kept_b = ["chords.B: all (section B is out of the song)", "Lead@B: all (section B is out of the song)", "tag lift"]
    assert "returned" not in copied and copied["not_played"] == kept_b
    back = payload(tool(empty, "set_structure", {"order": ["A", "Bridge", "B"]}))
    assert back["returned"] == ["chords.B: bars 1-2", "Lead@B: notes[0]", "tag lift"] and "not_played" not in back
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "Bridge", "track": "Lead"}))["notes"] == payload(tool(empty, "get_state", {"detail": "notes", "section": "B", "track": "Lead"}))["notes"]
    # A section renamed while it is out of the song is that section still: it comes back whole under the new name.
    payload(tool(empty, "set_structure", {"order": ["A", "Bridge"]}))
    respelled = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "new_name": "B "}], "order": ["A", "Bridge", "B "]}))
    assert respelled["returned"] == ["chords.B : bars 1-2", "Lead@B : notes[0]", "tag lift"] and "not_played" not in respelled
    assert set(payload(tool(empty, "get_state", {"detail": "song"}))["chords"]) == {"A", "B ", "Bridge"}


def test_an_answer_tells_of_its_own_change_whatever_another_writer_records_next(song, project, monkeypatch) -> None:
    store = song["store"]
    payload(tool(song, "set_song_info", {"markers": [{"section": "A", "bar": 2, "beat": 4, "text": "turn"}]}))
    other = EventStore.open(project.workspace)
    record = store.append

    def then_another_writer(*args, **kwargs):
        appended = record(*args, **kwargs)
        other.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]})
        return appended

    monkeypatch.setattr(store, "append", then_another_writer)
    answer = payload(tool(song, "set_track", {"track": "Piano", "style": "soft"}))
    assert store.state["structure"]["sections"]["A"]["bars"] == 1  # the other writer's change was recorded next
    assert "not_played" not in answer and answer["style"] == "soft"  # the marker played in the song this change made


def test_a_track_whose_clips_are_all_out_of_the_song_plays_nothing(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Pad", "instrument": "Pad 1 (new age)"}))
    payload(tool(empty, "write_clips", {"track": "Pad", "clips": [{"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    plays = {track["track"]: track["plays"] for track in timeline(empty["store"].state, nothing_held(empty["store"].state["revision"]))["tracks"]}
    assert plays == {"Lead": True, "Pad": False}


# --- tracks and export ------------------------------------------------------


def destinations(session) -> dict[str, tuple[int, int]]:
    """Each track's own port and channel, both counted from 1, as the studio is told them."""
    state = session["store"].state
    return {row["track"]: (row["port"], row["channel"]) for row in timeline(state, nothing_held(state["revision"]))["tracks"]}


def test_tracks_go_on_to_the_next_port_and_the_file_says_which(empty) -> None:
    build(empty)
    for i in range(33):  # 34 pitched tracks with Lead: more than the 30 two ports hold beside channel 10
        payload(tool(empty, "create_track", {"track": f"T{i}", "instrument": i}))
        payload(tool(empty, "write_clips", {"track": f"T{i}", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))
    payload(tool(empty, "create_track", {"track": "Kit", "instrument": "drums", "port": 3}))
    pitched = [(port, channel) for port in (1, 2, 3) for channel in range(1, 17) if channel != 10]
    names = ["Lead", *(f"T{i}" for i in range(33))]
    went = destinations(empty)
    assert went == {**dict(zip(names, pitched)), "Kit": (3, 10)}
    # Another reader finds each track's port event before anything goes to a channel, and its notes on its channel.
    read = mido.MidiFile(file=io.BytesIO(song_bytes(empty))).tracks[1:]
    assert len(read) == len(went)
    for heard in read:
        name = next(m.name for m in heard if m.type == "track_name")
        port = next(n for n, m in enumerate(heard) if m.type == "midi_port")
        assert heard[port].port == went[name][0] - 1 and not any(hasattr(m, "channel") and not m.is_meta for m in heard[:port])
        assert {m.channel for m in heard if m.type == "program_change"} == {went[name][1] - 1}
    # A track that goes away leaves its channel to the next new one, and moves no other.
    payload(tool(empty, "delete_track", {"track": "T3"}))
    payload(tool(empty, "create_track", {"track": "New", "instrument": 40}))
    after = destinations(empty)
    assert after.pop("New") == went.pop("T3") and after == went
    # A channel given is taken as given, shared or not; no channel left on a port is told, and nothing is made.
    assert payload(tool(empty, "create_track", {"track": "Double", "instrument": 41, "port": 1, "channel": 1}))["channel"] == 1
    revision = empty["store"].latest_revision()
    full = error(tool(empty, "create_track", {"track": "More", "instrument": 42, "port": 1}))
    assert (full["code"], full["where"]) == ("NO_FREE_CHANNEL", "channel") and empty["store"].latest_revision() == revision
    assert payload(tool(empty, "set_track", {"track": "Kit", "port": PORTS, "channel": 16}))["port"] == PORTS  # the last one a port event can say


def test_a_port_named_by_what_does_not_play_keeps_its_channel_and_moves_no_other(empty) -> None:
    """A note kept past the end of its section sends nothing, so the port it names has no place among the ports the file
    says, which are the synthesizer's in the same order; its channel stays named all the same."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    for name, port in (("Lead", 1), ("Pad", 3)):
        payload(tool(empty, "create_track", {"track": name, "instrument": 73, "port": port, "channel": 1}))
        payload(tool(empty, "write_clips", {"track": name, "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))
    made = []
    for port in (1, 2):
        kept = {**NOTE, "position": "2:1:0", "port": port, "channel": 1}
        payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE, kept]}]}))
        if port == 2:  # while it plays, its port is one of the song's
            assert export_bytes(empty["store"].state).channels == 48
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
        built = export_bytes(empty["store"].state)
        made.append((built.data, built.channels, [(row.tick, row.data, row.port, row.offset) for row in built.schedule]))
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert made[0] == made[1] and built.channels == 32
    said = sorted({m.port + 1 for read in mido.MidiFile(file=io.BytesIO(built.data)).tracks for m in read if m.type == "midi_port"})
    assert said == [1, 3] and {(row.port, row.offset) for row in built.schedule if row.port is not None} == {(1, 0), (3, 16)}
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert payload(tool(empty, "create_track", {"track": "New", "instrument": 40, "port": 2}))["channel"] == 2  # the kept note has channel 1


def test_the_channels_a_track_sets_up_are_read_as_written_and_follow_it_or_stay(empty) -> None:
    build(empty)
    written = [{"channel": 2}, {"channel": 3, "port": 3}]
    payload(tool(empty, "create_track", {"track": "Strings", "instrument": 48, "port": 2, "channel": 1, "setup_channels": written}))

    def read() -> list[dict]:
        return payload(tool(empty, "get_state", {"detail": "track", "track": "Strings"}))["setup_channels"]

    def selected() -> list[tuple[int, int]]:
        return [(row.port, (row.data[0] & 0x0F) + 1) for row in export_bytes(empty["store"].state).schedule if row.data[0] & 0xF0 == 0xC0 and row.data[1] == 48]

    assert read() == written and selected() == [(2, 1), (2, 2), (3, 3)]
    assert error(tool(empty, "set_track", {"track": "Strings", "setup_channels": read()}))["code"] == "NO_CHANGE"
    payload(tool(empty, "set_track", {"track": "Strings", "port": 4}))  # the channel that names no port goes along
    assert read() == written and selected() == [(4, 1), (4, 2), (3, 3)]


def test_instrument_suggestions() -> None:
    assert {"String Ensemble 1", "String Ensemble 2"} <= set(close_programs("Strings"))
    assert close_programs("Flutee")[0] == "Flute" and close_programs("Violinn")[0] == "Violin"
    assert close_programs("-1") == [] and close_programs("128") == [] and close_programs("Kazoo") == []
    assert close_programs("Electric Piano") == ["Electric Grand Piano", "Electric Piano 1", "Electric Piano 2"]  # only names with both words


def test_a_drum_clip_reports_its_range_in_drum_numbers(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    hits = [{"position": "1:1:0", "pitch": 36, "duration": "8n"}, {"position": "1:2:0", "pitch": 49, "duration": "8n"}]
    written = payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "A", "kind": "notes", "notes": hits}]}))
    assert written["written"][0]["range"] == "36-49"


# --- effects and reading ----------------------------------------------------


def test_reset_and_a_setting_in_one_call(empty) -> None:
    build(empty)
    payload(tool(empty, "set_effects", {"reverb": {"type": "plate", "time": 100, "level": 90}}))
    out = payload(tool(empty, "set_effects", {"unset": ["reverb"], "reverb": {"type": "room1"}}))
    assert out["effects"]["reverb"] == {"type": "room1"}  # time and level went back, the new type stayed


def test_get_state_refuses_a_section_without_a_view(empty) -> None:
    build(empty)
    err = error(tool(empty, "get_state", {"section": "A", "track": "Lead"}))
    assert err["code"] == "BAD_ARGUMENT" and "detail=" in err["hint"]


def test_notes_as_lists_get_a_hint(empty) -> None:
    build(empty)
    err = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [["1:1:0", "E4", 960, 70]]}]}))
    assert err["code"] == "COMPILE_ERROR" and "\"position\"" in err["hint"] and "get_state" in err["hint"]  # the shape to write, and where the lists come from


def test_an_argument_a_tool_does_not_take_is_refused(empty) -> None:
    build(empty)
    before = len(history_rows(empty, limit=0))
    err = error(tool(empty, "set_track", {"track": "Lead", "style": "soft", "instrumnet": "Viola"}))
    assert err["code"] == "UNKNOWN_ARGUMENT" and err["where"] == "instrumnet"
    assert "'instrument'" in err["hint"] and "set_track" in err["hint"]  # the name it meant, and what the tool takes
    assert len(history_rows(empty, limit=0)) == before  # nothing ran, not even the style that was spelled right
    err = error(tool(empty, "join", {"token": "x"}))
    assert (err["code"], err["where"]) == ("UNKNOWN_ARGUMENT", "token") and "join takes: file" in err["hint"]
    err = error(tool(empty, "get_works", {"token": "x"}))
    assert (err["code"], err["where"]) == ("UNKNOWN_ARGUMENT", "token") and "no arguments" in err["hint"]


def test_a_tool_name_that_does_not_exist_is_refused(empty) -> None:
    err = error(tool(empty, "get_song", {}))
    assert err["code"] == "UNKNOWN_TOOL" and err["where"] == "tool" and "get_state" in err["hint"]


def test_a_write_that_changes_nothing_is_not_recorded(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "tempo_map": [{"bar": 3, "bpm": 80, "ramp": True}]}]}))
    section = payload(tool(empty, "get_state", {"detail": "section", "section": "B"}))
    before = empty["store"].latest_revision()
    read = {"name": "B", **{field: section[field] for field in ("bars", "time_sig", "tempo_map", "chords")}}
    assert error(tool(empty, "set_structure", {"sections": [read]}))["code"] == "NO_CHANGE"  # what is read is sent back as it is
    clip = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))["code"] == "NO_CHANGE"
    assert empty["store"].latest_revision() == before
    # One clip that changes is enough for the call to be recorded, the unchanged one with it.
    other = {"section": "B", "kind": "notes", "notes": [NOTE]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip, other]}))
    assert empty["store"].latest_revision() == before + 1


def test_results_tell_what_others_changed_since_the_last_call(empty) -> None:
    build(empty)
    assert "changes_by_others" not in payload(tool(empty, "get_state"))  # only its own changes so far
    store = empty["store"]
    store.append("human", "track_updated", {"track": "Lead", "style": "airy"})  # the person, in the studio
    first = payload(tool(empty, "get_state"))
    assert first["changes_by_others"] == {
        "file": "song.bandroom",
        "changes": [{"revision": store.latest_revision(), "author": "human", "type": "track_updated", "target": "Lead"}],
    }
    assert "changes_by_others" not in payload(tool(empty, "get_state"))  # told once
    err = error(tool(empty, "set_track", {"track": "Lead", "style": "airy"}))
    assert err["code"] == "NO_CHANGE"


def test_a_number_outside_its_range_is_answered_with_the_range_and_what_was_given(song) -> None:
    # One wording for every whole-number check, whichever tool and field it is.
    for name, args, where, message in (
        ("set_song_info", {"markers": [{"section": "A", "bar": "2", "text": "x"}]}, "markers[0].bar", "markers[0].bar must be a whole number from 1 to 2, got '2'"),
        ("set_song_info", {"markers": [{"section": "A", "bar": 2, "beat": 9, "text": "x"}]}, "markers[0].beat", "markers[0].beat must be a whole number from 1 to 4, got 9"),
        ("set_song_info", {"markers": [{"section": "A", "bar": 2, "tick": 1.5, "text": "x"}]}, "markers[0].tick", "markers[0].tick must be a whole number from 0 to 479, got 1.5"),
        ("set_track", {"track": "Piano", "mix": {"volume": 200}}, "mix.volume", "mix.volume must be a whole number from 0 to 127, got 200"),
        ("set_track", {"track": "Piano", "gs": {"velocity_sense_depth": 128}}, "gs.velocity_sense_depth", "gs.velocity_sense_depth must be a whole number from 0 to 127, got 128"),
    ):  # fmt: skip
        out = error(tool(song, name, args))
        assert (out["where"], out["message"]) == (where, message), out
