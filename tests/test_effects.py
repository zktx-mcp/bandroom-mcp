"""The song's effects (the GS reverb, chorus, delay, equalizer and insertion effect, and XG's own): from the tool to the
system exclusive bytes."""

from __future__ import annotations

import hashlib
from pathlib import Path

from bandroom.core.state import state_hash
from bandroom.export import effect_types, engine_effects
from bandroom.export.effect_types import TYPES
from bandroom.export.effects import EFFECTS, effect_messages
from bandroom.export.smf import export_bytes
from bandroom.export.system_exclusive import gs_data, xg_data

from .conftest import error, payload, tool
from .midi_view import exported, track


DEFAULTS = {effect: {} for effect in EFFECTS}  # nothing written: the synthesizer's own


def patch(address: int, value: int) -> list[int]:
    """A GS data set for patch parameter 40 01 <address> (reverb, chorus, delay)."""
    return gs_data((0x40, 0x01, address), value)


def sysex(song) -> list[tuple[int, ...]]:
    return [m.data for _, m in track(exported(song), 0) if m.type == "sysex"]


def test_gs_message_bytes() -> None:
    # Roland GS "data set": maker 41, device 10, model 42, command 12, address 40 01 30, value, checksum.
    assert effect_messages({"reverb": {"type": "hall2"}}, {}) == [[0x41, 0x10, 0x42, 0x12, 0x40, 0x01, 0x30, 0x04, 0x0B]]
    assert sum(effect_messages({"reverb": {"time": 90}}, {})[0][4:]) % 128 == 0  # address, value and checksum add up to a multiple of 128
    assert effect_messages(None, {}) == [] and effect_messages({}, {}) == []


