"""The song's reverb and chorus: from the tool to the system exclusive bytes."""

from __future__ import annotations

import io

import mido

from bandroom.core.state import state_hash
from bandroom.export.effects import effect_messages, gs_data
from bandroom.export.smf import export_bytes

from .test_server import error, payload, tool
from .test_write_tools import empty  # noqa: F401


def sysex(song) -> list[tuple[int, ...]]:
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(song["store"].state).data), charset="utf-8")
    return [m.data for m in midi.tracks[0] if m.type == "sysex"]


def test_gs_message_bytes() -> None:
    # Roland GS "data set": maker 41, device 10, model 42, command 12, address 40 01 30, value, checksum.
    assert gs_data(0x30, 4) == [0x41, 0x10, 0x42, 0x12, 0x40, 0x01, 0x30, 0x04, 0x0B]
    assert sum(gs_data(0x34, 90)[4:]) % 128 == 0  # address, value and checksum add up to a multiple of 128
    assert effect_messages(None) == [] and effect_messages({}) == []


def test_a_song_without_effects_is_unchanged(empty) -> None:  # noqa: F811
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}]}))
    assert sysex(empty) == []
    assert payload(tool(empty, "get_state"))["effects"] == {"reverb": {"type": "hall2"}, "chorus": {"type": "chorus3"}}
    assert "effects" not in empty["store"].state


def test_effects_reach_the_midi_type_first(empty) -> None:  # noqa: F811
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}]}))
    untouched = state_hash(empty["store"].state)
    made = payload(tool(empty, "set_effects", {"reverb": {"time": 90, "type": "hall1", "level": 70}, "chorus": {"type": "chorus2"}}))
    assert made["effects"] == {"reverb": {"type": "hall1", "time": 90, "level": 70}, "chorus": {"type": "chorus2"}}
    # The type goes first (it resets the rest), then the settings; the reverb before the chorus.
    assert sysex(empty) == [tuple(gs_data(0x30, 3)), tuple(gs_data(0x33, 70)), tuple(gs_data(0x34, 90)), tuple(gs_data(0x38, 1))]
    # Only what changes is recorded, and the rest stays.
    changed = payload(tool(empty, "set_effects", {"reverb": {"time": 110, "damping": 5}}))
    assert changed["effects"]["reverb"] == {"type": "hall1", "time": 110, "level": 70, "damping": 5}
    assert error(tool(empty, "set_effects", {"reverb": {"time": 110}}))["code"] == "NO_CHANGE"
    # null returns one setting to the type's own; reset returns a whole effect to the default.
    assert payload(tool(empty, "set_effects", {"reverb": {"level": None}}))["effects"]["reverb"] == {"type": "hall1", "time": 110, "damping": 5}
    back = payload(tool(empty, "set_effects", {"reset": ["reverb", "chorus"]}))
    assert back["effects"] == {"reverb": {"type": "hall2"}, "chorus": {"type": "chorus3"}}
    assert sysex(empty) == [] and state_hash(empty["store"].state) != untouched  # the seq moved on...
    assert "effects" not in empty["store"].state  # ...but nothing about effects is left in the state


def test_wrong_effects_are_refused(empty) -> None:  # noqa: F811
    payload(tool(empty, "set_skeleton", {"sections": [{"name": "A", "bars": 2}]}))
    seq = empty["store"].latest_seq()
    for args, where in (
        ({"reverb": {"type": "cathedral"}}, "reverb.type"),
        ({"reverb": {"time": 128}}, "reverb.time"),
        ({"reverb": {"damping": 8}}, "reverb.damping"),
        ({"reverb": {"rate": 10}}, "reverb"),
        ({"chorus": {"type": "hall1"}}, "chorus.type"),
        ({"chorus": {"depth": -1}}, "chorus.depth"),
    ):
        err = error(tool(empty, "set_effects", args))
        assert (err["code"], err["where"]) == ("BAD_EFFECT", where), args
    assert "room1" in error(tool(empty, "set_effects", {"reverb": {"type": "cathedral"}}))["hint"]
    assert error(tool(empty, "set_effects", {"reset": ["delay"]}))["code"] == "BAD_EFFECT"
    assert error(tool(empty, "set_effects", {}))["code"] == "NO_CHANGE"
    assert empty["store"].latest_seq() == seq
