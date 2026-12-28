"""Curves in clips: controllers, pitch bend, channel pressure and release velocity, from the tool to the MIDI bytes."""

from __future__ import annotations


import pytest

from bandroom.dsl.automation import FILL, POINT, Curve, sample
from bandroom.export.mix import PEDAL_GAP_TICKS as GAP
from bandroom.export.smf import export_bytes, sending
from bandroom.midi.numbers import PAN, REVERB, SUSTAIN, VOLUME

from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, track

EXPRESSION, MODULATION, BRIGHTNESS = 11, 1, 74


def build(song, instrument="Violin") -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": instrument}))


def write(song, clip: dict, section="A"):
    return tool(song, "write_clips", {"track": "Lead", "clips": [{"section": section, "kind": "notes", **clip}]})


def track_events(song) -> list:
    return track(exported(song), 1, meta=False)


def controller(song, number: int) -> list[tuple[int, int]]:
    return [(t, m.value) for t, m in track_events(song) if m.type == "control_change" and m.control == number]


NOTE = {"position": "1:1:0", "pitch": "E5", "duration": 1440, "velocity": 70}


def test_sampling_fills_between_points() -> None:
    line = Curve("controller", 11, ((0, 60), (100, 110)), ("linear", "linear"), (1, 0))  # written last point first
    # each value with where it comes from: a written point, or a step filled in on the move from one
    assert sample(line, 20) == [(0, 60, (POINT, 1)), *((t, v, (FILL, 1)) for t, v in ((20, 70.0), (40, 80.0), (60, 90.0), (80, 100.0))), (100, 110, (POINT, 0))]
    assert sample(Curve("controller", 11, ((0, 60), (100, 110)), ("step", "step"), (0, 1)), 20) == [(0, 60, (POINT, 0)), (100, 110, (POINT, 1))]
    smooth = sample(Curve("controller", 11, ((0, 0), (100, 100)), ("smooth", "smooth"), (0, 1)), 20)
    assert smooth[1][1] < 20 and smooth[-2][1] > 80 and smooth[3][1] > 50  # slow, fast, slow


def test_expression_curve_reaches_the_midi(empty) -> None:
    build(empty)
    written = payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["1:3:0", 110], ["2:1:0", 80]]}]}))
    assert written["written"][0]["automation"] == ["expression"]
    first_a = [(t, v) for t, v in controller(empty, EXPRESSION) if t < 3840]
    assert first_a[0] == (0, 60) and (960, 110) in first_a and first_a[-1] == (1920, 80)
    rising = [v for t, v in first_a if t <= 960]
    assert rising == sorted(rising) and len(rising) > 20  # filled in, never repeating a value
    # The second A plays the same curve; in between, B has no clip on this track.
    assert [(t - 5760, v) for t, v in controller(empty, EXPRESSION) if t >= 5760] == first_a


def test_controllers_return_to_default_at_each_section(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [NOTE], "controllers": [
        {"controller": "expression", "points": [["2:1:0", 40]]},
        {"controller": 74, "points": [["1:1:0", 30]]},
        {"controller": "volume", "points": [["2:4:0", 20]]},
    ]}))  # fmt: skip
    payload(write(empty, {"notes": [{"position": "1:1:0", "pitch": "C5", "duration": "1n"}]}, section="B"))
    # B sets nothing, so everything the track uses is back to its default when B starts (tick 3840).
    assert (3840, 127) in controller(empty, EXPRESSION)
    assert (3840, 64) in controller(empty, BRIGHTNESS)
    volume = controller(empty, VOLUME)
    assert volume[0][0] == 0 and (3840, volume[0][1]) in volume  # back to the track's mix level
    # A starts from the default too, until its own first point.
    assert controller(empty, EXPRESSION)[:2] == [(0, 127), (1920, 40)]
    assert controller(empty, BRIGHTNESS)[0] == (0, 30)  # a point on the first tick replaces the reset
    assert not controller(empty, PAN)[1:] and not controller(empty, REVERB)[1:]  # untouched controllers are left alone


