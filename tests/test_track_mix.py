"""A track's own mix levels and pitch-bend range, from the tools to the MIDI bytes."""

from __future__ import annotations

import io

import mido

from bandroom.core.state import state_hash
from bandroom.export.mix import CHORUS, PAN, REVERB, VOLUME
from bandroom.export.smf import export_bytes

from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401

NOTE = {"at": "1:1:0", "pitch": "E4", "dur": 1440, "vel": 70}


def build(song) -> None:
    payload(tool(song, "set_skeleton", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}]}))


def messages(song, track=1) -> list[tuple[int, mido.Message]]:
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(song["store"].state).data), charset="utf-8")
    tick, out = 0, []
    for message in midi.tracks[track]:
        tick += message.time
        if not message.is_meta:
            out.append((tick, message))
    return out


def at_start(song, track=1) -> dict[int, int]:
    return {m.control: m.value for t, m in messages(song, track) if t == 0 and m.type == "control_change"}


def test_a_track_plays_with_its_own_levels(empty) -> None:  # noqa: F811
    build(empty)
    made = payload(tool(empty, "create_track", {"track": "Strings", "instrument": "String Ensemble 1", "mix": {"volume": 78, "pan": 40}}))
    # What it plays with: its own volume and pan, the family's reverb, no chorus.
    assert made["mix"] == {"volume": 78, "pan": 40, "reverb": 70, "chorus": 0} and made["mix_set_here"] == ["pan", "volume"]
    assert at_start(empty) == {VOLUME: 78, PAN: 40, REVERB: 70}
    changed = payload(tool(empty, "set_track", {"track": "Strings", "mix": {"reverb": 90, "chorus": 24}}))
    assert changed["mix"] == {"volume": 78, "pan": 40, "reverb": 90, "chorus": 24}
    assert at_start(empty) == {VOLUME: 78, PAN: 40, REVERB: 90, CHORUS: 24}
    assert payload(tool(empty, "get_state"))["tracks"][0]["mix"] == changed["mix"]
    # null gives a level back to the instrument's default; the others stay.
    back = payload(tool(empty, "set_track", {"track": "Strings", "mix": {"pan": None, "chorus": None}}))
    assert back["mix"] == {"volume": 78, "pan": 64, "reverb": 90, "chorus": 0} and back["mix_set_here"] == ["reverb", "volume"]
    assert at_start(empty) == {VOLUME: 78, PAN: 64, REVERB: 90}


def test_a_track_without_settings_is_stored_as_before(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))
    track = empty["store"].state["tracks"]["Piano"]
    assert "mix" not in track and "bend_range" not in track
    before = state_hash(empty["store"].state)
    assert error(tool(empty, "set_track", {"track": "Piano", "mix": {"volume": None}}))["code"] == "NO_CHANGE"
    assert state_hash(empty["store"].state) == before


def test_mix_curves_return_to_the_tracks_own_level(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "create_track", {"track": "Pad", "instrument": "Pad 2 (warm)", "mix": {"volume": 60}}))
    fade = {"section": "A", "kind": "notes", "notes": [NOTE], "controls": [{"control": "volume", "points": [["1:1:0", 60], ["2:4:0", 10]]}]}
    payload(tool(empty, "write_clips", {"track": "Pad", "clips": [fade, {"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    volume = [(t, m.value) for t, m in messages(empty) if m.type == "control_change" and m.control == VOLUME]
    assert volume[0] == (0, 60) and min(v for _, v in volume) == 10
    assert volume[-1] == (3840, 60)  # section B starts from the track's own level again


def test_bend_range_widens_bends_and_is_sent_to_the_synth(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    dive = {"section": "A", "kind": "notes", "notes": [NOTE], "bend": {"points": [["1:1:0", 0], ["1:3:0", -7]]}}
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [dive]}))["code"] == "COMPILE_ERROR"
    assert payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 12}))["bend_range"] == 12
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [dive]}))
    events = messages(empty)
    # Registered parameter 0 (bend range): select, 12 semitones, 0 cents, deselect; in this order, before the mix.
    setup = [(m.control, m.value) for t, m in events if t == 0 and m.type == "control_change"][:6]
    assert setup == [(101, 0), (100, 0), (6, 12), (38, 0), (101, 127), (100, 127)]
    bends = [m.pitch for _, m in events if m.type == "pitchwheel"]
    assert bends[0] == 0 and bends[-1] == round(-7 / 12 * 8192)
    # The range cannot shrink below a bend that is already written.
    err = error(tool(empty, "set_track", {"track": "Lead", "bend_range": 5}))
    assert err["code"] == "BEND_TOO_WIDE" and "Lead@A" in err["message"]
    assert payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 7}))["bend_range"] == 7


def test_wrong_settings_are_refused(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    seq = empty["store"].latest_seq()
    for args, code, where in (
        ({"mix": {"volume": 128}}, "BAD_MIX", "mix.volume"),
        ({"mix": {"loudness": 90}}, "BAD_MIX", "mix"),
        ({"bend_range": 0}, "BAD_BEND_RANGE", "bend_range"),
        ({"bend_range": 25}, "BAD_BEND_RANGE", "bend_range"),
    ):
        err = error(tool(empty, "set_track", {"track": "Lead", **args}))
        assert (err["code"], err["where"]) == (code, where)
    assert error(tool(empty, "create_track", {"track": "Bass", "instrument": 33, "mix": {"pan": -1}}))["code"] == "BAD_MIX"
    assert empty["store"].latest_seq() == seq and "gm.electric_bass_finger" not in empty["store"].state["palette"]
