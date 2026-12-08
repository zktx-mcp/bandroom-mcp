"""Curves in clips: controllers, pitch bend, channel pressure and release velocity, from the tool to the MIDI bytes."""

from __future__ import annotations

import io

import mido
import pytest

from bandroom.dsl.curves import Curve, sample
from bandroom.export.mix import PAN, REVERB, SUSTAIN, VOLUME
from bandroom.export.smf import export_bytes

from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401

EXPRESSION, MODULATION, BRIGHTNESS = 11, 1, 74


def build(song, instrument="Violin") -> None:
    payload(tool(song, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "harmony": {"A": "C | G"}}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": instrument}))


def write(song, clip: dict, section="A"):
    return tool(song, "write_clips", {"track": "Lead", "clips": [{"section": section, "kind": "notes", **clip}]})


def track_events(song) -> list[tuple[int, mido.Message]]:
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(song["store"].state).data), charset="utf-8")
    tick, out = 0, []
    for message in midi.tracks[1]:
        tick += message.time
        if not message.is_meta:
            out.append((tick, message))
    return out


def controller(song, number: int) -> list[tuple[int, int]]:
    return [(t, m.value) for t, m in track_events(song) if m.type == "control_change" and m.control == number]


NOTE = {"at": "1:1:0", "pitch": "E5", "dur": 1440, "vel": 70}


def test_sampling_fills_between_points() -> None:
    line = Curve("control", 11, ((0, 60), (100, 110)), "linear")
    assert sample(line, 20) == [(0, 60), (20, 70.0), (40, 80.0), (60, 90.0), (80, 100.0), (100, 110)]
    assert sample(Curve("control", 11, ((0, 60), (100, 110)), "step"), 20) == [(0, 60), (100, 110)]
    smooth = sample(Curve("control", 11, ((0, 0), (100, 100)), "smooth"), 20)
    assert smooth[1][1] < 20 and smooth[-2][1] > 80 and smooth[3][1] > 50  # slow, fast, slow


def test_expression_curve_reaches_the_midi(empty) -> None:  # noqa: F811
    build(empty)
    written = payload(write(empty, {"notes": [NOTE], "controls": [{"control": "expression", "points": [["1:1:0", 60], ["1:3:0", 110], ["2:1:0", 80]]}]}))
    assert written["written"][0]["curves"] == ["expression"]
    first_a = [(t, v) for t, v in controller(empty, EXPRESSION) if t < 3840]
    assert first_a[0] == (0, 60) and (960, 110) in first_a and first_a[-1] == (1920, 80)
    rising = [v for t, v in first_a if t <= 960]
    assert rising == sorted(rising) and len(rising) > 20  # filled in, never repeating a value
    # The second A plays the same curve; in between, B has no clip on this track.
    assert [(t - 5760, v) for t, v in controller(empty, EXPRESSION) if t >= 5760] == first_a


def test_controllers_return_to_default_at_each_section(empty) -> None:  # noqa: F811
    build(empty)
    payload(write(empty, {"notes": [NOTE], "controls": [
        {"control": "expression", "points": [["2:1:0", 40]]},
        {"control": 74, "points": [["1:1:0", 30]]},
        {"control": "volume", "points": [["2:4:0", 20]]},
    ]}))  # fmt: skip
    payload(write(empty, {"notes": [{"at": "1:1:0", "pitch": "C5", "dur": "1n"}]}, section="B"))
    # B sets nothing, so everything the track uses is back to its default when B starts (tick 3840).
    assert (3840, 127) in controller(empty, EXPRESSION)
    assert (3840, 64) in controller(empty, BRIGHTNESS)
    volume = controller(empty, VOLUME)
    assert volume[0][0] == 0 and (3840, volume[0][1]) in volume  # back to the track's mix level
    # A starts from the default too, until its own first point.
    assert controller(empty, EXPRESSION)[:2] == [(0, 127), (1920, 40)]
    assert controller(empty, BRIGHTNESS)[0] == (0, 30)  # a point on the first tick replaces the reset
    assert not controller(empty, PAN)[1:] and not controller(empty, REVERB)[1:]  # untouched controllers are left alone


def test_bend_and_pressure_and_release_velocity(empty) -> None:  # noqa: F811
    build(empty)
    payload(write(empty, {
        "notes": [{**NOTE, "off_vel": 40}],
        "bend": {"points": [["1:1:0", -1.0], ["1:1:120", 0]]},
        "pressure": {"points": [["1:3:0", 0], ["1:4:0", 90]], "shape": "smooth"},
    }))  # fmt: skip
    events = track_events(empty)
    bends = [(t, m.pitch) for t, m in events if m.type == "pitchwheel" and t < 3840]
    assert bends[0] == (0, -4096) and bends[-1] == (120, 0) and len(bends) == 13  # a scoop from a semitone below, in 10-tick steps
    pressure = [(t, m.value) for t, m in events if m.type == "aftertouch" and t < 3840]
    # Starts from 0 at the section start; a smooth curve reaches its last value a step early and does not repeat it.
    assert pressure[0] == (0, 0) and pressure[-1][1] == 90 and 1400 <= pressure[-1][0] <= 1440
    assert [m.velocity for t, m in events if m.type == "note_off" and t < 3840] == [40]
    too_wide = error(write(empty, {"notes": [NOTE], "bend": {"points": [["1:1:0", 5]]}}))
    assert too_wide["code"] == "COMPILE_ERROR" and too_wide["where"] == "Lead@A.bend" and "2" in too_wide["hint"]


