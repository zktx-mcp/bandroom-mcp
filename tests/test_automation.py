"""Curves in clips: controllers, pitch bend, channel pressure and release velocity, from the tool to the MIDI bytes."""

from __future__ import annotations


import pytest

from bandroom.dsl.automation import FILL, POINT, Curve, Point, sample
from bandroom.export.mix import mix_for
from bandroom.export.smf import export_bytes
from bandroom.midi.numbers import PAN, REVERB, SUSTAIN, VOLUME

from .conftest import error, payload, tool
from .midi_view import exported, track

EXPRESSION, MODULATION, BRIGHTNESS = 11, 1, 74


def build(song, instrument="Violin") -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": instrument}))


def write(song, clip: dict, section="A"):
    return tool(song, "write_clips", {"track": "Lead", "clips": [{"section": section, "kind": "notes", **clip}]})


def track_events(song) -> list:
    return track(exported(song), 1, meta=False)


def controller(song, number: int) -> list[tuple[int, int]]:
    return [(t, m.value) for t, m in track_events(song) if m.type == "control_change" and m.control == number]


NOTE = {"position": "1:1:0", "pitch": "E5", "duration": 1440, "velocity": 70}


def test_sampling_fills_between_points() -> None:
    def sampled(first: Point, last: Point) -> list[tuple]:
        return [one[:4] for one in sample(Curve("controller", 11, (first, last)))]

    # each value with where it comes from: a written point (here the last one was written first), or a step filled in on the move from one
    assert sampled(Point(0, 60, "linear", 1), Point(100, 110, "linear", 0)) == [
        (0, 60, POINT, 1), *((t, v, FILL, 1) for t, v in ((20, 70.0), (40, 80.0), (60, 90.0), (80, 100.0))), (100, 110, POINT, 0)]
    assert sampled(Point(0, 60, "step", 0), Point(100, 110, "step", 1)) == [(0, 60, POINT, 0), (100, 110, POINT, 1)]
    smooth = sampled(Point(0, 0, "smooth", 0), Point(100, 100, "smooth", 1))
    assert smooth[1][1] < 20 and smooth[-2][1] > 80 and smooth[3][1] > 50  # slow, fast, slow


def test_expression_curve_reaches_the_midi(empty) -> None:
    build(empty)
    written = payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["1:3:0", 110], ["2:1:0", 80]]}]}))
    assert written["written"][0]["automation"] == ["expression"]
    sent = controller(empty, EXPRESSION)
    assert sent[0] == (0, 60) and (960, 110) in sent and sent[-1] == (1920, 80)
    rising = [v for t, v in sent if t <= 960]
    assert rising == sorted(rising) and len(rising) > 20  # filled in, never repeating a value


def test_a_value_holds_until_something_else_is_written(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [NOTE], "controllers": [
        {"controller": "expression", "points": [["2:1:0", 40]]},
        {"controller": 74, "points": [["1:1:0", 30]]},
        {"controller": "volume", "points": [["2:4:0", 20]]},
    ]}))  # fmt: skip
    payload(write(empty, {"notes": [{"position": "1:1:0", "pitch": "C5", "duration": "1n"}]}, section="B"))
    # Only what is written goes out: neither the start of A nor B, which writes no automation, returns a value.
    assert controller(empty, EXPRESSION) == [(1920, 40)]
    assert controller(empty, BRIGHTNESS) == [(0, 30)]
    level = mix_for({"program": 40, "general_midi": True}).volume  # the violin's own, at the start of the track
    assert controller(empty, VOLUME) == [(0, level), (3360, 20)]
    assert not controller(empty, PAN)[1:] and not controller(empty, REVERB)[1:]


def test_a_curve_reaches_its_value_at_the_end_of_a_shortened_section(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "expression", "points": [["1:1:0", 40], ["2:1:0", 100]]}]}))
    payload(write(empty, {"notes": [], "controllers": [{"controller": "expression", "points": [["1:1:0", 20]]}]}, section="B"))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    sent = controller(empty, EXPRESSION)
    assert sent[0] == (0, 40) and sent[-2:] == [(1920, 100), (1920, 20)]  # it arrives at the end of A, then B starts with its own


def test_a_pedal_held_to_a_release_that_no_longer_plays_stays_down(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "sustain", "points": [["1:1:0", 127], ["2:1:0", 0]], "shape": "step"}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert controller(empty, SUSTAIN) == [(0, 127)]  # the release is in the bar that is out, not at the end of the one that plays
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert controller(empty, SUSTAIN) == [(0, 127), (1920, 0)]


