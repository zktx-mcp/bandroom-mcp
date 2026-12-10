"""Edges of the tools: reverting several steps, chords text, songs with many tracks, effects, reading."""

from __future__ import annotations

from bandroom.core.events import EventStore
from bandroom.core.gm import close_programs
from bandroom.core.views import timeline
from bandroom.export.smf import export_bytes, track_channels

from .conftest import error, payload, tool
from .midi_view import exported, named


NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 960, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "chords": {"A": "C | G", "B": "F | G"}}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(song, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def history_rows(song, limit=20) -> list[dict]:
    return payload(tool(song, "get_history", {"limit": limit}))["changes"]


# --- reverting -------------------------------------------------------------


def test_several_undos_can_be_redone_one_by_one(empty) -> None:
    build(empty)
    for pan in (10, 20, 30):
        payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": pan}}))
    top = empty["store"].latest_revision()
    for _ in range(3):
        payload(tool(empty, "revert"))
    pans = []
    for _ in range(3):
        redo_to = payload(tool(empty, "get_history"))["redo_to"]
        back = payload(tool(empty, "revert", {"to_revision": redo_to}))
        assert len(back["redone"]) == 1
        pans.append(payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["mix"]["pan"])
    assert pans == [10, 20, 30]
    after = payload(tool(empty, "get_history", {"limit": 0}))
    assert after["can_redo"] is False and "redo_to" not in after
    assert {c["revision"] for c in after["changes"] if c.get("in_effect")} >= {top - 2, top - 1, top}


def test_any_revert_can_be_undone_with_was_at(empty) -> None:
    build(empty)
    before = empty["store"].latest_revision()
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": 20}}))
    gone = payload(tool(empty, "revert", {"to_revision": before}))
    assert [c["type"] for c in gone["undone"]] == ["tempo_set", "track_updated"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == []
    back = payload(tool(empty, "revert", {"to_revision": gone["was_at"]}))
    assert [c["type"] for c in back["redone"]] == ["tempo_set", "track_updated"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == [{"bar": 3, "bpm": 80}] and payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["mix"]["pan"] == 20
    # An undone change can be named directly as well.
    payload(tool(empty, "revert"))
    undone_revision = next(c["revision"] for c in history_rows(empty) if c.get("in_effect") is False)
    assert payload(tool(empty, "revert", {"to_revision": undone_revision}))["redone"]


def test_history_tells_tempo_from_structure(empty) -> None:
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}, {"name": "A", "bars": 2}]}))
    rows = history_rows(empty, 2)
    assert [(c["type"], c["target"]) for c in rows] == [("structure_set", "structure"), ("tempo_set", "tempo")]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == [{"bar": 3, "bpm": 80}]  # the structure kept the tempo
    assert error(tool(empty, "set_tempo", {"tempo_map": [{"bar": 9, "bpm": 80}]}))["code"] == "BAD_TEMPO"


def test_one_undo_takes_back_an_instrument_change_whole(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "instrument": "Oboe"}))  # the oboe joins the library with the change
    assert [c["type"] for c in history_rows(empty, 2)] == ["track_updated", "clips_written"]
    undone = payload(tool(empty, "revert"))
    assert [c["type"] for c in undone["undone"]] == ["track_updated"]
    assert payload(tool(empty, "get_state"))["tracks"][0]["instrument"] == "gm.flute@1"
    assert "gm.oboe@1" not in payload(tool(empty, "get_state", {"detail": "song"}))["library"]["instrument"]
    # The next undo is the write before it, not a leftover.
    assert [c["type"] for c in payload(tool(empty, "revert"))["undone"]] == ["clips_written"]
    # A new track with a new instrument is one step too.
    payload(tool(empty, "create_track", {"track": "Horn", "instrument": "French Horn"}))
    assert [c["type"] for c in payload(tool(empty, "revert"))["undone"]] == ["track_created"]


def test_nothing_earlier_reads_plainly_on_a_new_song(empty) -> None:
    assert error(tool(empty, "revert", {"to_revision": 1}))["code"] == "NOTHING_TO_UNDO"


# --- structure --------------------------------------------------------------