def test_a_sustain_curve_replaces_the_automatic_pedal(empty) -> None:  # noqa: F811
    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": [NOTE]}))
    automatic = [(t, v) for t, v in controller(empty, SUSTAIN) if t < 3840]
    assert automatic == [(0, 0), (30, 127), (1920, 0), (1950, 127)]  # follows the harmony C | G
    payload(write(empty, {"notes": [NOTE], "controls": [{"control": "sustain", "points": [["1:1:0", 127], ["2:3:0", 0]], "shape": "step"}]}))
    assert [(t, v) for t, v in controller(empty, SUSTAIN) if t < 3840] == [(0, 127), (2880, 0)]


@pytest.mark.parametrize(
    ("clip", "where"),
    [
        ({"controls": [{"control": "wobble", "points": [["1:1:0", 1]]}]}, "Lead@A.controls[0].control"),
        ({"controls": [{"control": 0, "points": [["1:1:0", 1]]}]}, "Lead@A.controls[0].control"),
        ({"controls": [{"control": 11, "points": [["1:1:0", 128]]}]}, "Lead@A.controls[0].points[0]"),
        ({"controls": [{"control": 11, "points": [["2:1:0", 9], ["1:1:0", 9]]}]}, "Lead@A.controls[0].points[1]"),
        ({"controls": [{"control": 11, "points": [["3:1:0", 9]]}]}, "Lead@A.controls[0].points[0]"),
        ({"controls": [{"control": 11, "points": [["1:1:0", 9]]}, {"control": "expression", "points": [["1:2:0", 9]]}]}, "Lead@A.controls[1]"),
        ({"controls": [{"control": 11, "points": [["1:1:0", 9]], "shape": "wavy"}]}, "Lead@A.controls[0].shape"),
        ({"pressure": {"points": []}}, "Lead@A.pressure.points"),
        ({"notes": [{**NOTE, "off_vel": 200}]}, "Lead@A.notes[0].off_vel"),
    ],
)
def test_wrong_curves_are_refused_with_the_place(empty, clip, where) -> None:  # noqa: F811
    build(empty)
    seq = empty["store"].latest_seq()
    err = error(write(empty, {"notes": [NOTE], **clip}))
    assert err["code"] == "COMPILE_ERROR" and err["where"] == where
    assert empty["store"].latest_seq() == seq


def test_a_clip_reads_back_exactly_as_written(empty) -> None:  # noqa: F811
    build(empty)
    clip = {"section": "A", "kind": "notes", "notes": [{**NOTE, "off_vel": 40, "lyric": "春\n"}],
            "controls": [{"control": "modulation", "points": [["1:2:240", 0], ["1:4:0", 50]], "shape": "smooth"}],
            "bend": {"points": [["1:1:0", -0.5], ["1:1:60", 0]]}}  # fmt: skip
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    back = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))
    assert back["clip"] == clip
    assert payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["curves"] == ["modulation", "bend"]
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["clips"]["Lead"]["curves"] == ["modulation", "bend"]
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "B", "track": "Lead"}))["clip"] is None
    # Sending the same clip back changes nothing in the music.
    before = export_bytes(empty["store"].state).data
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [back["clip"]]}))
    assert export_bytes(empty["store"].state).data == before


def test_the_screen_gets_the_same_curves_as_the_midi(empty) -> None:  # noqa: F811
    from bandroom.core.views import timeline

    build(empty)
    payload(
        write(
            empty,
            {
                "notes": [NOTE],
                "controls": [{"control": "expression", "points": [["1:1:0", 60], ["1:3:0", 110], ["2:1:0", 80]]}],
                "bend": {"points": [["1:1:0", -1], ["1:2:0", 0]]},
                "pressure": {"points": [["1:1:0", 0], ["1:3:0", 90]], "shape": "step"},
            },
        )
    )
    curves = {c["name"]: c for c in timeline(empty["store"].state)["tracks"][0]["curves"]}
    assert list(curves) == ["expression", "bend", "pressure"]
    # Controllers: exactly the values in the file, in absolute ticks, both times the section plays.
    assert [tuple(p) for p in curves["expression"]["points"]] == controller(empty, EXPRESSION)
    assert (curves["expression"]["min"], curves["expression"]["max"]) == (0, 127)
    # Bend in semitones over the track's range.
    assert curves["bend"]["points"][0] == [0, -1.0] and (curves["bend"]["min"], curves["bend"]["max"]) == (-2, 2)
    assert [0, 0] in curves["pressure"]["points"] and [960, 90] in curves["pressure"]["points"]


def test_the_screen_shows_the_automatic_pedal_but_not_the_plain_mix(empty) -> None:  # noqa: F811
    from bandroom.core.views import timeline

    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": [NOTE]}))
    curves = timeline(empty["store"].state)["tracks"][0]["curves"]
    assert [(c["name"], c.get("automatic")) for c in curves] == [("sustain", True)]
    assert [tuple(p) for p in curves[0]["points"]] == controller(empty, SUSTAIN)
    # A track with notes only and no pedal has nothing to show.
    payload(tool(empty, "create_track", {"track": "Flute", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Flute", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))
    assert timeline(empty["store"].state)["tracks"][1]["curves"] == []