def test_a_mix_level_is_there_for_a_note_that_sounds_before_the_curve_starts(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"volume": 52}}))
    for order, sent in ((2, [(0, 52), (0, 110)]), (0, [(0, 110)])):  # after the note, and before it
        payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "volume", "points": [["1:1:0", 110, None, order]]}]}))
        assert controller(empty, VOLUME) == sent


def test_key_pressure_follows_transposed_pitches_and_reports_out_of_range(empty) -> None:
    build(empty)
    payload(write(empty, {
        "notes": [{**NOTE, "pitch": 60}],
        "key_pressure": [{"pitch": pitch, "points": [["1:2:0", 90]]} for pitch in (60, 127)],
    }))
    changed = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "transpose": 1}]}))
    assert changed["not_played"] == ["Lead@A (transposed): key_pressure[1]"]
    assert [(t, m.note, m.value) for t, m in track_events(empty) if m.type == "polytouch"] == [(480, 61, 90)]


def test_a_key_bend_goes_beside_the_messages_and_changes_none_of_the_file(empty) -> None:
    build(empty)
    clip = {"notes": [{**NOTE, "pitch": 60}, {**NOTE, "pitch": 64}], "bend": [{"points": [["1:1:0", 0.5]]}]}
    payload(write(empty, clip))
    plain = export_bytes(empty["store"].state)
    curves = [{"pitch": pitch, "shape": "step", "points": [["1:1:0", 1], ["1:2:0", -2]]} for pitch in ("E4", 127)]
    written = payload(write(empty, {**clip, "key_bend": curves}))
    assert set(written["written"][0]["automation"]) == {"bend", "key_bend E4", "key_bend G9"}
    made = export_bytes(empty["store"].state)
    assert made.data == plain.data and [m.data for m in made.schedule] == [m.data for m in plain.schedule]
    assert (plain.beside, plain.not_in_file, made.not_in_file) == ([], [], ["Lead.key_bend"])
    # over the bend range of 2 semitones
    assert [(b.tick, b.bend) for b in made.beside if b.key == 64] == [(0, 4096), (480, -8192)]
    # the track's own bend ends every key's, so where both start it goes first, and the notes that start there after both
    opening = next(b.before for b in made.beside if b.key == 64)
    kinds = [(m.tick, m.data[0]) for m in made.schedule]
    assert (0, 0xE0) in kinds[:opening] and (0, 0x90) not in kinds[:opening]

    changed = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "transpose": 1}]}))
    assert changed["not_played"] == ["Lead@A (transposed): key_bend[1]"]
    assert [(b.tick, b.key) for b in export_bytes(empty["store"].state).beside] == [(0, 65), (480, 65)]


def test_a_key_bend_alone_puts_no_bend_of_the_whole_track_in_the_file(empty) -> None:
    # A bend message would be heard by whatever else a synthesizer moves by the track's bend.
    build(empty)
    clip = {"notes": [{**NOTE, "pitch": 64}]}
    payload(write(empty, clip))
    plain = export_bytes(empty["store"].state)
    payload(write(empty, {**clip, "key_bend": [{"pitch": "E4", "points": [["1:2:0", 1]]}]}))
    made = export_bytes(empty["store"].state)
    assert made.data == plain.data and not any(m.data[0] & 0xF0 == 0xE0 for m in made.schedule)
    assert [(b.tick, b.key, b.bend) for b in made.beside] == [(480, 64, 4096)]


