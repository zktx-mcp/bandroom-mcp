"""What the tools keep, refuse and suggest: structure changes, tempo at the end of a song, hints that lead to the next step."""

from __future__ import annotations


from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, tempos, track

NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 1440, "velocity": 70}
BAR = 1920


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2, "chords": "C | G"}], "occurrences": new_occurrences("Intro", "A", "A")}))
    for track, instrument in (("Piano", 0), ("Cello", "Cello")):
        payload(tool(song, "create_track", {"track": track, "instrument": instrument}))
        payload(tool(song, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def test_a_ritardando_may_arrive_as_the_song_ends(empty) -> None:
    build(empty)  # 6 bars
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 1, "bpm": 96}, {"bar": 3, "bpm": 60, "ramp": True}]}]}))
    points = tempos(exported(empty))
    assert points[-1] == (6 * BAR, 60.0) and points[-2][1] > 60  # slowing through the last two bars
    # Only a gradual change may sit there, and the hint says so.
    err = error(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 3, "bpm": 60}]}]}))
    assert err["code"] == "BAD_TEMPO" and "ramp" in err["hint"]


def test_a_tempo_right_after_a_ritardando(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "Intro"}, "tempo_map": [{"bar": 1, "bpm": 96}, {"bar": 2, "bpm": 70, "ramp": True}, {"bar": 2, "bpm": 96}]}]}))
    at_bar_3 = [bpm for tick, bpm in tempos(exported(empty)) if tick == BAR]
    assert at_bar_3 == [70.0, 96.0]  # arrive, then jump back
    assert error(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "Intro"}, "tempo_map": [{"bar": 2, "bpm": 70}, {"bar": 2, "bpm": 96}]}]}))["hint"]


def played(session) -> list[list[str]]:
    """The sections each track plays, read one level below the summary."""
    tracks = payload(tool(session, "get_state"))["tracks"]
    return [payload(tool(session, "get_state", {"detail": "track", "track": t["track"]}))["sections"] for t in tracks]