def test_repeat_jump_restores_controller_and_known_parameter_values(empty) -> None:
    payload(tool(empty, "set_structure", {
        "sections": [{"name": "B", "bars": 1}, {"name": "A", "bars": 1}],
        "occurrences": new_occurrences("B", "A"),
        "occurrence_settings": [{"occurrence": {"last": "A"}, "repeat_bars": {"from_bar": 1, "to_bar": 1, "count": 2}}],
    }))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    payload(write(empty, {"notes": [NOTE], "parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 40]]}]}, section="B"))
    payload(write(empty, {
        "notes": [NOTE],
        "controllers": [{"controller": "expression", "points": [["1:2:0", 50]]}],
        "parameters": [{"nrpn": [1, 32], "points": [["1:2:0", 80]]}],
    }))
    assert controller(empty, EXPRESSION) == [(0, 127), (1920, 127), (2400, 50), (3840, 127), (4320, 50)]
    parameter = [(t, m.value) for t, m in track_events(empty) if m.type == "control_change" and m.control == 6]
    assert parameter == [(0, 40), (2400, 80), (3840, 40), (4320, 80)]


def test_key_pressure_follows_transposed_pitches_and_reports_out_of_range(empty) -> None:
    build(empty)
    payload(write(empty, {
        "notes": [{**NOTE, "pitch": 60}],
        "key_pressure": [{"pitch": pitch, "points": [["1:2:0", 90]]} for pitch in (60, 127)],
    }))
    changed = payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "transpose": 1}]}))
    id_ = changed["occurrences"][-1]["id"]
    assert changed["not_played"] == [f"Lead@A ({id_}): key_pressure[1]"]
    pressure = [(t, m.note) for t, m in track_events(empty) if m.type == "polytouch" and m.value == 90]
    assert pressure == [(480, 60), (480, 127), (6240, 61)]


def test_a_key_bend_goes_beside_the_messages_and_changes_none_of_the_file(empty) -> None:
    build(empty)
    clip = {"notes": [{**NOTE, "pitch": 60}, {**NOTE, "pitch": 64}], "bend": {"points": [["1:1:0", 0.5]]}}
    payload(write(empty, clip))
    plain = export_bytes(empty["store"].state)
    curves = [{"pitch": pitch, "shape": "step", "points": [["1:1:0", 1], ["1:2:0", -2]]} for pitch in ("E4", 127)]
    written = payload(write(empty, {**clip, "key_bend": curves}))
    assert set(written["written"][0]["automation"]) == {"bend", "key_bend E4", "key_bend G9"}
    made = export_bytes(empty["store"].state)
    assert made.data == plain.data and [m.data for m in made.schedule] == [m.data for m in plain.schedule]
    assert (plain.beside, plain.not_in_file, made.not_in_file) == ([], [], ["Lead.key_bend"])
    # over the bend range of 2 semitones, in each A
    assert [(b.tick, b.bend) for b in made.beside if b.key == 64] == [(0, 4096), (480, -8192), (5760, 4096), (6240, -8192)]
    # the track's own bend ends every key's, so where both start it goes first, and the notes that start there after both;
    # its return to rest where B starts ends the key's too
    opening = next(b.before for b in made.beside if b.key == 64)
    kinds = [(m.tick, m.data[0]) for m in made.schedule]
    assert (0, 0xE0) in kinds[:opening] and (0, 0x90) not in kinds[:opening] and (3840, 0xE0) in kinds

    changed = payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "transpose": 1}]}))
    assert changed["not_played"] == [f"Lead@A ({changed['occurrences'][-1]['id']}): key_bend[1]"]
    moved = export_bytes(empty["store"].state).beside
    assert [(b.tick, b.key) for b in moved if b.tick >= 5760] == [(5760, 65), (6240, 65)]


def test_a_key_bend_alone_puts_no_bend_of_the_whole_track_in_the_file(empty) -> None:
    # A bend message would be heard by whatever else a synthesizer moves by the track's bend, so each key returns by itself.
    build(empty)
    clip = {"notes": [{**NOTE, "pitch": 64}]}
    payload(write(empty, clip))
    plain = export_bytes(empty["store"].state)
    payload(write(empty, {**clip, "key_bend": [{"pitch": "E4", "points": [["1:2:0", 1]]}]}))
    made = export_bytes(empty["store"].state)
    assert made.data == plain.data and not any(m.data[0] & 0xF0 == 0xE0 for m in made.schedule)
    assert [(b.tick, b.key, b.bend) for b in made.beside] == [(0, 64, 0), (480, 64, 4096), (3840, 64, 0), (5760, 64, 0), (6240, 64, 4096)]