def test_names_are_any_text_and_a_section_any_length(empty) -> None:
    """Names with spaces and signs are called as given, and a section may run past 256 bars."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "Verse 1", "bars": 300}, {"name": "Chorus: big!", "bars": 2}]}))
    payload(tool(empty, "create_track", {"track": "Grand Piano", "instrument": "Acoustic Grand Piano"}))
    clips = [{"section": "Verse 1", "kind": "notes", "notes": [{**NOTE, "position": "300:1:0"}]}, {"section": "Chorus: big!", "kind": "notes", "notes": [NOTE]}]
    payload(tool(empty, "write_clips", {"track": "Grand Piano", "clips": clips}))
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "Chorus: big!"}))["start_bars"] == [301]
    assert [n[0] for n in payload(tool(empty, "get_state", {"detail": "notes", "section": "Verse 1", "track": "Grand Piano"}))["notes"]] == ["300:1:0"]
    assert [t for t, m in named(exported(empty), "Grand Piano") if m.type == "note_on"] == [299 * 1920, 300 * 1920]


def test_reading_notes_gives_them_all(empty) -> None:
    """Notes are read on request, so none are left out, however many."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 300}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    read = lambda: payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]  # noqa: E731
    assert read() == []  # no clip yet
    notes = [{**NOTE, "position": f"{n // 4 + 1}:{n % 4 + 1}:0", "duration": 120} for n in range(1200)]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    assert [n[0] for n in read()] == [note["position"] for note in notes]


def test_sections_from_the_summary_can_be_sent_back(empty) -> None:
    build(empty)
    summary, song = payload(tool(empty, "get_state")), payload(tool(empty, "get_state", {"detail": "song"}))
    # Accepted as they are (start_bar is ignored), and the same structure again changes nothing.
    again = error(tool(empty, "set_structure", {"sections": summary["sections"], "chords": song["chords"]}))
    assert again["code"] == "NO_CHANGE"


def test_chords_is_checked_where_the_pedal_reads_it(empty) -> None:
    build(empty)
    sections = [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]
    payload(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "| C  G |  F |"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C G | F"}  # bar lines at the edges are not bars
    too_long = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C | G | F"}}))
    assert too_long["code"] == "BAD_CHORDS" and too_long["where"] == "chords.A" and too_long["hint"]
    for wrong in ("Dm7:3 G7", "Dm7:3 G7:3", "Dm7:x G7:1"):
        err = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": f"C | {wrong}"}}))
        assert err["code"] == "BAD_CHORDS" and err["where"] == "chords.A.bar2"
    payload(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C | Dm7:3 G7:1", "B": "F"}}))  # fewer bars than the section is fine
    # A colon may belong to the chord's name; only a number after it counts as beats, and one chord fills its bar anyway.
    payload(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C:maj7 A:min | G:7", "B": "F"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"]["A"] == "C:maj7 A:min | G:7"
    hint = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C | D:min G:7"}}))["hint"]
    assert "G7" in hint and "G:7" in hint  # the spelling it takes, next to the one given


def test_a_shorter_section_keeps_all_its_chords_and_plays_those_it_reaches(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "chords": {"A": "C | Am | F | G"}}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert shorter["not_played"] == ["chords.A: bars 3-4"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C | Am | F | G"}
    # Chords written for the shorter section replace the bars it has; the rest stay.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "Dm"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Dm |  | F | G"}
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}]}))
    assert "not_played" not in longer and longer["returned"] == ["chords.A: bars 3-4"]


def test_tempo_changes_stay_on_their_bars_and_say_so(empty) -> None:
    build(empty)  # 4 bars
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 60, "ramp": True}]}))
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}, {"name": "A", "bars": 2}]}))
    assert "4 to 6 bars" in longer["tempo_warning"] and "set_tempo" in longer["tempo_warning"]
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert "2 bars" in shorter["tempo_warning"] and shorter["not_played"][:2] == ["tempo_map[0] at bar 3", "tempo_map[1] at bar 5"]
    # A whole tempo map replaces the changes on the song's bars; those past its end stay.
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 2, "bpm": 100}]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == [{"bar": 2, "bpm": 100}, {"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 60, "ramp": True}]


def test_a_section_with_notes_or_automation_may_leave_and_comes_back_with_them(empty) -> None:
    build(empty)
    curve = {"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 90]]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "controllers": [curve]}]}))
    out = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 2}]}))
    assert out["sections"] == [{"name": "B", "bars": 2, "start_bar": 1}] and "Lead@A: all (section A is out of the song)" in out["not_played"]
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["controllers"] == [curve]
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    assert back["returned"] == ["chords.A: bars 1-2", "Lead@A: controllers[0].points[0-1]"] and "not_played" not in back
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["clips"]["Lead"]["automation"] == ["expression"]