def test_a_kept_note_whose_place_comes_back_out_of_range_is_not_returned(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [{**NOTE, "position": "2:1:0", "pitch": 127, "duration": "4n"}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "transpose": 1}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    # the place is there again, but the section has no pitch to play it at
    assert "Lead@A: notes[0]" not in back.get("returned", []) and "notes[0]" in str(back["not_played"])


def test_bend_and_pressure_and_release_velocity(empty) -> None:
    build(empty)
    payload(write(empty, {
        "notes": [{**NOTE, "release_velocity": 40}],
        "bend": [{"points": [["1:1:0", -1.0], ["1:1:120", 0]]}],
        "pressure": [{"points": [["1:3:0", 0], ["1:4:0", 90]], "shape": "smooth"}],
    }))  # fmt: skip
    events = track_events(empty)
    bends = [(t, m.pitch) for t, m in events if m.type == "pitchwheel" and t < 3840]
    assert bends[0] == (0, -4096) and bends[-1] == (120, 0) and len(bends) == 13  # a scoop from a semitone below, in 10-tick steps
    pressure = [(t, m.value) for t, m in events if m.type == "aftertouch" and t < 3840]
    # The smooth curve's last sample before its written end (89.544 at 1:3:460) rounds to 90; the written point at 1:4:0
    # is sent too, at its own tick, as every point a curve reads is.
    assert pressure[0] == (960, 0) and pressure[-1] == (1440, 90)
    assert [t for t, value in pressure if value == 90] == [1420, 1440]
    assert [m.velocity for t, m in events if m.type == "note_off" and t < 3840] == [40]


def test_the_pedal_is_the_written_one(empty) -> None:
    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": [NOTE]}))
    assert controller(empty, SUSTAIN) == []
    payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "sustain", "points": [["1:1:0", 127], ["2:3:0", 0]], "shape": "step"}]}))
    assert controller(empty, SUSTAIN) == [(0, 127), (2880, 0)]


@pytest.mark.parametrize(
    ("clip", "where"),
    [
        ({"controllers": [{"controller": "wobble", "points": [["1:1:0", 1]]}]}, "Lead@A.controllers[0].controller"),
        ({"controllers": [{"controller": 0, "points": [["1:1:0", 1]]}]}, "Lead@A.controllers[0].controller"),
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 128]]}]}, "Lead@A.controllers[0].points[0]"),
        ({"controllers": [{"controller": 11, "points": [["3:1:0", 9]]}]}, "Lead@A.controllers[0].points[0]"),
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 9]]}, {"controller": "expression", "points": [["1:2:0", 9]]}]}, "Lead@A.controllers[1]"),
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 9]], "shape": "wavy"}]}, "Lead@A.controllers[0].shape"),
        ({"parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 64]], "fine": 1}]}, "Lead@A.parameters[0].fine"),
        ({"pressure": [{"points": []}]}, "Lead@A.pressure[0].points"),
        ({"bend": {"points": [["1:1:0", 1]]}}, "Lead@A.bend"),
        ({"bend": [{"channel": 2, "points": [["1:1:0", 1]]}, {"channel": 2, "points": [["1:2:0", 0]]}]}, "Lead@A.bend[1]"),
        ({"bend": [{"channel": 17, "points": [["1:1:0", 1]]}]}, "Lead@A.bend[0].channel"),
        ({"notes": [{**NOTE, "port": 0}]}, "Lead@A.notes[0].port"),
        ({"notes": [{**NOTE, "release_velocity": 200}]}, "Lead@A.notes[0].release_velocity"),
        ({"notes": [{**NOTE, "release_velocity": -1}]}, "Lead@A.notes[0].release_velocity"),
    ],
)
def test_wrong_curves_are_refused_with_the_place(empty, clip, where) -> None:
    build(empty)
    revision = empty["store"].latest_revision()
    err = error(write(empty, {"notes": [NOTE], **clip}))
    assert err["code"] == "COMPILE_ERROR" and err["where"] == where
    assert empty["store"].latest_revision() == revision


def test_a_clip_reads_back_exactly_as_written(empty) -> None:
    build(empty)
    clip = {"section": "A", "kind": "notes", "notes": [{**NOTE, "release_velocity": 40, "lyric": "春\n"}],
            "controllers": [{"controller": "modulation", "points": [["1:2:240", 0], ["1:4:0", 50]], "shape": "smooth"}],
            "bend": [{"points": [["1:1:0", -0.5], ["1:1:60", 0]]}]}  # fmt: skip
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    back = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))
    assert back["clip"] == clip
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["automation"] == ["modulation", "bend"]
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["clips"]["Lead"]["automation"] == ["modulation", "bend"]
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "B", "track": "Lead"}))["clip"] is None
    # Sending the same clip back changes nothing, so nothing is recorded.
    before = empty["store"].latest_revision()
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [back["clip"]]}))["code"] == "NO_CHANGE"
    assert empty["store"].latest_revision() == before


def test_a_position_with_anything_after_it_is_refused(empty) -> None:
    build(empty)
    assert error(write(empty, {"notes": [{**NOTE, "position": "1:1:0\n"}]}))["code"] == "BAD_POSITION"