def test_a_song_without_effects_writes_no_sysex_and_reads_the_defaults(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    assert sysex(empty) == []
    assert payload(tool(empty, "get_state", {"detail": "song"}))["effects"] == DEFAULTS


def test_effects_reach_the_midi_type_first(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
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


def test_the_synthesizer_s_own_reverb_goes_beside_the_file(empty) -> None:
    """GS has eight reverb types, so no file carries the synthesizer's ninth: the synthesizer takes it where it would
    stand, before the settings choosing it would set back, and the export says so. Bytes the song gives itself go out."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    reverb = {"type": "spessa1", "time": 90}
    assert payload(tool(empty, "set_effects", {"reverb": reverb}))["effects"]["reverb"] == reverb
    assert sysex(empty) == [tuple(patch(0x34, 90))]
    built = export_bytes(empty["store"].state)
    own, = built.beside
    assert (own.tick, own.data, own.origin, built.not_in_file) == (0, bytes([0xF0, *patch(0x30, 8), 0xF7]), None, ["reverb.type"])
    assert built.schedule[own.before].data == bytes([0xF0, *patch(0x34, 90), 0xF7])
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 2, "effects": {"reverb": {"type": "spessa1"}}}, {"section": "A", "bar": 2, "data": patch(0x30, 8)}]}))
    assert sysex(empty) == [tuple(patch(0x34, 90)), tuple(patch(0x30, 8))]
    assert export_bytes(empty["store"].state).not_in_file == ["reverb.type", "system_exclusive.reverb.type"]


def test_wrong_effects_are_refused(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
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


def test_the_types_named_are_the_engine_s_every_one() -> None:
    """The generated facts are the vendored engine file's, and every type it has, and no other, has one name."""
    engine = Path(__file__).parents[1] / "bandroom/studio/static/vendor/spessasynth_core/index.js"
    assert engine_effects.ENGINE_SHA256 == hashlib.sha256(engine.read_bytes()).hexdigest(), "run: node scripts/engine-effects.mjs"
    for block, types in TYPES.items():
        held = engine_effects.TYPES["xg_insertion" if block.startswith("xg_insertion") else block]
        assert sorted(f"{kind.number:04x}" for kind in types.values()) == sorted(held), block
        named = effect_types._GS_CHOICES if block == "gs_insertion" else effect_types._XG_CHOICES
        for kind in types.values():
            for parameter in kind.parameters.values():
                assert parameter.describe()["meaning"], (block, kind.name, parameter.name)  # none is left unexplained
                choices = named.get(f"{kind.name}.{parameter.name}", named.get(parameter.name, ()))
                if choices:  # a name for each number the engine keeps, none left over
                    assert len(parameter.choices) == parameter.high - parameter.low + 1, (block, kind.name, parameter.name)
            assert set(control for control in kind.controls or () if control) <= set(kind.parameters), kind.name
    assert TYPES["gs_insertion"]["bass_multi"].parameters["amp_type"].choices == ()  # its three amplifiers, which the engine only numbers


def test_a_number_s_unit_is_its_type_s_own() -> None:
    """The unit of a parameter's numbers differs by type where the engine's conversion does; named choices have none."""
    scale = lambda block, kind, parameter: TYPES[block][kind].parameters[parameter].scale  # noqa: E731
    assert "0 to 500 ms" in scale("gs_insertion", "stereo_delay", "left_delay") and "0 to 635" in scale("gs_insertion", "guitar_multi1", "delay")
    assert "0 to 100 ms" in scale("gs_insertion", "rhodes_multi", "modulation_pre_delay")  # its pre-delay, not the multi effects' delay
    assert "200 ms at 0" in scale("gs_insertion", "triple_tap_delay", "center_delay") and "0.1 ms a number" in scale("xg_variation", "delay_lcr", "left_delay")
    # What each type's own loop feeds back at the most, in the engine's XG choruses.ts and delays.ts: the whole of the delays' law in a flanger,
    # the choruses' own law, and half of the first from each of two reads in chorus3 alone of the choruses and in delay_lr.
    assert all("(96 %)" in scale("xg_chorus", kind, "feedback") for kind in ("flanger1", "flanger2", "flanger3", "gm_flanger"))
    assert all("(72 %)" in scale("xg_chorus", kind, "feedback") for kind in ("chorus1", "chorus2", "chorus4", "gm_chorus3", "feedback_chorus", "celeste1"))
    assert "48 % of each of its two copies" in scale("xg_chorus", "chorus3", "feedback") and "48 % after each of its two" in scale("xg_variation", "delay_lr", "feedback")
    assert "(96 %)" in scale("xg_variation", "echo", "left_feedback") and "(96 %)" in scale("xg_variation", "delay_lcr", "feedback")
    assert "76 is +12" in scale("gs_insertion", "overdrive", "low_gain") and "124 is +180" in scale("xg_insertion1", "flanger1", "phase")
    assert "half as far" in scale("xg_insertion1", "phaser2", "phase") and "992" in scale("gs_insertion", "time_control_delay", "delay")
    assert "127" in scale("xg_variation", "early_reflections1", "initial_delay") and "127" not in scale("xg_reverb", "hall1", "initial_delay")
    # A shaped room's echoes decay by the dimension they run along (reverbs.ts, conversion.ts roomReverbTime), not by its length.
    lasts = {kind: scale("xg_reverb", kind, "time") for kind in ("hall1", "white_room", "tunnel", "canyon", "basement")}
    assert "10 at 60" in lasts["hall1"] and all("9.7 at 60" in text and "only space" in text for kind, text in lasts.items() if kind != "hall1")
    assert {kind: [name for name in ("width", "height", "room_depth") if f"along {name}" in text] for kind, text in lasts.items()} == {
        "hall1": [], "white_room": ["room_depth"], "tunnel": [], "canyon": ["width"], "basement": ["width", "room_depth"],
    }
    assert "resonance" in scale("xg_insertion1", "auto_wah", "cutoff") and "4.1 s at 127" in scale("gs_insertion", "limiter", "release")
    assert scale("gs_insertion", "equalizer", "low_frequency") is None and scale("gs_insertion", "equalizer", "mid1_frequency").startswith("200 Hz")


def test_a_typed_effect_sends_its_type_its_parameters_then_the_rest() -> None:
    # XG: a delay time takes two data bytes, high first; in an insertion effect one past 127 has an address of its own.
    assert effect_messages({"xg_variation": {"connection": "system", "return": 80, "type": "delay_lcr", "parameters": {"feedback": 70, "left_delay": 4000}}}, {}) == [
        xg_data((0x02, 0x01, 0x40), [0x05, 0x00]), xg_data((0x02, 0x01, 0x42), [31, 32]), xg_data((0x02, 0x01, 0x4A), [0, 70]),
        xg_data((0x02, 0x01, 0x5A), 1), xg_data((0x02, 0x01, 0x56), 80),
    ]
    inserted = {"xg_insertion2": {"type": "delay_lcr", "parameters": {"left_delay": 4000, "feedback": 70, "dry_wet": 40}, "track": 7}}
    messages = [xg_data((0x03, 0x01, 0x00), [0x05, 0x00]), xg_data((0x03, 0x01, 0x30), [31, 32]), xg_data((0x03, 0x01, 0x06), 70), xg_data((0x03, 0x01, 0x0B), 40)]
    assert effect_messages(inserted, {7: 3}) == [*messages, xg_data((0x03, 0x01, 0x0C), 3)]
    assert effect_messages(inserted, {}) == [*messages, xg_data((0x03, 0x01, 0x0C), 127)]  # the track has no channel, or is gone: on no part
    # GS: the type 01 10, then its parameters by number, then the sends and what moves it.
    assert effect_messages({"gs_insertion": {
        "control1_depth": 10, "control1_source": "bend", "control2_source": 11, "to_reverb": 20, "type": "overdrive", "parameters": {"amp_on": True, "drive": 90},
    }}, {}) == [gs_data((0x40, 0x03, address), value) for address, value in ((0x00, [0x01, 0x10]), (0x03, 90), (0x05, 1), (0x17, 20), (0x1B, 0x71), (0x1C, 74), (0x1D, 11))]


def with_tracks(empty, *names: str) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    for name in names:
        payload(tool(empty, "create_track", {"track": name, "instrument": 0}))


def test_an_insertion_effect_stays_on_the_track_it_was_given(empty) -> None:
    with_tracks(empty, "Keys", "Bass")
    track_id = empty["store"].state["tracks"]["Bass"]["id"]
    on = lambda: payload(tool(empty, "get_state", {"detail": "song"}))["effects"]["xg_insertion1"]["track"]  # noqa: E731
    part = lambda number: tuple(xg_data((0x03, 0x00, 0x0C), number))  # noqa: E731
    given = {"type": "distortion", "parameters": {"drive": 90}, "track": "Bass"}
    assert payload(tool(empty, "set_effects", {"xg_insertion1": given}))["effects"]["xg_insertion1"] == given
    assert sysex(empty)[-1] == part(1)
    payload(tool(empty, "set_track", {"track": "Bass", "new_name": "Low"}))
    assert on() == "Low" and sysex(empty)[-1] == part(1)
    # Its track deleted, the effect stays the song's, on no part; a track of the same name later is another track.
    payload(tool(empty, "delete_track", {"track": "Low"}))
    assert on() == {"gone_track": track_id} and sysex(empty)[-1] == part(127)
    payload(tool(empty, "create_track", {"track": "Low", "instrument": 33}))
    assert on() == {"gone_track": track_id} and sysex(empty)[-1] == part(127)
    assert error(tool(empty, "set_effects", {"xg_insertion1": {"track": {"gone_track": track_id}}}))["code"] == "NO_CHANGE"  # written back as read
    payload(tool(empty, "set_effects", {"xg_insertion1": {"track": "Low"}}))
    assert on() == "Low" and sysex(empty)[-1] == part(1)
    # From a bar on it can move to another track, or play on none; the answer reads as it was given.
    entries = [{"section": "A", "bar": 1, "beat": 3, "effects": {"xg_insertion1": {"track": "Keys"}}}, {"section": "A", "bar": 2, "effects": {"xg_insertion1": {"track": None}}}]
    assert payload(tool(empty, "set_song_info", {"system_exclusive": entries}))["system_exclusive"] == entries
    assert sysex(empty)[-3:] == [part(1), part(0), part(127)]


def test_a_write_that_moves_a_target_past_what_its_message_names_is_refused(empty) -> None:
    """The number of an effect's track is one data byte, so a write that would need a larger one is refused as that, with
    the conductor track's end written (whose check reads what the conductor sends) as without."""
    with_tracks(empty)
    for port in (1, 4, 5, 6, 7, 8, 9):
        payload(tool(empty, "create_track", {"track": f"P{port}", "instrument": 0, "port": port, "channel": 1}))
    part = lambda number: tuple(xg_data((0x03, 0x00, 0x0C), number))  # noqa: E731
    on_ports = lambda *ports: tool(empty, "set_song_info", {"channel_prefixes": [{"section": "A", "bar": 1, "channel": 1, "port": port} for port in ports]})  # noqa: E731
    payload(tool(empty, "set_effects", {"xg_insertion1": {"track": "P9"}}))
    assert sysex(empty)[-1] == part(6 * 16)
    refused = error(on_ports(2, 3))  # two more ports before port 9: its channel 1 would be part 128
    assert (refused["code"], refused["where"]) == ("PART_OUT_OF_REACH", "xg_insertion1") and "part 128" in refused["message"]
    payload(tool(empty, "set_song_info", {"track_end": {"section": "A", "bar": 3}}))
    revision = empty["store"].latest_revision()
    assert error(on_ports(2, 3)) == refused and empty["store"].latest_revision() == revision
    # The same for a track an entry on its place names.
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 2, "effects": {"xg_insertion1": {"track": "P9"}}}]}))
    payload(tool(empty, "set_effects", {"unset": ["xg_insertion1"]}))
    assert error(on_ports(2, 3)) == refused
    payload(on_ports(2))  # one more port is within reach
    assert sysex(empty) == [part(7 * 16)]


