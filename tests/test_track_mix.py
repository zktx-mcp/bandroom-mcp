"""A track's own mix settings and pitch-bend range, from the tools to the MIDI bytes."""

from __future__ import annotations

from bandroom.core.state import state_hash
from bandroom.export.mix import mix_for
from bandroom.midi.numbers import CHORUS, PAN, REVERB, VOLUME

from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, track

NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 1440, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")}))


def messages(song, index=1) -> list:
    return track(exported(song), index, meta=False)


def at_start(song, track=1) -> dict[int, int]:
    return {m.control: m.value for t, m in messages(song, track) if t == 0 and m.type == "control_change" and m.control not in (0, 32)}  # mix, not the bank select


def test_a_track_plays_with_its_own_mix(empty) -> None:
    build(empty)
    made = payload(tool(empty, "create_track", {"track": "Strings", "instrument": "String Ensemble 1", "mix": {"volume": 78, "pan": 40}}))
    # What it plays with: its own volume and pan, the instrument's reverb, no chorus.
    strings = mix_for({"program": 48})
    assert made["mix"] == {"volume": 78, "pan": 40, "reverb": strings.reverb, "chorus": 0, "delay": 0} and made["own_mix"] == ["pan", "volume"]
    assert at_start(empty) == {VOLUME: 78, PAN: 40, REVERB: strings.reverb}
    changed = payload(tool(empty, "set_track", {"track": "Strings", "mix": {"reverb": 90, "chorus": 24}}))
    assert changed["mix"] == {"volume": 78, "pan": 40, "reverb": 90, "chorus": 24, "delay": 0}
    assert at_start(empty) == {VOLUME: 78, PAN: 40, REVERB: 90, CHORUS: 24}
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Strings"}))["mix"] == changed["mix"]
    # null gives a setting back to the instrument's default; the others stay.
    back = payload(tool(empty, "set_track", {"track": "Strings", "mix": {"pan": None, "chorus": None}}))
    assert back["mix"] == {"volume": 78, "pan": strings.pan, "reverb": 90, "chorus": 0, "delay": 0} and back["own_mix"] == ["reverb", "volume"]
    assert at_start(empty) == {VOLUME: 78, PAN: strings.pan, REVERB: 90}


def test_a_track_without_its_own_settings_plays_its_instruments(empty) -> None:
    build(empty)
    assert payload(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))["own_mix"] == []
    before = state_hash(empty["store"].state)
    assert error(tool(empty, "set_track", {"track": "Piano", "mix": {"volume": None}}))["code"] == "NO_CHANGE"  # already the instrument's
    assert error(tool(empty, "set_track", {"track": "Piano", "bend_range": 2}))["code"] == "NO_CHANGE"  # already the standard range
    assert state_hash(empty["store"].state) == before


def test_mix_curves_return_to_the_tracks_own_mix(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Pad", "instrument": "Pad 2 (warm)", "mix": {"volume": 60}}))
    fade = {"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [{"controller": "volume", "points": [["1:1:0", 60], ["2:4:0", 10]]}]}
    payload(tool(empty, "write_clips", {"track": "Pad", "clips": [fade, {"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    volume = [(t, m.value) for t, m in messages(empty) if m.type == "control_change" and m.control == VOLUME]
    assert volume[0] == (0, 60) and min(v for _, v in volume) == 10
    assert volume[-1] == (3840, 60)  # section B starts from the track's own mix again


def test_bend_range_widens_bends_and_is_sent_to_the_synth(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    dive = {"section": "A", "kind": "notes", "notes": [NOTE], "bend": {"points": [["1:1:0", 0], ["1:3:0", -7]]}}
    too_wide = error(tool(empty, "write_clips", {"track": "Lead", "clips": [dive]}))
    assert (too_wide["code"], too_wide["where"]) == ("BEND_TOO_WIDE", "Lead@A.bend")
    assert "set_track" in too_wide["hint"] and "bend_range" in too_wide["hint"]  # how to widen it
    widened = payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 12}))["bend_range"]
    assert widened == 12 and type(widened) is int  # a number is recorded as it was sent
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [dive]}))
    events = messages(empty)
    # Registered parameter 0 (bend range): select, 12 semitones, 0 cents, deselect; in this order, before the mix.
    setup = [(m.control, m.value) for t, m in events if t == 0 and m.type == "control_change" and m.control not in (0, 32)][:6]
    assert setup == [(101, 0), (100, 0), (6, 12), (38, 0), (101, 127), (100, 127)]
    bends = [m.pitch for t, m in events if m.type == "pitchwheel" and t < 3840]  # section A; B starts back at rest
    assert bends[0] == 0 and bends[-1] == round(-7 / 12 * 8192)
    # The range cannot shrink below a bend that is already written.
    err = error(tool(empty, "set_track", {"track": "Lead", "bend_range": 5}))
    assert err["code"] == "BEND_TOO_WIDE" and "Lead@A" in err["message"]
    assert payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 7}))["bend_range"] == 7


def test_any_bend_range_a_midi_file_sets_is_sent(empty) -> None:
    """RPN 0 carries semitones (MSB, 0-127) and cents (LSB): 48 is the usual range of MPE notes; 0 turns bending off."""
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin", "bend_range": 48.5}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": {"points": [["1:1:0", 0], ["2:1:0", 36]]}}]}))
    rpn = [(m.control, m.value) for t, m in messages(empty) if t == 0 and m.type == "control_change" and m.control in (6, 38)][:2]
    assert rpn == [(6, 48), (38, 50)]
    assert max(m.pitch for _, m in messages(empty) if m.type == "pitchwheel") == round(36 / 48.5 * 8192)
    assert error(tool(empty, "set_track", {"track": "Lead", "bend_range": 0}))["code"] == "BEND_TOO_WIDE"  # the bend is written
    payload(tool(empty, "create_track", {"track": "Flat", "instrument": "Flute", "bend_range": 0}))
    payload(tool(empty, "write_clips", {"track": "Flat", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": {"points": [["1:1:0", 0]]}}]}))
    assert error(tool(empty, "write_clips", {"track": "Flat", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": {"points": [["1:1:0", 0.5]]}}]}))["code"] == "BEND_TOO_WIDE"


def test_wrong_settings_are_refused(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    revision = empty["store"].latest_revision()
    for args, code, where in (
        ({"mix": {"volume": 128}}, "BAD_MIX", "mix.volume"),
        ({"mix": {"loudness": 90}}, "BAD_MIX", "mix"),
        ({"bend_range": -1}, "BAD_BEND_RANGE", "bend_range"),
        ({"bend_range": 128}, "BAD_BEND_RANGE", "bend_range"),  # RPN 0 holds up to 127 semitones 99 cents
        ({"bend_range": 2.004}, "BAD_BEND_RANGE", "bend_range"),  # finer than a cent: the file could not send it
        ({"bend_range": 2.000000001}, "BAD_BEND_RANGE", "bend_range"),
        ({"bend_range": 1e-9}, "BAD_BEND_RANGE", "bend_range"),
    ):
        err = error(tool(empty, "set_track", {"track": "Lead", **args}))
        assert (err["code"], err["where"]) == (code, where)
    assert error(tool(empty, "create_track", {"track": "Bass", "instrument": 33, "mix": {"pan": -1}}))["code"] == "BAD_MIX"
    assert empty["store"].latest_revision() == revision and "gm.electric_bass_finger" not in empty["store"].state["library"]