def test_one_repeat_gets_its_own_name_with_everything_copied(empty) -> None:
    build(empty)
    made = payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2, "chords": "C | G"}, {"name": "A2", "bars": 2, "copy_of": "A"}], "occurrences": new_occurrences("Intro", "A", "A2")}))
    assert [(s["section"], s["bars"]) for s in made["occurrences"]] == [("Intro", 2), ("A", 2), ("A2", 2)]  # a name ending in a digit stays apart from its bars
    summary = payload(tool(empty, "get_state"))
    assert [s["section"] for s in summary["occurrences"]] == ["Intro", "A", "A2"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C | G", "A2": "C | G"}  # the chords came along
    assert all(sections == ["A", "A2"] for sections in played(empty))  # and every track's clip
    copied = payload(tool(empty, "get_state", {"detail": "clip", "section": "A2", "track": "Piano"}))["clip"]
    assert copied == {"section": "A2", "kind": "notes", "notes": [NOTE]}
    # Now one track can change in A2 without touching A.
    payload(tool(empty, "write_clips", {"track": "Cello", "clips": [{"section": "A2", "kind": "notes", "notes": [{**NOTE, "velocity": 40}]}]}))
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Cello"}))["notes"][0][3] == 70


def attacks(session) -> list[tuple[int, int]]:
    return [(tick, m.note) for tick, m in track(exported(session), 1) if m.type == "note_on"]


ONE_NOTE = [{"position": "1:1:0", "pitch": 60, "duration": 60}]


def test_the_last_occurrence_made_independent_keeps_what_its_last_row_gave_it(empty) -> None:
    """The guide's way to give one occurrence its own section (`directions`, "Only this occurrence"), for the last
    visit: the copy takes its place with a new id, what the source's `last` row gave it moves to the copy's `last` row,
    and leaves the source's so it does not reach the visit before; both visits sound as they did."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "occurrences": new_occurrences("A", "A"),
                                          "occurrence_settings": [{"occurrence": {"last": "A"}, "transpose": 2, "appended_bars": {"bars": 1}}]}))
    payload(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))
    payload(tool(empty, "write_clips", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": ONE_NOTE}]}))
    first, second = payload(tool(empty, "get_state"))["occurrences"]
    before = attacks(empty)
    assert before == [(0, 60), (BAR, 62)]  # the last visit is two semitones up and has an appended bar
    made = payload(tool(empty, "set_structure", {
        "sections": [{"name": "A2", "copy_of": "A"}],
        "occurrences": [first, {"section": "A2", "id": None}],
        "occurrence_settings": [{"occurrence": {"last": "A"}, "unset": ["transpose", "appended_bars"]},
                                {"occurrence": {"last": "A2"}, "transpose": 2, "appended_bars": {"bars": 1}}],
    }))
    (kept, copy) = made["occurrences"]
    assert (kept["id"], kept["section"], kept["start_bar"], kept["bars"]) == (first["id"], "A", 1, 1)
    assert (copy["section"], copy["start_bar"], copy["bars"]) == ("A2", 2, 2) and copy["id"] not in (first["id"], second["id"])
    assert attacks(empty) == before
    # Now the second visit's writing changes alone.
    payload(tool(empty, "write_clips", {"track": "Piano", "clips": [{"section": "A2", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 64, "duration": 60}]}]}))
    assert attacks(empty) == [(0, 60), (BAR, 66)]


def test_an_earlier_occurrence_made_independent_leaves_the_last_row_to_the_visit_after(empty) -> None:
    """The same way for an earlier visit: it played its own `id` row, which the copy gets on its `last` row; the
    source's `last` row still belongs to the visit after and is left as it is."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A", "A")}))
    first, second = payload(tool(empty, "get_state"))["occurrences"]
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"id": first["id"]}, "transpose": 2},
                                                                  {"occurrence": {"last": "A"}, "transpose": 7}]}))
    payload(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))
    payload(tool(empty, "write_clips", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": ONE_NOTE}]}))
    before = attacks(empty)
    assert before == [(0, 62), (2 * BAR, 67)]
    made = payload(tool(empty, "set_structure", {
        "sections": [{"name": "A2", "copy_of": "A"}],
        "occurrences": [{"section": "A2", "id": None}, second],
        "occurrence_settings": [{"occurrence": {"last": "A2"}, "transpose": 2}],
    }))
    (copy, kept) = made["occurrences"]
    assert (copy["section"], copy["start_bar"]) == ("A2", 1) and copy["id"] not in (first["id"], second["id"])
    assert (kept["id"], kept["section"], kept["start_bar"]) == (second["id"], "A", 3)
    assert attacks(empty) == before


def test_copy_of_rules(empty) -> None:
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Cello", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE, {**NOTE, "position": "2:1:0"}]}]}))
    base = [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2}]
    for last, code, named in (
        ({"name": "B", "bars": 2, "copy_of": "Verse"}, "BAD_SECTION", "Verse"),  # no such section
        ({"name": "A", "bars": 2, "copy_of": "Intro"}, "BAD_SECTION", "A"),  # A is already in the song
    ):
        err = error(tool(empty, "set_structure", {"sections": [*base, last]}))
        assert (err["code"], err["where"]) == (code, f"sections.{last['name']}.copy_of") and named in err["message"] and err["hint"], err
    assert "copy_of" in error(tool(empty, "set_structure", {"sections": [*base, {"name": "A", "bars": 2, "copy_of": "Intro"}]}))["hint"]  # to keep A, leave it out
    short = payload(tool(empty, "set_structure", {"sections": [*base, {"name": "A2", "bars": 1, "copy_of": "A"}], "occurrences": new_occurrences("Intro", "A", "A2")}))  # shorter than the clip it copies
    assert short["not_played"] == ["chords.A2: bar 2", "Cello@A2: notes[1]"]


def test_a_section_is_renamed_by_copying_it_and_leaving_the_old_name_out(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 2}, {"name": "Verse", "bars": 2, "copy_of": "A"}], "occurrences": new_occurrences("Intro", "Verse", "Verse")}))
    summary = payload(tool(empty, "get_state"))
    assert [s["section"] for s in summary["occurrences"]] == ["Intro", "Verse", "Verse"] and payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"Verse": "C | G"}
    assert all(sections == ["Verse"] for sections in played(empty))