def test_a_clip_read_whole_and_sent_back_keeps_its_kept_notes_and_points(empty) -> None:
    build(empty)  # A and B, 2 bars each
    clip = {
        "section": "A", "kind": "notes",
        "notes": [NOTE, {**NOTE, "position": "2:1:0", "pitch": "G4"}],
        "bend": {"points": [["1:1:0", 0], ["2:1:0", 1]]},
        "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 100]]}],
    }  # fmt: skip
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}]}))
    assert "Lead@A: notes[1], controllers[0].points[1], bend.points[1]" in shorter["not_played"]
    read = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    # Sent back as read, with the first note changed and the expression curve now in steps: taken as it is sent.
    sent = {**read, "notes": [{**read["notes"][0], "velocity": 40}, read["notes"][1]], "controllers": [{**read["controllers"][0], "shape": "step"}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [sent]}))
    # Left out, they stay too.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "velocity": 50}]}]}))
    now = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))
    assert now["clip"]["notes"] == [{**NOTE, "velocity": 50}, {**NOTE, "position": "2:1:0", "pitch": "G4"}]
    assert now["clip"]["bend"] == {"points": [["2:1:0", 1]]}
    # the kept point stays in the curve it was sent back in, in steps
    assert now["clip"]["controllers"] == [{"controller": "expression", "shape": "step", "points": [["2:1:0", 100]]}]
    assert now["not_played"] == "notes[1], controllers[0].points[0], bend.points[0]"
    # A new note where the section has no place is still refused.
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:2:0"}]}]}))["code"] == "COMPILE_ERROR"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    assert [n[0] for n in payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]] == ["1:1:0", "2:1:0"]


def test_a_clip_with_kept_parts_is_checked_as_any_other(empty) -> None:
    build(empty)
    clip = {"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:1:0"}, NOTE], "parameters": [{"nrpn": [1, 32], "points": [["2:1:0", 64]]}], "pressure": {"points": [["2:1:0", 9]]}}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}]}))
    # Sent back exactly as read, a kept note first, it is no change.
    read = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [read]}))["code"] == "NO_CHANGE"
    for bad in ({"parameters": [{"nrpn": 5, "points": [["1:1:0", 1]]}]}, {"parameters": [{"points": [["1:1:0", 1]]}]}, {"pressure": [["1:1:0", 1]]}):
        assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], **bad}]}))["code"] == "COMPILE_ERROR"
    # No pressure curve written: the kept point stays in one of its own.
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "pressure": None}]}))
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["pressure"] == {"points": [["2:1:0", 9]]}


def test_chords_read_with_a_section_out_of_the_song_can_be_sent_back(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))  # B is out of the song
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert song["chords"] == {"A": "C | G", "B": "F | G"}
    sections = [{"name": "A", "bars": 2}]
    assert error(tool(empty, "set_structure", {"sections": sections, "chords": song["chords"]}))["code"] == "NO_CHANGE"
    # Another section's chords changed, the kept ones sent back as read: the change is made and they stay.
    done = payload(tool(empty, "set_structure", {"sections": sections, "chords": {**song["chords"], "A": "Am | G"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Am | G", "B": "F | G"} and "returned" not in done
    # Changed, they are refused: they can change once the section is in the song again.
    refused = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "Am | G", "B": "D | G"}}))
    assert refused["code"] == "BAD_SECTION" and refused["where"] == "chords.B" and "not in the song" in refused["message"]
    assert error(tool(empty, "set_structure", {"sections": sections, "chords": {"C": "D"}}))["code"] == "BAD_SECTION"
    # Chords as read in a call that copies the section out of the song: the copy starts with them, and the section keeps
    # its own. In a call that renames a section of the song, they go with the new name.
    read = payload(tool(empty, "get_state", {"detail": "song"}))["chords"]
    payload(tool(empty, "set_structure", {"sections": [*sections, {"name": "C", "bars": 2, "copy_of": "B"}], "chords": read}))
    read = payload(tool(empty, "get_state", {"detail": "song"}))["chords"]
    assert read == {"A": "Am | G", "B": "F | G", "C": "F | G"}
    payload(tool(empty, "set_structure", {"sections": [{"name": "D", "bars": 2, "copy_of": "A"}, {"name": "C", "bars": 2}], "chords": read}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"B": "F | G", "C": "F | G", "D": "Am | G"}


def test_kept_twins_are_sent_back_one_for_one(empty) -> None:
    build(empty)
    e4 = lambda position: {**NOTE, "position": position}  # noqa: E731
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [e4("1:1:0"), e4("2:1:0"), e4("2:1:0")]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}]}))
    # One of the two sent back as read: it is that one, and the other stays; the clip still has both.
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [e4("1:1:0"), e4("2:1:0")]}]}))["code"] == "NO_CHANGE"
    assert [n["position"] for n in payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["notes"]] == ["1:1:0", "2:1:0", "2:1:0"]
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    assert longer["returned"] == ["chords.A: bar 2", "Lead@A: notes[1-2]"]