def test_a_kept_note_whose_place_comes_back_out_of_range_is_not_returned(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [{**NOTE, "position": "2:1:0", "pitch": 127, "duration": "4n"}]}))
    first = payload(tool(empty, "get_state"))["occurrences"][0]["id"]
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"id": first}, "transpose": 1}, {"occurrence": {"last": "A"}, "transpose": 1}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    # the place is there again in both visits, but neither has a pitch to play it at
    assert "Lead@A: notes[0]" not in back.get("returned", []) and "notes[0]" in str(back["not_played"])


def test_bend_and_pressure_and_release_velocity(empty) -> None:
    build(empty)
    payload(write(empty, {
        "notes": [{**NOTE, "release_velocity": 40}],
        "bend": {"points": [["1:1:0", -1.0], ["1:1:120", 0]]},
        "pressure": {"points": [["1:3:0", 0], ["1:4:0", 90]], "shape": "smooth"},
    }))  # fmt: skip
    events = track_events(empty)
    bends = [(t, m.pitch) for t, m in events if m.type == "pitchwheel" and t < 3840]
    assert bends[0] == (0, -4096) and bends[-1] == (120, 0) and len(bends) == 13  # a scoop from a semitone below, in 10-tick steps
    pressure = [(t, m.value) for t, m in events if m.type == "aftertouch" and t < 3840]
    # Starts from 0 at the section start. The smooth curve's last sample before its written end (89.544 at 1:3:460)
    # rounds to 90; the written point at 1:4:0 is sent too, at its own tick, as every point a curve reads is.
    assert pressure[0] == (0, 0) and pressure[-1] == (1440, 90)
    assert [t for t, value in pressure if value == 90] == [1420, 1440]
    assert [m.velocity for t, m in events if m.type == "note_off" and t < 3840] == [40]


def test_a_sustain_curve_replaces_the_automatic_pedal(empty) -> None:
    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": [NOTE]}))
    automatic = [(t, v) for t, v in controller(empty, SUSTAIN) if t < 3840]
    assert automatic == [(0, 0), (GAP, 127), (1920, 0), (1920 + GAP, 127)]  # follows the chords C | G
    def pedal_only() -> bool:  # what the studio's sustain lane is marked automatic by
        return sending(empty["store"].state).tracks["Lead"].automation.pedalled_without_curve

    assert pedal_only()
    payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "sustain", "points": [["1:1:0", 127], ["2:3:0", 0]], "shape": "step"}]}))
    assert [(t, v) for t, v in controller(empty, SUSTAIN) if t < 3840] == [(0, 127), (2880, 0)]
    assert not pedal_only()  # the pedal sent is the written one, though CC64 still moves


@pytest.mark.parametrize(
    ("clip", "where"),
    [
        ({"controllers": [{"controller": "wobble", "points": [["1:1:0", 1]]}]}, "Lead@A.controllers[0].controller"),
        ({"controllers": [{"controller": 0, "points": [["1:1:0", 1]]}]}, "Lead@A.controllers[0].controller"),
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 128]]}]}, "Lead@A.controllers[0].points[0]"),
        ({"controllers": [{"controller": 11, "points": [["3:1:0", 9]]}]}, "Lead@A.controllers[0].points[0]"),
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 9]]}, {"controller": "expression", "points": [["1:2:0", 9]]}]}, "Lead@A.controllers[1]"),
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 9]], "shape": "wavy"}]}, "Lead@A.controllers[0].shape"),
        ({"pressure": {"points": []}}, "Lead@A.pressure.points"),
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
            "bend": {"points": [["1:1:0", -0.5], ["1:1:60", 0]]}}  # fmt: skip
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


def test_balance_returns_to_the_centre(empty) -> None:
    build(empty)
    payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": 8, "points": [["1:2:0", 64], ["2:1:0", 70]]}]}))
    balance = controller(empty, 8)
    assert balance[0] == (0, 64) and (3840, 64) in balance  # at the start, and again where B starts


def test_an_empty_clip_gets_no_automatic_pedal(empty) -> None:
    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": []}))
    assert controller(empty, SUSTAIN) == []


def test_a_position_with_anything_after_it_is_refused(empty) -> None:
    build(empty)
    assert error(write(empty, {"notes": [{**NOTE, "position": "1:1:0\n"}]}))["code"] == "BAD_POSITION"
