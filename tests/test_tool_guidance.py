"""What the tools keep, refuse and suggest: structure changes, tempo at the end of a song, hints that lead to the next step."""

from __future__ import annotations

import io

import mido

from bandroom.export.smf import export_bytes

from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401

NOTE = {"at": "1:1:0", "pitch": "E4", "dur": 1440, "vel": 70}
BAR = 1920


def build(song) -> None:
    payload(tool(song, "set_skeleton", {"sections": [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2}, {"name": "A", "bars": 2}], "harmony": {"A": "C | G"}}))
    for track, instrument in (("Piano", 0), ("Cello", "Cello")):
        payload(tool(song, "create_track", {"track": track, "instrument": instrument}))
        payload(tool(song, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def tempos(song) -> list[tuple[int, float]]:
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(song["store"].state).data), charset="utf-8")
    tick, out = 0, []
    for message in midi.tracks[0]:
        tick += message.time
        if message.type == "set_tempo":
            out.append((tick, round(mido.tempo2bpm(message.tempo), 1)))
    return out


def test_a_ritardando_may_arrive_as_the_song_ends(empty) -> None:  # noqa: F811
    build(empty)  # 6 bars
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 5, "bpm": 96}, {"bar": 7, "bpm": 60, "ramp": True}]}))
    points = tempos(empty)
    assert points[-1] == (6 * BAR, 60.0) and points[-2][1] > 60  # slowing through the last two bars
    # Only a gradual change may sit there, and the hint says so.
    err = error(tool(empty, "set_tempo", {"tempo_map": [{"bar": 7, "bpm": 60}]}))
    assert err["code"] == "BAD_TEMPO" and "ramp" in err["hint"]


def test_a_tempo_right_after_a_ritardando(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 2, "bpm": 96}, {"bar": 3, "bpm": 70, "ramp": True}, {"bar": 3, "bpm": 96}]}))
    at_bar_3 = [bpm for tick, bpm in tempos(empty) if tick == 2 * BAR]
    assert at_bar_3 == [70.0, 96.0]  # arrive, then jump back
    assert error(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 70}, {"bar": 3, "bpm": 96}]}))["hint"]


def test_one_repeat_gets_its_own_name_with_everything_copied(empty) -> None:  # noqa: F811
    build(empty)
    made = payload(tool(empty, "set_skeleton", {"sections": [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2}, {"name": "A2", "bars": 2, "copy_of": "A"}], "harmony": {"A": "C | G"}}))
    assert made["form"] == "Intro2 A2 A22"
    summary = payload(tool(empty, "get_state"))
    assert [s["name"] for s in summary["sections"]] == ["Intro", "A", "A2"]
    assert summary["harmony"] == {"A": "C | G", "A2": "C | G"}  # the harmony came along
    assert all(track["sections"] == ["A", "A2"] for track in summary["tracks"])  # and every track's clip
    copied = payload(tool(empty, "get_state", {"detail": "clip", "section": "A2", "track": "Piano"}))["clip"]
    assert copied == {"section": "A2", "kind": "notes", "notes": [NOTE]}
    # Now one track can change in A2 without touching A.
    payload(tool(empty, "write_clips", {"track": "Cello", "clips": [{"section": "A2", "kind": "notes", "notes": [{**NOTE, "vel": 40}]}]}))
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Cello"}))["notes"][0][3] == 70


def test_copy_of_rules(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Cello", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE, {**NOTE, "at": "2:1:0"}]}]}))
    base = [{"name": "Intro", "bars": 2}, {"name": "A", "bars": 2}]
    for last, message in (
        ({"name": "B", "bars": 2, "copy_of": "Verse"}, "no such section"),
        ({"name": "A", "bars": 2, "copy_of": "Intro"}, "already exists"),
        ({"name": "A2", "bars": 1, "copy_of": "A"}, "too short"),
    ):
        err = error(tool(empty, "set_skeleton", {"sections": [*base, last]}))
        assert message in err["message"] and err["hint"], err


def test_a_section_is_renamed_by_copying_it_and_leaving_the_old_name_out(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "Intro", "bars": 2}, {"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "Verse", "bars": 2}]}))
    summary = payload(tool(empty, "get_state"))
    assert summary["form"] == "Intro2 Verse2 Verse2" and summary["harmony"] == {"Verse": "C | G"}
    assert all(track["sections"] == ["Verse"] for track in summary["tracks"])


def test_a_section_leaves_once_its_clips_are_emptied(empty) -> None:  # noqa: F811
    build(empty)
    gone = {"sections": [{"name": "Intro", "bars": 2}]}
    err = error(tool(empty, "set_skeleton", gone))
    assert err["code"] == "SKELETON_CONFLICT" and "notes" in err["hint"] and "copy_of" in err["hint"]
    for track in ("Piano", "Cello"):
        payload(tool(empty, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": []}]}))
    payload(tool(empty, "set_skeleton", gone))
    assert all(track["sections"] == [] for track in payload(tool(empty, "get_state"))["tracks"])


def test_a_misspelled_clip_field_is_refused(empty) -> None:  # noqa: F811
    build(empty)
    for wrong in ("control", "bends", "expression", "curves"):
        err = error(tool(empty, "write_clips", {"track": "Cello", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], wrong: []}]}))
        assert err["code"] == "COMPILE_ERROR" and wrong in err["message"] and "controls" in err["hint"]


def test_instrument_names(empty) -> None:  # noqa: F811
    build(empty)
    err = error(tool(empty, "create_track", {"track": "Keys", "instrument": "Electric Piano"}))
    assert err["code"] == "BAD_INSTRUMENT" and "Electric Piano 1" in err["hint"] and "Electric Piano 2" in err["hint"]
    assert "Did you mean" not in error(tool(empty, "create_track", {"track": "Keys", "instrument": "Kazoo"}))["hint"]
    # An instrument the song already has can be named as get_state shows it.
    assert payload(tool(empty, "create_track", {"track": "Cello2", "instrument": "gm.cello@1"}))["instrument_name"] == "Cello"
    assert error(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))["hint"]  # TRACK_EXISTS tells what to do


def test_drum_hits_read_back_as_drum_numbers(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "A", "kind": "notes", "notes": [{"at": "1:1:0", "pitch": 36, "dur": "8n"}]}]}))
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Drums"}))["notes"][0][1] == 36
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Cello"}))["notes"][0][1] == "E4"


def test_structure_changes_keep_harmony_and_tempo_unless_given(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80}]}))
    # Only the sections are sent: the harmony of sections that stay and the tempo changes are kept.
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "Intro", "bars": 4}, {"name": "A", "bars": 2}]}))
    summary = payload(tool(empty, "get_state"))
    assert summary["harmony"] == {"A": "C | G"} and summary["tempo_map"] == [{"bar": 3, "bpm": 80}]
    # Given, harmony replaces all of it.
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "Intro", "bars": 4}, {"name": "A", "bars": 2}], "harmony": {"Intro": "F | G | F | G"}}))
    assert payload(tool(empty, "get_state"))["harmony"] == {"Intro": "F | G | F | G"}


def test_the_guide_lists_every_instrument() -> None:
    from bandroom.core.gm import PROGRAMS
    from bandroom.core.tracks import resolve_program
    from bandroom.mcp_tools import guide

    text = guide("instruments")["text"]
    for number, name in enumerate(PROGRAMS):
        assert f"{number} {name}" in text
        assert resolve_program(name) == number