def test_what_is_still_past_the_end_is_not_returned(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    notes = [{**NOTE, "position": f"{bar}:1:0"} for bar in (1, 2, 3, 4)]
    marks = [{"bar": bar, "text": "mark"} for bar in (2, 3, 3)]  # twins on bar 3
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    payload(tool(empty, "set_song_info", {"markers": marks}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    two = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert two["returned"] == ["markers[0] at bar 2", "Lead@A: notes[1]"] and two["not_played"] == ["markers[1] at bar 3", "markers[2] at bar 3", "Lead@A: notes[2-3]"]
    three = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    assert three["returned"] == ["markers[1] at bar 3", "markers[2] at bar 3", "Lead@A: notes[2]"]


def test_the_same_thing_kept_in_two_places_returns_to_each(empty) -> None:
    """Two tracks, two sections, the song's and a track's lists, and two lists of the song, each holding the same thing."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    note, text = {**NOTE, "position": "2:1:0"}, [{"bar": 4, "text": "same"}]
    for track in ("Lead", "Double"):
        payload(tool(empty, "create_track", {"track": track, "instrument": "Flute"}))
        payload(tool(empty, "write_clips", {"track": track, "clips": [{"section": section, "kind": "notes", "notes": [note]} for section in ("A", "B")]}))
    payload(tool(empty, "set_track", {"track": "Lead", "texts": text}))
    payload(tool(empty, "set_song_info", {"texts": text, "markers": text}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}]}))
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    each = ["markers[0] at bar 4", "texts[0] at bar 4", "Lead.texts[0] at bar 4", *(f"{track}@{section}: notes[0]" for track in ("Lead", "Double") for section in ("A", "B"))]
    assert sorted(longer["returned"]) == sorted(shorter["not_played"]) == sorted(each)


def test_a_clips_kept_part_is_given_whatever_its_track_is_called(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "new_name": "Lead: solo"}))
    payload(tool(empty, "write_clips", {"track": "Lead: solo", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "2:1:0"}]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}]}))
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead: solo"}))["not_played"] == "notes[0]"


def test_a_kept_point_keeps_the_shape_it_moves_on_with(empty) -> None:
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [
        {"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 100], ["2:3:0", 80]]}]}]}))  # fmt: skip
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [
        {"controller": "expression", "points": [["1:1:0", 60]], "shape": "step"}]}]}))  # fmt: skip
    curve = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["controllers"][0]
    assert curve == {"controller": "expression", "shape": "step", "points": [["1:1:0", 60], ["2:1:0", 100, "linear"], ["2:3:0", 80, "linear"]]}


def test_a_kept_part_sent_back_is_known_by_its_value_however_its_numbers_are_written(empty) -> None:
    build(empty)  # A and B, 2 bars each
    clip = {"section": "A", "kind": "notes", "notes": [NOTE], "bend": {"points": [["1:1:0", 0], ["2:1:0", 1.0]]}}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 4, "bpm": 90.0}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}]}))  # bar 2 of A and bar 4 are gone
    # A client may send 1.0 back as 1, and 90.0 as 90: the same numbers.
    read = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    sent = {**read, "notes": [{**NOTE, "velocity": 40}], "bend": {"points": [["1:1:0", 0], ["2:1:0", 1]]}}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [sent]}))
    done = payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 1, "bpm": 72}, {"bar": 4, "bpm": 90}]}))
    assert done["not_played"] == ["tempo_map[1] at bar 4", "chords.A: bar 2", "chords.B: bar 2", "Lead@A: bend.points[1]"]


def test_kept_points_go_back_in_time_order_however_their_positions_are_written(empty) -> None:
    build(empty)
    points = [["1:1:0", 30], ["2:2:-120", 60], ["2:1:420", 90]]  # 2:2:-120 is 60 ticks before 2:1:420
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "pressure": {"points": points}}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "velocity": 40}]}]}))
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    assert back["returned"] == ["chords.A: bar 2", "Lead@A: pressure.points[0-1]"] and "not_played" not in back
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["pressure"] == {"points": points[1:]}


def test_a_section_may_leave_when_a_note_after_it_is_written_before_a_beat(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 1}, {"name": "A", "bars": 1}]}))
    payload(tool(empty, "set_song_info", {"time_sig": "6/8", "time_sig_changes": [{"bar": 2, "time_sig": "4/4"}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "position": "1:2:-360"}]}]}))
    # A moves onto the 6/8 bar, where its note would start before the section: it is kept, not refused.
    left = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert left["not_played"] == ["time_sig_changes[0] at bar 2", "Lead@A: notes[0]"]


def test_a_chord_returns_only_on_the_place_in_its_bar_it_had(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "C | Dm G"}}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    moved = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "C | F G Am C"}}))
    assert "returned" not in moved  # G is on beat 2 now, Dm is gone
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "C | Dm G"}}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    same = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "C | F Am G C"}}))
    assert same["returned"] == ["chords.A: bar 2"]  # G on beat 3, as it was


def test_get_state_counts_and_lists_each_thing_kept_a_tag_too(empty) -> None:
    build(empty)
    notes = [NOTE, {**NOTE, "position": "2:1:0"}, {**NOTE, "position": "2:3:0"}]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    payload(tool(empty, "create_tag", {"tag": "cue", "text": "cue here", "from_bar": 3, "to_bar": 4}))  # on B
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert payload(tool(empty, "get_state"))["not_played_count"] == 6  # two notes, G of A's bar 2, F and G of B, the tag
    assert payload(tool(empty, "get_state", {"detail": "song"}))["not_played"] == ["chords.A: bar 2", "chords.B: all (section B is out of the song)", "tag cue"]


def test_returned_lists_only_what_plays_again(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"markers": [{"bar": 1, "text": "in"}, {"bar": 4, "text": "end"}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}]}))  # bar 4 is gone
    # A list sent back as read, the kept marker included, keeps it; nothing came back.
    rewrite = payload(tool(empty, "set_song_info", {"markers": [{"bar": 1, "text": "start"}, {"bar": 4, "text": "end"}]}))
    assert rewrite["not_played"][0] == "markers[1] at bar 4" and "returned" not in rewrite
    gone = payload(tool(empty, "set_song_info", {"unset": ["markers"]}))
    assert "returned" not in gone
    # A copy of a section out of the song is a new section: nothing comes back, and the section stays kept under its
    # name, coming back with it when it is given again.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    payload(tool(empty, "create_tag", {"tag": "lift", "text": "lift here", "tracks": ["Lead"], "from_bar": 3, "to_bar": 4}))  # on B
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    copied = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "Bridge", "bars": 2, "copy_of": "B"}]}))
    kept_b = ["chords.B: all (section B is out of the song)", "Lead@B: all (section B is out of the song)", "tag lift"]
    assert "returned" not in copied and copied["not_played"] == kept_b
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "Bridge", "bars": 2}, {"name": "B", "bars": 2}]}))
    assert back["returned"] == ["chords.B: bars 1-2", "Lead@B: notes[0]", "tag lift"] and "not_played" not in back
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "Bridge", "track": "Lead"}))["notes"] == payload(tool(empty, "get_state", {"detail": "notes", "section": "B", "track": "Lead"}))["notes"]
    # A section out of the song respelled (copy_of naming it, under its name typed another way) is that section: it comes
    # back whole under the new spelling, and the old one is gone.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "Bridge", "bars": 2}]}))
    respelled = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "Bridge", "bars": 2}, {"name": "B ", "bars": 2, "copy_of": "B"}]}))
    assert respelled["returned"] == ["chords.B : bars 1-2", "Lead@B : notes[0]", "tag lift"] and "not_played" not in respelled
    assert set(payload(tool(empty, "get_state", {"detail": "song"}))["chords"]) == {"A", "B ", "Bridge"}


def test_chords_written_for_a_bar_keep_those_on_beats_it_has_lost(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "C:3 G:1 | F"}}))
    three = payload(tool(empty, "set_song_info", {"time_sig": "3/4"}))
    assert three["not_played"] == ["chords.A: G:1 in bar 1"]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "C:3 G:1 | Dm"}}))  # bar 1 sent back as read
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C:3 G:1 | Dm"}
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "Am | Dm"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Am:3 G:1 | Dm"}
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "Em:3 G:1 | Dm"}}))  # an edited bar sent back with its kept chord
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "Em:3 G:1 | Dm"}
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "chords": {"A": "| | Em"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "N.C.:3 G:1 | Em"}
    four = payload(tool(empty, "set_song_info", {"time_sig": "4/4"}))
    assert "not_played" not in four and payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "N.C.:3 G:1 | Em"}


def test_kept_chords_keep_their_beats_whatever_the_bar_is_written_as(empty) -> None:
    def chords_after(text: str) -> str:
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "chords": {"A": text}}))
        return payload(tool(empty, "get_state", {"detail": "song"}))["chords"]["A"]

    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "chords": {"A": "C:2 D:1 G:1"}}))
    payload(tool(empty, "set_song_info", {"time_sig": "3/4"}))  # G on beat 4 is kept
    assert chords_after("C:2 G:1") == "C:2 G:1 G:1"  # a G of its own on beat 3, the kept one still on beat 4
    assert chords_after("Am:2") == "Am:3 G:1"  # one chord lasts the bar
    assert chords_after("G") == "G:3 G:1"
    # A G of its own on beat 3: the kept G on beat 4 is still kept, and nothing came back.
    written = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "chords": {"A": "Am:2 G:1"}}))
    assert written["not_played"] == ["chords.A: G:1 in bar 1"] and "returned" not in written
    assert error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "chords": {"A": "Am:2 G:1 G:1"}}))["code"] == "NO_CHANGE"  # sent back as read
    assert chords_after("Em:2 G:1 G:1") == "Em:2 G:1 G:1"  # an edited bar sent back with the kept G
    for wrong in ("Am:1 G:1", "C:3 E:1", "Dm:4 G:1"):  # short of the bar; a new chord on beat 4; the kept G on beat 5, not 4
        assert error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "chords": {"A": wrong}}))["code"] == "BAD_CHORDS"
    payload(tool(empty, "set_song_info", {"time_sig": "5/4"}))
    assert chords_after("C:2 D:2 G:1") == "C:2 D:2 G:1"
    payload(tool(empty, "set_song_info", {"time_sig": "3/4"}))  # G on beat 5 is kept, D rings past the bar
    assert chords_after("Em:2 D:2 G:1") == "Em:2 D:2 G:1"  # read back with one chord changed: D still rings up to G
    assert chords_after("Dm:4 G:1") == "Dm:4 G:1"
    assert chords_after("Am") == "Am:3 N.C.:1 G:1"  # one chord lasts the bar; G stays on beat 5


def test_an_answer_tells_of_its_own_change_whatever_another_writer_records_next(song, project, monkeypatch) -> None:
    store = song["store"]
    payload(tool(song, "set_song_info", {"markers": [{"bar": 2, "beat": 4, "text": "turn"}]}))
    other = EventStore.open(project.workspace.db_path)
    record = store.append

    def then_another_writer(*args, **kwargs):
        appended = record(*args, **kwargs)
        other.append("ai.main", "song_info_set", {"time_sig": "3/4"})  # bar 2 loses beat 4, where the marker is
        return appended

    monkeypatch.setattr(store, "append", then_another_writer)
    try:
        answer = payload(tool(song, "set_track", {"track": "Piano", "style": "soft"}))
    finally:
        other.close()
    assert "not_played" not in answer and answer["style"] == "soft"  # the marker played in the song this change made


def test_a_track_whose_clips_are_all_out_of_the_song_plays_nothing(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Pad", "instrument": "Pad 1 (new age)"}))
    payload(tool(empty, "write_clips", {"track": "Pad", "clips": [{"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    plays = {track["track"]: track["plays"] for track in timeline(empty["store"].state)["tracks"]}
    assert plays == {"Lead": True, "Pad": False}


# --- tracks and export ------------------------------------------------------


def test_empty_tracks_give_way_when_channels_run_out(empty) -> None:
    build(empty)
    for i in range(15):  # 16 pitched tracks with Lead; only Lead plays
        made = payload(tool(empty, "create_track", {"track": f"T{i}", "instrument": i}))
        assert "export_warning" not in made
    state = empty["store"].state
    assert [name for name, channel in track_channels(state).items() if channel is None] == [f"T{i}" for i in range(15)]
    assert export_bytes(state).tracks == 2  # the conductor and Lead
    # One that plays nothing but carries what needs no channel is still in the file, with just that.
    payload(tool(empty, "set_track", {"track": "T0", "system_exclusive": [{"bar": 1, "data": [125, 1]}], "texts": [{"bar": 1, "text": "x"}]}))
    row = next(t for t in timeline(empty["store"].state)["tracks"] if t["track"] == "T0")
    assert (row["channel"], row["plays"]) == (None, False)
    t0 = named(exported(empty), "T0")
    assert [m.type for _, m in t0 if m.type not in ("track_name", "end_of_track")] == ["text", "sysex"]
    payload(tool(empty, "set_track", {"track": "T0", "system_exclusive": [], "texts": []}))
    for i in range(15):
        written = payload(tool(empty, "write_clips", {"track": f"T{i}", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))
    assert written["export_warning"]["code"] == "TOO_MANY_TRACKS" and "automation" in written["export_warning"]["hint"]
    # The studio is told why a track has no channel: here it plays and none is left.
    assert {(t["channel"], t["plays"]) for t in timeline(empty["store"].state)["tracks"] if t["track"] == "T14"} == {(None, True)}
    assert error(tool(empty, "export_midi"))["code"] == "TOO_MANY_TRACKS"
    # Emptying one track is the way out the guide gives.
    emptied = payload(tool(empty, "write_clips", {"track": "T3", "clips": [{"section": "A", "kind": "notes", "notes": []}]}))
    assert "export_warning" not in emptied and export_bytes(empty["store"].state).tracks == 16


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
    assert (err["code"], err["where"]) == ("UNKNOWN_ARGUMENT", "token") and "no arguments" in err["hint"]


def test_a_tool_name_that_does_not_exist_is_refused(empty) -> None:
    err = error(tool(empty, "get_song", {}))
    assert err["code"] == "UNKNOWN_TOOL" and err["where"] == "tool" and "get_state" in err["hint"]


def test_a_write_that_changes_nothing_is_not_recorded(empty) -> None:
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80, "ramp": True}]}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    before = empty["store"].latest_revision()
    assert error(tool(empty, "set_tempo", {"tempo_map": song["tempo_map"]}))["code"] == "NO_CHANGE"  # what is read is sent back as it is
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
    assert first["changes_by_others"] == {"changes": [{"revision": store.latest_revision(), "author": "human", "type": "track_updated", "target": "Lead"}]}
    assert "changes_by_others" not in payload(tool(empty, "get_state"))  # told once
    err = error(tool(empty, "set_track", {"track": "Lead", "style": "airy"}))
    assert err["code"] == "NO_CHANGE"


def test_a_number_outside_its_range_is_answered_with_the_range_and_what_was_given(song) -> None:
    # One wording for every whole-number check, whichever tool and field it is.
    for name, args, where, message in (
        ("set_song_info", {"markers": [{"bar": "2", "text": "x"}]}, "markers[0].bar", "markers[0].bar must be a whole number from 1 to 5, got '2'"),
        ("set_song_info", {"markers": [{"bar": 2, "beat": 9, "text": "x"}]}, "markers[0].beat", "markers[0].beat must be a whole number from 1 to 4, got 9"),
        ("set_song_info", {"markers": [{"bar": 2, "tick": 1.5, "text": "x"}]}, "markers[0].tick", "markers[0].tick must be a whole number from 0 to 479, got 1.5"),
        ("set_track", {"track": "Piano", "mix": {"volume": 200}}, "mix.volume", "mix.volume must be a whole number from 0 to 127, got 200"),
        ("set_track", {"track": "Piano", "gs": {"velocity_sense_depth": 128}}, "gs.velocity_sense_depth", "gs.velocity_sense_depth must be a whole number from 0 to 127, got 128"),
    ):  # fmt: skip
        out = error(tool(song, name, args))
        assert (out["where"], out["message"]) == (where, message), out
