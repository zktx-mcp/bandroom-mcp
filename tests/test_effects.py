"""The song's effects (reverb, chorus, delay, equalizer): from the tool to the system exclusive bytes."""

from __future__ import annotations


from bandroom.core.state import state_hash
from bandroom.export.effects import effect_messages
from bandroom.export.system_exclusive import gs_data

from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, track


DEFAULTS = {"reverb": {"type": "hall2"}, "chorus": {"type": "chorus3"}, "delay": {"type": "delay1"}, "eq": {}}


def patch(address: int, value: int) -> list[int]:
    """A GS data set for patch parameter 40 01 <address> (reverb, chorus, delay)."""
    return gs_data((0x40, 0x01, address), value)


def sysex(song) -> list[tuple[int, ...]]:
    return [m.data for _, m in track(exported(song), 0) if m.type == "sysex"]


def test_gs_message_bytes() -> None:
    # Roland GS "data set": maker 41, device 10, model 42, command 12, address 40 01 30, value, checksum.
    assert effect_messages({"reverb": {"type": "hall2"}}) == [[0x41, 0x10, 0x42, 0x12, 0x40, 0x01, 0x30, 0x04, 0x0B]]
    assert sum(effect_messages({"reverb": {"time": 90}})[0][4:]) % 128 == 0  # address, value and checksum add up to a multiple of 128
    assert effect_messages(None) == [] and effect_messages({}) == []


def test_a_song_without_effects_writes_no_sysex_and_reads_the_defaults(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    assert sysex(empty) == []
    assert payload(tool(empty, "get_state", {"detail": "song"}))["effects"] == DEFAULTS


def test_effects_reach_the_midi_type_first(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    untouched = state_hash({**empty["store"].state, "revision": 0})
    made = payload(tool(empty, "set_effects", {"reverb": {"time": 90, "type": "hall1", "level": 70}, "chorus": {"type": "chorus2"}}))
    assert made["effects"] == {**DEFAULTS, "reverb": {"type": "hall1", "time": 90, "level": 70}, "chorus": {"type": "chorus2"}}
    # The type goes first (it resets the rest), then the settings; the reverb before the chorus.
    assert sysex(empty) == [tuple(patch(0x30, 3)), tuple(patch(0x33, 70)), tuple(patch(0x34, 90)), tuple(patch(0x38, 1))]
    # Only what changes is recorded, and the rest stays.
    changed = payload(tool(empty, "set_effects", {"reverb": {"time": 110, "damping": 5}}))
    assert changed["effects"]["reverb"] == {"type": "hall1", "time": 110, "level": 70, "damping": 5}
    assert error(tool(empty, "set_effects", {"reverb": {"time": 110}}))["code"] == "NO_CHANGE"
    # null returns one setting to the type's own; unset returns a whole effect to the default.
    assert payload(tool(empty, "set_effects", {"reverb": {"level": None}}))["effects"]["reverb"] == {"type": "hall1", "time": 110, "damping": 5}
    back = payload(tool(empty, "set_effects", {"unset": ["reverb", "chorus"]}))
    assert back["effects"] == DEFAULTS
    assert sysex(empty) == [] and state_hash({**empty["store"].state, "revision": 0}) == untouched  # the song is as it was before any effect


def test_wrong_effects_are_refused(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    revision = empty["store"].latest_revision()
    for args, where in (
        ({"reverb": {"type": "cathedral"}}, "reverb.type"),
        ({"reverb": {"time": 128}}, "reverb.time"),
        ({"reverb": {"damping": 8}}, "reverb.damping"),
        ({"reverb": {"rate": 10}}, "reverb"),
        ({"chorus": {"type": "hall1"}}, "chorus.type"),
        ({"chorus": {"depth": -1}}, "chorus.depth"),
        ({"delay": {"time": 0}}, "delay.time"),
        ({"delay": {"left_ratio": 121}}, "delay.left_ratio"),
        ({"delay": {"feedback": 64}}, "delay.feedback"),
        ({"eq": {"type": "flat"}}, "eq"),
        ({"eq": {"low_frequency": 300}}, "eq.low_frequency"),
        ({"eq": {"high_gain": 13}}, "eq.high_gain"),
    ):
        err = error(tool(empty, "set_effects", args))
        assert (err["code"], err["where"]) == ("BAD_EFFECT", where), args
    assert "room1" in error(tool(empty, "set_effects", {"reverb": {"type": "cathedral"}}))["message"]
    assert error(tool(empty, "set_effects", {"unset": ["delay"]}))["code"] == "NO_CHANGE"  # the delay is already its default
    assert error(tool(empty, "set_effects", {"unset": ["echo"]}))["code"] == "BAD_EFFECT"
    assert error(tool(empty, "set_effects", {}))["code"] == "NO_CHANGE"
    assert empty["store"].latest_revision() == revision


def test_the_delay_and_equalizer_reach_the_midi(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    made = payload(tool(empty, "set_effects", {"delay": {"type": "pan_delay1", "time": 0x61, "feedback": -20}, "eq": {"low_frequency": 400, "low_gain": -6, "high_gain": 3}}))
    assert made["effects"]["delay"] == {"type": "pan_delay1", "time": 0x61, "feedback": -20}
    assert made["effects"]["eq"] == {"low_frequency": 400, "low_gain": -6, "high_gain": 3}
    # Delay type 04 at 40 01 50, then its settings in address order; the equalizer's frequency as its index, a gain with 0 dB at 64.
    assert sysex(empty) == [
        tuple(patch(0x50, 4)), tuple(patch(0x52, 0x61)), tuple(patch(0x59, 44)),
        tuple(gs_data((0x40, 0x02, 0x00), 1)), tuple(gs_data((0x40, 0x02, 0x01), 58)), tuple(gs_data((0x40, 0x02, 0x03), 67)),
    ]