def test_parts_are_counted_over_the_file_s_ports_first(empty) -> None:
    """A port that gets only what no file carries comes after every port of the file, whatever its number; a message in
    the file puts it among them (guide ``effects``, Which part an XG effect plays on)."""
    with_tracks(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": 0, "port": 5, "channel": 1}))
    payload(tool(empty, "set_effects", {"xg_insertion1": {"track": "Lead"}}))
    part = lambda number: tuple(xg_data((0x03, 0x00, 0x0C), number))  # noqa: E731
    write = lambda notes: payload(tool(empty, "write_clips", {"track": "Lead", "clips": [  # noqa: E731
        {"section": "A", "kind": "notes", "notes": notes, "key_bend": [{"pitch": 60, "port": 3, "points": [["1:1:0", 1]]}]}]}))
    note = {"position": "1:1:0", "pitch": 60, "duration": "4n"}
    bend_at = lambda: {(bend.port, bend.offset) for bend in export_bytes(empty["store"].state).beside}  # noqa: E731
    write([note])
    assert sysex(empty) == [part(16)] and bend_at() == {(3, 32)}
    write([note, {**note, "position": "1:2:0", "port": 3}])
    assert sysex(empty) == [part(32)] and bend_at() == {(3, 16)}


def test_another_type_starts_from_its_own_parameters(empty) -> None:
    with_tracks(empty)
    payload(tool(empty, "set_effects", {"gs_insertion": {"type": "overdrive", "parameters": {"drive": 90, "amp_on": True}, "to_reverb": 20}}))
    changed = payload(tool(empty, "set_effects", {"gs_insertion": {"type": "phaser"}}))
    assert changed["effects"]["gs_insertion"] == {"type": "phaser", "to_reverb": 20}
    assert sorted(changed["parameters_gone"]["gs_insertion"]) == ["amp_on", "drive"]
    # Within a type each parameter stays until it is set again; null takes one back to the type's own.
    payload(tool(empty, "set_effects", {"gs_insertion": {"parameters": {"rate": 40, "depth": 50}}}))
    changed = payload(tool(empty, "set_effects", {"gs_insertion": {"parameters": {"rate": None}}}))
    assert changed["effects"]["gs_insertion"] == {"type": "phaser", "to_reverb": 20, "parameters": {"depth": 50}} and "parameters_gone" not in changed


def test_wrong_typed_effects_are_refused(empty) -> None:
    with_tracks(empty, "Keys")
    revision = empty["store"].latest_revision()
    for args, code, where in (
        ({"gs_insertion": {"type": "delay_lcr"}}, "BAD_EFFECT", "gs_insertion.type"),  # XG's
        ({"gs_insertion": {"parameters": {"drive": 1}}}, "BAD_EFFECT", "gs_insertion.parameters"),  # of no type
        ({"gs_insertion": {"type": "overdrive", "parameters": {"rate": 1}}}, "BAD_EFFECT", "gs_insertion.parameters"),
        ({"gs_insertion": {"type": "overdrive", "parameters": {"drive": 128}}}, "BAD_EFFECT", "gs_insertion.parameters.drive"),
        ({"gs_insertion": {"type": "overdrive", "parameters": {"amp_on": 1}}}, "BAD_EFFECT", "gs_insertion.parameters.amp_on"),
        ({"gs_insertion": {"type": "thru", "parameters": {"drive": 1}}}, "BAD_EFFECT", "gs_insertion.parameters"),
        ({"gs_insertion": {"control1_source": 96}}, "BAD_EFFECT", "gs_insertion.control1_source"),
        ({"xg_reverb": {"type": "hall1", "track": "Keys"}}, "BAD_EFFECT", "xg_reverb"),
        ({"xg_variation": {"connection": "both"}}, "BAD_EFFECT", "xg_variation.connection"),
        ({"xg_insertion1": {"track": "Nobody"}}, "TRACK_MISSING", "xg_insertion1.track"),
        ({"xg_insertion1": {"track": {"gone_track": empty["store"].state["tracks"]["Keys"]["id"]}}}, "BAD_EFFECT", "xg_insertion1.track"),
        ({"xg_insertion1": {"track": {"gone_track": empty["store"].state["tracks"]["Keys"]["id"] + 1}}}, "BAD_EFFECT", "xg_insertion1.track"),  # the next track made would be it
    ):
        err = error(tool(empty, "set_effects", args))
        assert (err["code"], err["where"]) == (code, where), args
    assert empty["store"].latest_revision() == revision


def test_the_delay_and_equalizer_reach_the_midi(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    made = payload(tool(empty, "set_effects", {"delay": {"type": "pan_delay1", "time": 0x61, "feedback": -20}, "eq": {"low_frequency": 400, "low_gain": -6, "high_gain": 3}}))
    assert made["effects"]["delay"] == {"type": "pan_delay1", "time": 0x61, "feedback": -20}
    assert made["effects"]["eq"] == {"low_frequency": 400, "low_gain": -6, "high_gain": 3}
    # Delay type 04 at 40 01 50, then its settings in address order; the equalizer's frequency as its index, a gain with 0 dB at 64.
    assert sysex(empty) == [
        tuple(patch(0x50, 4)), tuple(patch(0x52, 0x61)), tuple(patch(0x59, 44)),
        tuple(gs_data((0x40, 0x02, 0x00), 1)), tuple(gs_data((0x40, 0x02, 0x01), 58)), tuple(gs_data((0x40, 0x02, 0x03), 67)),
    ]
