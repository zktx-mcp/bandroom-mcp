"""Copying a section: a new one with everything written in the bars it takes, which shares nothing with the first."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom.export.smf import export_bytes
from bandroom.export.tempo import time_map
from bandroom.core.layout import song_layout
from bandroom.midi.read import read_midi

from .conftest import error, payload, tool
from .midi_view import exported, named, track

BAR = 1920
A = {
    "name": "A", "bars": 4, "chords": "C | F | G | C", "key_changes": [{"bar": 3, "key": "G"}],
    "tempo_map": [{"bar": 1, "bpm": 100}, {"bar": 4, "bpm": 60, "ramp": True}],
}
LEAD = {
    "section": "A", "kind": "notes",
    "notes": [{"position": "1:4:0", "pitch": "C5", "duration": "1n"}, {"position": "2:1:0", "pitch": "D5", "duration": "4n", "lyric": "la "}, {"position": "3:4:0", "pitch": "E5", "duration": "1n"}],
    "controllers": [{"controller": "expression", "points": [["1:1:0", 20], ["4:1:0", 110]], "shape": "smooth"}, {"controller": "pan", "points": [["1:1:0", 30]]}],
    "bend": [{"points": [["2:3:0", 0], ["4:3:0", 1.5]]}],
}


@pytest.fixture
def written(empty):
    """Section A alone in the song, with a lead line, drums, and something the song and the lead place in every bar."""
    payload(tool(empty, "set_structure", {"sections": [A], "order": ["A"]}))
    for name, instrument in (("Lead", "Flute"), ("Kit", "drums")):
        payload(tool(empty, "create_track", {"track": name, "instrument": instrument}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [LEAD]}))
    payload(tool(empty, "write_clips", {"track": "Kit", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": f"{bar}:1:0", "pitch": 36, "duration": "8n"} for bar in range(1, 5)]}]}))
    payload(tool(empty, "set_song_info", {"markers": [{"section": "A", "bar": bar, "text": f"m{bar}"} for bar in range(1, 5)]}))
    payload(tool(empty, "set_track", {"track": "Lead", "texts": [{"section": "A", "bar": bar, "beat": 2, "text": f"t{bar}"} for bar in range(1, 5)]}))
    return empty


def copy(session, **row: Any) -> dict[str, Any]:
    """Copy A to a section after it."""
    return tool(session, "set_structure", {"sections": [{"copy_of": "A", **row}], "order": ["A", row["name"]]})


def clip(session, track_name: str, section: str) -> dict[str, Any]:
    return payload(tool(session, "get_state", {"detail": "clip", "track": track_name, "section": section}))["clip"]


def texts(session, section: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """The song's markers and the lead's texts in a section, as (bar, text)."""
    song = payload(tool(session, "get_state", {"detail": "song"}))
    lead = payload(tool(session, "get_state", {"detail": "track", "track": "Lead"}))
    return tuple([(entry["bar"], entry["text"]) for entry in entries if entry["section"] == section] for entries in (song["markers"], lead["texts"]))


def test_a_copy_has_everything_of_the_section_and_shares_nothing_with_it(written) -> None:
    payload(copy(written, name="A2"))
    a, a2 = (payload(tool(written, "get_state", {"detail": "section", "section": name})) for name in ("A", "A2"))
    assert {key: a2[key] for key in ("bars", "chords", "tempo_map", "key_changes")} == {key: a[key] for key in ("bars", "chords", "tempo_map", "key_changes")}
    assert clip(written, "Lead", "A2") == {**clip(written, "Lead", "A"), "section": "A2"}
    assert texts(written, "A2") == texts(written, "A") == ([(bar, f"m{bar}") for bar in range(1, 5)], [(bar, f"t{bar}") for bar in range(1, 5)])

    before = clip(written, "Lead", "A"), texts(written, "A"), payload(tool(written, "get_state", {"detail": "section", "section": "A"}))["tempo_map"]
    payload(tool(written, "write_clips", {"track": "Lead", "clips": [{"section": "A2", "kind": "notes", "notes": []}]}))
    payload(tool(written, "set_structure", {"sections": [{"name": "A2", "bars": 2, "transpose": 3, "tempo_map": [], "chords": "Am"}]}))
    payload(tool(written, "set_song_info", {"markers": [{"section": "A", "bar": bar, "text": f"m{bar}"} for bar in range(1, 5)]}))
    assert (clip(written, "Lead", "A"), texts(written, "A"), payload(tool(written, "get_state", {"detail": "section", "section": "A"}))["tempo_map"]) == before


def test_a_copy_of_some_bars_has_what_starts_in_them_at_its_place(written) -> None:
    payload(copy(written, name="Mid", copy_bars=[2, 3]))
    section = payload(tool(written, "get_state", {"detail": "section", "section": "Mid"}))
    assert (section["bars"], section["chords"], section["key_changes"]) == (2, "F | G", [{"bar": 2, "key": "G"}])
    lead = clip(written, "Lead", "Mid")
    # the C5 only rings into bar 2, and the E5 rings on past bar 3 with its whole length
    assert [(note["position"], note["pitch"], note["duration"]) for note in lead["notes"]] == [("1:1:0", "D5", "4n"), ("2:4:0", "E5", "1n")]
    assert lead["notes"][0]["lyric"] == "la "
    assert [curve["controller"] for curve in lead["controllers"]] == ["expression"]  # pan was set before bar 2, and only holds there
    assert [note["position"] for note in clip(written, "Kit", "Mid")["notes"]] == ["1:1:0", "2:1:0"]
    assert texts(written, "Mid") == ([(1, "m2"), (2, "m3")], [(1, "t2"), (2, "t3")])


def test_a_move_cut_by_the_bars_copied_goes_on_as_it_did(written) -> None:
    """Each value inside the copy is the one at the same place in A, though the points the moves run between are outside."""
    payload(copy(written, name="Mid", copy_bars=[2, 3]))
    events = named(exported(written), "Lead")

    def held(kind: str, control: int | None = None) -> list[tuple[int, int]]:
        return [(t, m.pitch if kind == "pitchwheel" else m.value) for t, m in events if m.type == kind and (control is None or m.control == control)]

    def at(values: list[tuple[int, Any]], tick: int) -> Any:
        return [value for t, value in values if t <= tick][-1]

    expression, bend = held("control_change", 11), held("pitchwheel")
    inside = range(0, 2 * BAR, 10)
    assert [at(expression, 4 * BAR + tick) for tick in inside] == [at(expression, BAR + tick) for tick in inside]
    # the bend starts inside, at 2:3:0 of A, and is cut where the copy ends
    started = range(960, 2 * BAR, 10)
    assert [at(bend, 4 * BAR + tick) for tick in started] == [at(bend, BAR + tick) for tick in started]
    state = written["store"].state
    times = time_map(state, song_layout(state))
    assert [times.bpm(4 * BAR + tick) for tick in inside] == [times.bpm(BAR + tick) for tick in inside]


def test_a_cut_move_reads_back_as_written_and_can_be_changed(written) -> None:
    payload(copy(written, name="Mid", copy_bars=[2, 3]))
    lead = clip(written, "Lead", "Mid")
    assert lead["controllers"][0]["points"] == [{"position": "1:1:0", "from": [-BAR, 20], "to": [2 * BAR, 110], "ticks": 2 * BAR}]
    assert lead["bend"][0]["points"] == [{"position": "1:3:0", "from": [0, 0], "to": [2 * BAR, 1.5], "ticks": 2 * BAR - 960}]
    assert error(tool(written, "write_clips", {"track": "Lead", "clips": [lead]}))["code"] == "NO_CHANGE"
    section = payload(tool(written, "get_state", {"detail": "section", "section": "Mid"}))
    assert section["tempo_map"] == [{"bar": 1, "from": [-BAR, 100], "to": [2 * BAR, 60], "ticks": 2 * BAR}]
    assert error(tool(written, "set_structure", {"sections": [{"name": "Mid", "tempo_map": section["tempo_map"]}]}))["code"] == "NO_CHANGE"
    lead["controllers"][0]["points"].append(["2:1:0", 64])  # a point of its own ends the move there
    payload(tool(written, "write_clips", {"track": "Lead", "clips": [lead]}))
    sent = [(t, m.value) for t, m in named(exported(written), "Lead") if m.type == "control_change" and m.control == 11 and t >= 5 * BAR]
    assert sent == [(5 * BAR, 64)]


def test_a_position_before_a_beat_keeps_its_time_on_the_copys_bars(empty) -> None:
    form = {"name": "A", "bars": 2, "time_sig": "6/8", "time_sig_changes": [{"bar": 2, "time_sig": "4/4"}]}
    payload(tool(empty, "set_structure", {"sections": [form], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{
        "section": "A", "kind": "notes", "notes": [{"position": "2:1:-300", "pitch": 60, "duration": "8n"}], "controllers": [{"controller": "expression", "points": [["2:1:-300", 64]]}]}]}))
    made = payload(copy(empty, name="One", copy_bars=[1, 1]))  # three quarters, in eighths
    assert "not_played" not in made
    lead, start = named(exported(empty), "Lead"), 1440 + BAR
    assert [t for t, m in lead if m.type == "note_on"] == [t for t, m in lead if m.type == "control_change" and m.control == 11] == [1140, start + 1140]
    one = clip(empty, "Lead", "One")
    assert one["notes"][0]["position"] == one["controllers"][0]["points"][0][0] == "1:5:180"


def test_a_copy_of_part_of_an_nrpn_curve_keeps_its_128ths(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    curve = {"nrpn": [1, 32], "points": [["1:1:0", 20], ["1:2:0", 35, "step"], ["3:1:0", 45.5]]}  # the one fraction is outside the bar copied
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "parameters": [curve]}]}))
    payload(copy(empty, name="One", copy_bars=[1, 1]))
    entered = [(t, m.control, m.value) for t, m in named(exported(empty), "Lead") if m.type == "control_change" and m.control in (6, 38)]
    first = [row for row in entered if row[0] < BAR]
    assert (20, 6, 20) in first and (20, 38, 80) in first
    assert [(t - 3 * BAR, control, value) for t, control, value in entered if t >= 3 * BAR] == first
    one = clip(empty, "Lead", "One")
    assert one["parameters"][0]["fine"] is True and "fine" not in clip(empty, "Lead", "A")["parameters"][0]
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [one]}))["code"] == "NO_CHANGE"


def test_copy_tracks_names_the_tracks_that_come_along(written) -> None:
    payload(copy(written, name="Beat", copy_tracks=["Kit"]))
    clips = written["store"].state["clips"]
    assert "Beat" in clips["Kit"] and "Beat" not in clips["Lead"]
    assert texts(written, "Beat") == ([(bar, f"m{bar}") for bar in range(1, 5)], [])  # the song's own entries are the section's
    payload(tool(written, "set_structure", {"sections": [{"name": "Form", "copy_of": "A", "copy_tracks": []}], "order": ["A", "Beat", "Form"]}))
    assert all("Form" not in by_section for by_section in written["store"].state["clips"].values())
    assert error(tool(written, "set_structure", {"sections": [{"name": "X", "copy_of": "A", "copy_tracks": ["Tuba"]}], "order": ["A", "X"]}))["code"] == "TRACK_MISSING"


def test_a_copy_that_would_write_in_a_locked_track_is_refused_whole(written) -> None:
    store = written["store"]
    store.append("human", "track_updated", {"track": "Kit", "owner": "human"})
    revision = store.latest_revision()
    refused = error(copy(written, name="A2"))
    assert (refused["code"], refused["where"]) == ("NOT_OWNER", "sections[0].copy_tracks") and "Kit" in refused["message"]
    assert store.latest_revision() == revision
    payload(copy(written, name="A2", copy_tracks=["Lead"]))  # the lead alone is the agent's to write
    store.append("human", "structure_set", {"sections": [{"name": "A3", "copy_of": "A"}], "order": ["A", "A2", "A3"]})  # the person's copy takes both
    assert "A3" in store.state["clips"]["Kit"]


def test_a_section_set_aside_can_be_copied_and_the_copy_plays(written) -> None:
    payload(tool(written, "set_structure", {"sections": [{"name": "B", "bars": 1}], "order": ["B"]}))
    payload(tool(written, "set_structure", {"sections": [{"name": "Again", "copy_of": "A", "copy_bars": [2, 2]}], "order": ["B", "Again"]}))
    assert [(t, m.note) for t, m in named(exported(written), "Lead") if m.type == "note_on"] == [(BAR, 74)]
    assert payload(tool(written, "get_state", {}))["set_aside"] == ["A"]


def test_a_track_end_and_tags_stay_where_they_are(written) -> None:
    payload(tool(written, "set_track", {"track": "Kit", "track_end": {"section": "A", "bar": 5}}))
    payload(tool(written, "create_tag", {"tag": "hook", "text": "this", "tracks": ["Lead"], "from_bar": 1, "to_bar": 1}))
    tags = payload(tool(written, "get_tags", {}))["tags"]
    made = payload(copy(written, name="A2", copy_tracks=["Lead"]))
    assert "track_ends_unmet" not in made
    midi = exported(written)
    assert [track(midi, i)[-1][0] for i in range(midi.track_count)] == [8 * BAR, 8 * BAR, 4 * BAR]
    assert payload(tool(written, "get_tags", {}))["tags"] == tags
    # a copy the kit plays in goes past its end, which the answer tells, and the file ends the track with its last event
    told = payload(tool(written, "set_structure", {"sections": [{"name": "A3", "copy_of": "A", "copy_tracks": ["Kit"]}], "order": ["A", "A2", "A3"]}))["track_ends_unmet"]
    assert [(row["track"], row["track_end"], row["event"]) for row in told] == [("Kit", "5:1:0", "notes[3] of section A3")]
    assert named(read_midi(export_bytes(written["store"].state).data), "Kit")[-1][0] == 11 * BAR + 240