def test_a_section_out_of_the_song_is_off_the_tracks_until_it_comes_back(empty) -> None:
    build(empty)
    gone = payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 2}], "occurrences": new_occurrences("Intro")}))
    assert gone["not_played"] == ["chords.A: all (section A is out of the song)", "Piano@A: all (section A is out of the song)", "Cello@A: all (section A is out of the song)"]
    assert all(sections == [] for sections in played(empty))
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2}], "occurrences": new_occurrences("Intro", "A")}))
    assert all(sections == ["A"] for sections in played(empty))


def test_a_misspelled_clip_field_is_refused(empty) -> None:
    build(empty)
    for wrong in ("controller", "bends", "expression", "automation"):
        err = error(tool(empty, "write_clips", {"track": "Cello", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], wrong: []}]}))
        assert err["code"] == "COMPILE_ERROR" and wrong in err["message"] and "controllers" in err["hint"]


def test_instrument_names(empty) -> None:
    build(empty)
    err = error(tool(empty, "create_track", {"track": "Keys", "instrument": "Electric Piano"}))
    assert err["code"] == "BAD_INSTRUMENT" and "Electric Piano 1" in err["hint"] and "Electric Piano 2" in err["hint"]
    assert "Did you mean" not in error(tool(empty, "create_track", {"track": "Keys", "instrument": "Kazoo"}))["hint"]
    # An instrument the song already has can be named as get_state shows it.
    assert payload(tool(empty, "create_track", {"track": "Cello2", "instrument": "gm.cello@1"}))["instrument_name"] == "Cello"
    missing = error(tool(empty, "create_track", {"track": "Cello3", "instrument": "gm.cello@7"}))  # a version the song does not have is not another one
    assert (missing["code"], missing["where"]) == ("LIBRARY_MISSING", "instrument") and "gm.cello" in missing["hint"]
    for wrong in (["Flute"], True):  # inside a change the arguments' types do not reach, the instrument is checked the same way
        refused = error(tool(empty, "set_track", {"track": "Cello", "instrument_changes": [{"bar": 2, "instrument": wrong}]}))
        assert (refused["code"], refused["where"]) == ("BAD_INSTRUMENT", "instrument_changes[0].instrument")
    assert error(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))["hint"]  # TRACK_EXISTS tells what to do


def test_drum_hits_read_back_as_drum_numbers(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]}))
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Drums"}))["notes"][0][1] == 36
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Cello"}))["notes"][0][1] == "E4"


def test_structure_changes_keep_chords_and_tempo_unless_given(empty) -> None:
    build(empty)
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 1, "bpm": 80}]}]}))
    # Only the sections are sent: the chords of sections that stay and the tempo changes are kept.
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 4}, {"name": "A", "bars": 2}], "occurrences": new_occurrences("Intro", "A")}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert song["chords"] == {"A": "C | G"}
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["occurrence_settings"][0]["tempo_map"] == [{"bar": 1, "bpm": 80}]
    # Written fields replace the charts of their own sections.
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 4, "chords": "F | G | F | G"}, {"name": "A", "bars": 2}], "occurrences": new_occurrences("Intro", "A")}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"Intro": "F | G | F | G", "A": "C | G"}


def test_the_guide_lists_every_instrument() -> None:
    from bandroom.core.gm import PROGRAMS
    from bandroom.core.tracks import resolve_program
    from bandroom.mcp_tools import guide

    text = guide("instruments")["text"]
    for number, name in enumerate(PROGRAMS):
        assert f"{number} {name}" in text
        assert resolve_program(name) == number
