"""Curves in clips: controllers, pitch bend, channel pressure and release velocity, from the tool to the MIDI bytes."""

from __future__ import annotations


import pytest

from bandroom.dsl.automation import Curve, sample
from bandroom.export.mix import PAN, PEDAL_GAP_TICKS as GAP, REVERB, SUSTAIN, VOLUME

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
    line = Curve("controller", 11, ((0, 60), (100, 110)), ("linear", "linear"))
    assert sample(line, 20) == [(0, 60), (20, 70.0), (40, 80.0), (60, 90.0), (80, 100.0), (100, 110)]
    assert sample(Curve("controller", 11, ((0, 60), (100, 110)), ("step", "step")), 20) == [(0, 60), (100, 110)]
    smooth = sample(Curve("controller", 11, ((0, 0), (100, 100)), ("smooth", "smooth")), 20)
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
    # Starts from 0 at the section start; a smooth curve reaches its last value a step early and does not repeat it.
    assert pressure[0] == (0, 0) and pressure[-1][1] == 90 and 1400 <= pressure[-1][0] <= 1440
    assert [value for _, value in pressure].count(90) == 1
    assert [m.velocity for t, m in events if m.type == "note_off" and t < 3840] == [40]


def test_a_sustain_curve_replaces_the_automatic_pedal(empty) -> None:
    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": [NOTE]}))
    automatic = [(t, v) for t, v in controller(empty, SUSTAIN) if t < 3840]
    assert automatic == [(0, 0), (GAP, 127), (1920, 0), (1920 + GAP, 127)]  # follows the chords C | G
    payload(write(empty, {"notes": [NOTE], "controllers": [{"controller": "sustain", "points": [["1:1:0", 127], ["2:3:0", 0]], "shape": "step"}]}))
    assert [(t, v) for t, v in controller(empty, SUSTAIN) if t < 3840] == [(0, 127), (2880, 0)]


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


def test_the_studio_gets_the_same_curves_as_the_midi(empty) -> None:
    from bandroom.core.views import timeline

    build(empty)
    payload(
        write(
            empty,
            {
                "notes": [NOTE],
                "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["1:3:0", 110], ["2:1:0", 80]]}],
                "bend": {"points": [["1:1:0", -1], ["1:2:0", 0]]},
                "pressure": {"points": [["1:1:0", 0], ["1:3:0", 90]], "shape": "step"},
            },
        )
    )
    automation = {c["name"]: c for c in timeline(empty["store"].state)["tracks"][0]["automation"]}
    assert list(automation) == ["expression", "bend", "pressure"]
    # Controllers: exactly the values in the file, in absolute ticks, both times the section plays.
    assert [tuple(p) for p in automation["expression"]["points"]] == controller(empty, EXPRESSION)
    assert (automation["expression"]["min"], automation["expression"]["max"]) == (0, 127)
    # Bend in semitones over the track's range.
    assert automation["bend"]["points"][0] == [0, -1.0] and (automation["bend"]["min"], automation["bend"]["max"]) == (-2, 2)
    assert [0, 0] in automation["pressure"]["points"] and [960, 90] in automation["pressure"]["points"]


def test_the_studio_shows_the_automatic_pedal_but_not_the_plain_mix(empty) -> None:
    from bandroom.core.views import timeline

    build(empty, instrument="Acoustic Grand Piano")
    payload(write(empty, {"notes": [NOTE]}))
    automation = timeline(empty["store"].state)["tracks"][0]["automation"]
    assert [(c["name"], c.get("automatic")) for c in automation] == [("sustain", True)]
    assert [tuple(p) for p in automation[0]["points"]] == controller(empty, SUSTAIN)
    # A track with notes only and no pedal has nothing to show.
    payload(tool(empty, "create_track", {"track": "Flute", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Flute", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))
    assert timeline(empty["store"].state)["tracks"][1]["automation"] == []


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
