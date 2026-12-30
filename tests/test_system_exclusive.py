"""System exclusive and sequencer-specific events placed in the sections, a track's GS and XG part settings and
its delay send, from the tool to the bytes in the file."""

from __future__ import annotations

from bandroom.core.state import state_hash
from bandroom.core.views import performed_view, timeline
from bandroom.midi.numbers import DELAY, PAN
from bandroom.export.exclusive_entries import octave_tuning_message
from bandroom.export.smf import KeyBend, SynthesizerChange, export_bytes
from bandroom.export.system_exclusive import RESET_MESSAGES, drum_part_data, gs_data, part_messages, xg_data

from .conftest import error, nothing_held, payload, tool
from .midi_view import exported, named, track

GS_RESET = (0x41, 0x10, 0x42, 0x12, 0x40, 0x00, 0x7F, 0x00, 0x41)
EFX_TYPE = (0x41, 0x10, 0x42, 0x12, 0x40, 0x03, 0x00, 0x01, 0x11, 0x2B)  # GS insertion effect type 01 11


def build(song, *tracks: tuple[str, object]) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 4}], "order": ["A"]}))
    for name, instrument in tracks:
        payload(tool(song, "create_track", {"track": name, "instrument": instrument}))


def sysex(events) -> list[tuple[int, tuple[int, ...]]]:
    return [(t, m.data) for t, m in events if m.type == "sysex"]


GM_OFF = [0x7E, 0x7F, 0x09, 0x02]  # one Bandroom has no name for
GM2_ON = [0x7E, 0x7F, 0x09, 0x03]
XG_ON = [0x43, 0x10, 0x4C, 0x00, 0x00, 0x7E, 0x00]


def test_system_messages_are_the_standard_bytes() -> None:
    # The Roland GS reset as the SC-8850 manual writes it.
    assert tuple(gs_data((0x40, 0x00, 0x7F), 0x00)) == GS_RESET
    # The Roland checksum makes address, data and checksum add up to a multiple of 128 (SC-8850 manual's example).
    assert gs_data((0x40, 0x11, 0x1C), 0x00) == [0x41, 0x10, 0x42, 0x12, 0x40, 0x11, 0x1C, 0x00, 0x13]
    # Parts 1-9 are channels 1-9, part 0 is channel 10 and parts A-F are channels 11-16.
    assert [part_messages(channel, {"gs": {"eq": True}})[0][5] for channel in (0, 8, 9, 10, 15)] == [0x41, 0x49, 0x40, 0x4A, 0x4F]
    assert drum_part_data(10) == gs_data((0x40, 0x1A, 0x15), 1)
    # XG's parts are the channels as they are, and its messages have no checksum.
    assert [part_messages(channel, {"xg": {"velocity_sense_depth": 90}}) for channel in (0, 9)] == [[[0x43, 0x10, 0x4C, 0x08, channel, 0x0C, 90]] for channel in (0, 9)]
    assert (RESET_MESSAGES["gm2_on"], RESET_MESSAGES["xg_on"]) == (GM2_ON, XG_ON)


def test_the_song_sends_its_system_exclusive_first_on_the_conductor(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_effects", {"reverb": {"type": "hall1"}}))
    made = payload(tool(empty, "set_song_info", {
        "sequence_number": 3,
        "system_exclusive": [{"section": "A", "bar": 1, "message": "gs_reset"}, {"section": "A", "bar": 3, "beat": 2, "data": list(EFX_TYPE)}],
        "sequencer_specific": [{"section": "A", "bar": 1, "data": [0x00, 0x00, 0x41, 0x01, 0xFF]}],
    }))  # fmt: skip
    assert made["system_exclusive"] == [{"section": "A", "bar": 1, "message": "gs_reset"}, {"section": "A", "bar": 3, "beat": 2, "data": list(EFX_TYPE)}]
    conductor = track(exported(empty), 0)
    # The sequence number stays first; the reset comes before the effects; the later message at its own position.
    assert conductor[0][1].type == "sequence_number"
    assert sysex(conductor)[:2] == [(0, GS_RESET), (0, tuple(gs_data((0x40, 0x01, 0x30), 3)))]
    assert sysex(conductor)[-1] == (2 * 1920 + 480, EFX_TYPE)
    # One Bandroom does not name goes as bytes, at the start too; bytes that are a named one are kept by its name.
    assert payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "data": GM_OFF}]}))["system_exclusive"] == [{"section": "A", "bar": 1, "data": GM_OFF}]
    assert sysex(track(exported(empty), 0))[0] == (0, tuple(GM_OFF))
    for name, data in {"gs_reset": list(GS_RESET), "gm2_on": GM2_ON, "xg_on": XG_ON}.items():
        assert payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "data": data}]}))["system_exclusive"] == [{"section": "A", "bar": 1, "message": name}]
        assert sysex(track(exported(empty), 0))[0] == (0, tuple(data))
    assert [(t, m.data) for t, m in conductor if m.type == "sequencer_specific"] == [(0, (0x00, 0x00, 0x41, 0x01, 0xFF))]
    # An empty list takes them away.
    payload(tool(empty, "set_song_info", {"system_exclusive": [], "sequencer_specific": []}))
    assert "system_exclusive" not in empty["store"].state["song"] and not any(m.type == "sequencer_specific" for _, m in track(exported(empty), 0))


def test_a_track_sends_its_system_exclusive_before_its_channel_messages(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 1, "data": [0x7D, 0x01]}], "sequencer_specific": [{"section": "A", "bar": 2, "data": [0x7D, 1]}]}))
    keys = named(exported(empty), "Keys")
    first_channel_message = next(i for i, (_, m) in enumerate(keys) if m.channel is not None)
    assert [i for i, (_, m) in enumerate(keys) if m.type == "sysex"] == [first_channel_message - 1]
    assert sysex(keys) == [(0, (0x7D, 0x01))]
    assert [(t, m.data) for t, m in keys if m.type == "sequencer_specific"] == [(1920, (0x7D, 1))]


def test_messages_past_the_end_are_kept_but_not_sent(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 4, "data": [0x7D, 0]}]}))
    payload(tool(empty, "set_song_info", {"sequencer_specific": [{"section": "A", "bar": 4, "data": [0x7D]}]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    assert shorter["not_played"] == ["sequencer_specific[0] at bar 4 of A", "Keys.system_exclusive[0] at bar 4 of A"]
    midi = exported(empty)
    assert not sysex(named(midi, "Keys")) and not any(m.type == "sequencer_specific" for _, m in track(midi, 0))


def test_gs_part_settings_reach_the_part_the_track_plays_on(empty) -> None:
    build(empty, ("Keys", 0), ("Drums", "drums"), ("Bass", 33))
    scale = [0, -10, 4, -6, 8, -2, -12, 2, -8, 6, -4, 10]
    made = payload(tool(empty, "set_track", {"track": "Keys", "gs": {"scale_tuning": scale, "assign_mode": "full_multi", "eq": False}}))
    assert made["gs"] == {"scale_tuning": scale, "assign_mode": "full_multi", "eq": False}
    payload(tool(empty, "set_track", {"track": "Drums", "gs": {"velocity_sense_depth": 90}}))
    payload(tool(empty, "set_track", {"track": "Bass", "gs": {"cc1_to_filter_cutoff": 36, "bend_to_amplitude": 6, "modulation_to_pitch": -3}}))
    midi = exported(empty)
    # Keys plays on channel 1, part block 1; the drums on channel 10, block 0; the bass on channel 2, block 2.
    assert sysex(named(midi, "Keys")) == [
        (0, tuple(gs_data((0x40, 0x11, 0x14), 2))),
        (0, tuple(gs_data((0x40, 0x11, 0x40), [cents + 64 for cents in scale]))),
        (0, tuple(gs_data((0x40, 0x41, 0x20), 0))),
    ]
    assert sysex(named(midi, "Drums")) == [(0, tuple(gs_data((0x40, 0x10, 0x1A), 90)))]
    assert sysex(named(midi, "Bass")) == [
        (0, tuple(gs_data((0x40, 0x22, 0x00), 61))),  # modulation (source 0) to pitch, -3 semitones
        (0, tuple(gs_data((0x40, 0x22, 0x12), 70))),  # bend (source 1) to amplitude, +6 from 64
        (0, tuple(gs_data((0x40, 0x22, 0x41), 100))),  # CC1 (source 4) to filter cutoff, +36 from 64
    ]
    # They come after the track's program change and its registered parameters, so nothing there undoes them.
    payload(tool(empty, "set_track", {"track": "Keys", "bend_range": 12}))
    at_start = [m for t, m in named(exported(empty), "Keys") if t == 0 and (m.channel is not None or m.type == "sysex")]
    first = next(i for i, m in enumerate(at_start) if m.type == "sysex")
    assert {m.type for m in at_start[:first]} >= {"program_change", "control_change"} and any(m.type == "control_change" and m.control == 101 for m in at_start[:first])
    assert not any(m.type == "program_change" or (m.type == "control_change" and m.control in (100, 101, 6)) for m in at_start[first:])
    # The mix comes before them, so a pan they give the part holds over it.
    assert [m.control for m in at_start[first:] if m.type == "control_change"] == [] and any(m.type == "control_change" and m.control == PAN for m in at_start[:first])


def test_null_returns_a_gs_setting_to_the_synthesizers_own(empty) -> None:
    build(empty, ("Keys", 0))
    before = state_hash({**empty["store"].state, "revision": 0})
    payload(tool(empty, "set_track", {"track": "Keys", "gs": {"eq": False, "efx": True}}))
    assert payload(tool(empty, "set_track", {"track": "Keys", "gs": {"eq": None}}))["gs"] == {"efx": True}
    assert error(tool(empty, "set_track", {"track": "Keys", "gs": {"efx": True}}))["code"] == "NO_CHANGE"
    back = payload(tool(empty, "set_track", {"track": "Keys", "gs": {"efx": None}}))
    assert "gs" not in back and state_hash({**empty["store"].state, "revision": 0}) == before
    # unset takes them all away at once.
    payload(tool(empty, "set_track", {"track": "Keys", "gs": {"eq": False, "bend_to_amplitude": 6}}))
    assert "gs" not in payload(tool(empty, "set_track", {"track": "Keys", "unset": ["gs"]}))


def test_a_new_track_takes_its_gs_settings(empty) -> None:
    build(empty)
    made = payload(tool(empty, "create_track", {"track": "Lead", "instrument": 80, "gs": {"velocity_sense_offset": 80, "eq": None}}))
    assert made["gs"] == {"velocity_sense_offset": 80}
    assert sysex(named(exported(empty), "Lead")) == [(0, tuple(gs_data((0x40, 0x11, 0x1B), 80)))]


def test_wrong_system_messages_are_refused(empty) -> None:
    build(empty, ("Keys", 0))
    revision = empty["store"].latest_revision()
    for tool_name, args, code, where in (
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "gs_on"}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].message"),
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": ["gm_on"]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].message"),
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": {"a": 1}}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].message"),
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "data": []}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        ("set_song_info", {"sequencer_specific": [{"section": "A", "bar": 1, "data": []}]}, "BAD_META", "sequencer_specific[0].data"),
        ("set_track", {"track": "Keys", "mode_messages": [{"section": "A", "bar": 1, "message": ["mono_on"]}]}, "BAD_MODE_MESSAGE", "mode_messages[0].message"),
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "data": [0xF0, 0x7D]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "gm_on", "data": [0x7D]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0]"),
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0]"),
        ("set_song_info", {"sequencer_specific": [{"section": "A", "bar": 1, "data": [256]}]}, "BAD_META", "sequencer_specific[0].data"),
        ("set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 1, "data": "F0 7D F7"}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        # A manufacturer ID that starts with 0 takes three bytes.
        ("set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "data": [0x00, 0x20]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        ("set_song_info", {"sequencer_specific": [{"section": "A", "bar": 1, "data": [0x00]}]}, "BAD_META", "sequencer_specific[0].data"),
        ("set_track", {"track": "Keys", "gs": {"reverb": 10}}, "BAD_GS", "gs"),
        ("set_track", {"track": "Keys", "gs": {"bend_to_pitch": 12}}, "BAD_GS", "gs.bend_to_pitch"),  # the track's bend_range
        ("set_track", {"track": "Keys", "gs": {"scale_tuning": [0] * 11}}, "BAD_GS", "gs.scale_tuning"),
        ("set_track", {"track": "Keys", "gs": {"scale_tuning": [64] + [0] * 11}}, "BAD_GS", "gs.scale_tuning"),
        ("set_track", {"track": "Keys", "gs": {"assign_mode": "poly"}}, "BAD_GS", "gs.assign_mode"),
        ("set_track", {"track": "Keys", "gs": {"eq": 1}}, "BAD_GS", "gs.eq"),
        ("set_track", {"track": "Keys", "gs": {"cc1_controller": 96}}, "BAD_GS", "gs.cc1_controller"),
        ("set_track", {"track": "Keys", "gs": {"modulation_to_pitch": 25}}, "BAD_GS", "gs.modulation_to_pitch"),
        ("set_track", {"track": "Keys", "gs": {"cc1_to_filter_cutoff": 64}}, "BAD_GS", "gs.cc1_to_filter_cutoff"),
        ("set_track", {"track": "Keys", "mix": {"delay": 128}}, "BAD_MIX", "mix.delay"),
    ):
        err = error(tool(empty, tool_name, args))
        assert (err["code"], err["where"]) == (code, where), args
    assert empty["store"].latest_revision() == revision
    # Modulation to LFO1 pitch is GS's own vibrato depth (40 2x 04, 0-127), not the modulation depth range (RPN 5, semitones).
    payload(tool(empty, "set_track", {"track": "Keys", "gs": {"modulation_to_lfo1_pitch": 10}}))
    assert sysex(named(exported(empty), "Keys")) == [(0, tuple(gs_data((0x40, 0x21, 0x04), 10)))]
    assert "bend_range" in error(tool(empty, "set_track", {"track": "Keys", "gs": {"bend_to_pitch": 12}}))["hint"]


def test_the_delay_send_is_controller_94(empty) -> None:
    build(empty, ("Keys", 0))
    made = payload(tool(empty, "set_track", {"track": "Keys", "mix": {"delay": 30}}))
    assert made["mix"]["delay"] == 30 and "delay" in made["own_mix"]
    at_start = [(m.control, m.value) for t, m in named(exported(empty), "Keys") if t == 0 and m.type == "control_change"]
    assert (DELAY, 30) in at_start


def test_a_second_drum_track_becomes_a_drum_part_before_its_gs_settings(empty) -> None:
    build(empty, ("Drums", "drums"), ("Kit", "drums"))
    payload(tool(empty, "set_track", {"track": "Kit", "gs": {"velocity_sense_depth": 100}}))
    kit = named(exported(empty), "Kit")
    channel = next(m.channel for _, m in kit if m.type == "program_change")
    assert channel != 9
    assert sysex(kit) == [(0, tuple(drum_part_data(channel))), (0, tuple(part_messages(channel, {"gs": {"velocity_sense_depth": 100}})[0]))]
    # The drum part message comes before the kit's bank and program, which a GS synthesizer reads as a drum kit then.
    first_program = next(i for i, (_, m) in enumerate(kit) if m.type == "program_change")
    assert next(i for i, (_, m) in enumerate(kit) if m.type == "sysex") < first_program


def before_the_program(events) -> list[tuple[int, ...]]:
    first_program = next(i for i, (_, m) in enumerate(events) if m.type == "program_change")
    return [data for _, data in sysex(events[:first_program])]


def after_the_program(events) -> list[tuple[int, ...]]:
    return [data for _, data in sysex(events)][len(before_the_program(events)):]


def test_xg_part_settings_reach_the_channel_as_it_is(empty) -> None:
    build(empty, ("Keys", 0), ("Bass", 33))
    chosen = {"assign_mode": "multi", "cc1_controller": 16, "bend_to_filter_cutoff": 10}
    made = payload(tool(empty, "set_track", {"track": "Bass", "xg": chosen, "gs": {"eq": False}}))
    assert made["xg"] == chosen and made["gs"] == {"eq": False}
    # The GS settings first, then XG's in address order; the bass is on channel 2, which is GS part 2 and XG part 1 of 0-15.
    assert after_the_program(named(exported(empty), "Bass")) == [
        tuple(gs_data((0x40, 0x42, 0x20), 0)), tuple(xg_data((0x08, 1, 0x06), 1)), tuple(xg_data((0x08, 1, 0x59), 16)), tuple(xg_data((0x08, 1, 0x24), 74)),
    ]
    assert "xg" not in payload(tool(empty, "set_track", {"track": "Bass", "unset": ["xg"]}))


def test_a_drum_track_chooses_the_drum_part_it_plays_as(empty) -> None:
    build(empty, ("Drums", "drums"), ("Kit", "drums"), ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Drums", "gs": {"drum_map": 2}}))
    payload(tool(empty, "set_track", {"track": "Kit", "xg": {"part_mode": "drum_setup2"}}))
    midi = exported(empty)
    # What a track chooses is sent before its bank and program and in place of the drum part a second kit is given.
    assert before_the_program(named(midi, "Drums")) == [tuple(gs_data((0x40, 0x10, 0x15), 2))]
    assert before_the_program(named(midi, "Kit")) == [tuple(xg_data((0x08, 0, 0x07), 3))]
    for group, setting, value, code in (("gs", "drum_map", 1, "BAD_GS"), ("xg", "part_mode", "drum", "BAD_XG")):
        err = error(tool(empty, "set_track", {"track": "Keys", group: {setting: value}}))  # a pitched track is no drum part
        assert (err["code"], err["where"]) == (code, f"{group}.{setting}")


def test_a_drum_kit_keeps_the_bank_it_is_written_with(empty) -> None:
    build(empty, ("Drums", "drums"))
    made = payload(tool(empty, "set_track", {"track": "Drums", "instrument": {"program": 25, "bank": 127, "drums": True}}))
    assert made["drums"] and made["bank"] == 127
    at_start = [m for t, m in named(exported(empty), "Drums") if t == 0]
    assert [m.value for m in at_start if m.type == "control_change" and m.control == 0] == [127]
    assert [m.program for m in at_start if m.type == "program_change"] == [25]


def test_a_song_s_named_entries_send_the_standard_messages(empty) -> None:
    build(empty, ("Drums", {"program": 64, "drums": True}), ("Keys", 0))
    entries = [
        {"section": "A", "bar": 1, "master": {"volume": 8192, "balance": -100, "fine_tuning": 50, "coarse_tuning": -2}},
        {"section": "A", "bar": 1, "key_tuning": {"program": 0, "keys": [{"key": 64, "cents": -14}]}},
        {"section": "A", "bar": 1, "user_drum_set": {"set": 1, "keys": [{"key": 38, "source_program": 25, "source_key": 40, "level": 100}]}},
        {"section": "A", "bar": 1, "user_drum_set": {"set": 2, "keys": [{"key": 38, "note_off": True}]}},
        {"section": "A", "bar": 3, "effects": {"gs_insertion": {"of_type": "overdrive", "parameters": {"drive": 100}}, "reverb": {"level": 20}}},
    ]
    made = payload(tool(empty, "set_song_info", {"system_exclusive": entries}))
    assert made["system_exclusive"] == entries
    # Each address any track can play from, with the tracks whose written instrument is there.
    assert made["shared_addresses"] == {"key_tuning 0": ["Keys"], "user_drum_set 1": ["Drums"], "user_drum_set 2": []}
    sent = sysex(track(exported(empty), 0))
    assert sent == [
        # MIDI 1.0 Device Control: volume, balance, fine and coarse tuning, the low byte first
        (0, (0x7F, 0x7F, 0x04, 0x01, 0, 64)), (0, (0x7F, 0x7F, 0x04, 0x02, 28, 63)), (0, (0x7F, 0x7F, 0x04, 0x03, 0, 96)), (0, (0x7F, 0x7F, 0x04, 0x04, 0, 62)),
        # MIDI Tuning Standard, one key's: E4 at 63 semitones and 14090 of 16384 parts
        (0, (0x7F, 0x7F, 0x08, 0x02, 0, 1, 64, 63, 110, 10)),
        *((0, tuple(gs_data((0x21, address, 38), value))) for address, value in ((0x0B, 25), (0x0C, 40), (0x02, 100), (0x17, 1))),
        # Only what the entry sets: neither the effect's type nor its other parameters, which would start them again
        (2 * 1920, tuple(gs_data((0x40, 0x01, 0x33), 20))), (2 * 1920, tuple(gs_data((0x40, 0x03, 0x03), 100))),
    ]
    # A pitch name is kept as its number, and reads the same way.
    again = [{"section": "A", "bar": 1, "key_tuning": {"program": 0, "keys": [{"key": "E4", "cents": -14}]}}]
    assert payload(tool(empty, "set_song_info", {"system_exclusive": again}))["system_exclusive"] == [entries[1]]


def test_a_program_change_of_its_own_counts_among_the_programs_a_track_plays(empty) -> None:
    build(empty, ("Drums", "drums"), ("Keys", 0), ("Bass", 32))
    for track_name, program in (("Keys", 73), ("Drums", 64), ("Bass", 64)):  # 64 is a user drum set to a drum track alone
        payload(tool(empty, "set_track", {"track": track_name, "channel_messages": [{"section": "A", "bar": 2, "program": program}]}))
    made = payload(tool(empty, "set_song_info", {"system_exclusive": [
        {"section": "A", "bar": 1, "key_tuning": {"program": 73, "keys": [{"key": 60, "cents": -14}]}},
        {"section": "A", "bar": 1, "user_drum_set": {"set": 1, "keys": [{"key": 38, "level": 100}]}}]}))
    assert made["shared_addresses"] == {"key_tuning 73": ["Keys"], "user_drum_set 1": ["Drums"]}


def test_a_drum_track_sets_keys_of_its_kit_after_choosing_it(empty) -> None:
    build(empty, ("Drums", "drums"), ("Kit", "drums"))
    payload(tool(empty, "set_track", {"track": "Drums", "gs": {"drum_map": 1}, "system_exclusive": [
        {"section": "A", "bar": 1, "drum_keys": {"gs_map": 1, "keys": [{"key": 46, "assign_group": 1, "note_off": True}, {"key": 42, "assign_group": 1}]}}]}))
    made = payload(tool(empty, "set_track", {"track": "Kit", "xg": {"part_mode": "drum_setup2"}, "system_exclusive": [
        {"section": "A", "bar": 1, "drum_keys": {"xg_setup": 2, "keys": [{"key": 46, "note_off": True}]}}]}))
    assert made["shared_addresses"] == {"xg_setup 2": ["Kit"]}
    midi = exported(empty)
    assert after_the_program(named(midi, "Drums")) == [tuple(gs_data(address, 1)) for address in ((0x41, 0x03, 46), (0x41, 0x07, 46), (0x41, 0x03, 42))]
    assert after_the_program(named(midi, "Kit")) == [tuple(xg_data((0x31, 46, 0x09), 1))]


def test_a_drum_key_is_tuned_and_mixed_where_no_nrpn_is_taken_and_a_kit_that_chooses_no_map_shares_the_first(empty) -> None:
    # General MIDI 2 ignores NRPNs, so a clip's parameters do not reach one drum's pitch, level, pan and sends there: the
    # keys of a drum map do, and those of an XG drum setup (the next test).
    build(empty, ("Drums", "drums"), ("Kit", "drums"))
    payload(tool(empty, "set_track", {"track": "Kit", "gs": {"drum_map": 2}}))
    made = payload(tool(empty, "set_track", {"track": "Drums", "system_exclusive": [
        {"section": "A", "bar": 1, "drum_keys": {"gs_map": 1, "keys": [{"key": 38, "pitch": 2, "level": 100, "pan": 40, "to_reverb": 10, "to_chorus": 20, "to_delay": 30}]}}]}))
    assert made["shared_addresses"] == {"gs_map 1": ["Drums"]}
    assert sorted(after_the_program(named(exported(empty), "Drums"))) == sorted(
        tuple(gs_data((0x41, address, 38), value)) for address, value in ((0x01, 62), (0x02, 100), (0x04, 40), (0x05, 10), (0x06, 20), (0x09, 30)))


def test_an_xg_drum_setup_takes_a_key_s_pitch_and_mix_too(empty) -> None:
    build(empty, ("Drums", "drums"))
    payload(tool(empty, "set_track", {"track": "Drums", "xg": {"part_mode": "drum_setup2"}, "system_exclusive": [{"section": "A", "bar": 1, "drum_keys": {"xg_setup": 2, "keys": [
        {"key": 46, "pitch_coarse": -3, "pitch_fine": 10, "level": 90, "pan": 0, "to_reverb": 5, "to_chorus": 6, "to_variation": 7}]}}]}))
    assert after_the_program(named(exported(empty), "Drums")) == [
        tuple(xg_data((0x31, 46, parameter), value)) for parameter, value in ((0x00, 61), (0x01, 74), (0x02, 90), (0x04, 0), (0x05, 5), (0x06, 6), (0x07, 7))]


def test_a_part_s_pan_and_mode_and_the_octave_s_tuning_are_the_standard_bytes() -> None:
    # A part's pan 0 is random in GS and XG alike; its mono and poly switch comes before the settings a mode message leaves.
    assert part_messages(0, {"gs": {"pan": "random", "poly": False}, "xg": {"pan": 40, "poly": True}}) == [
        gs_data((0x40, 0x11, 0x13), 0), gs_data((0x40, 0x11, 0x1C), 0), xg_data((0x08, 0, 0x05), 1), xg_data((0x08, 0, 0x0E), 40)]
    # MIDI Tuning Standard, scale/octave tuning of two bytes a key, real time: channels 15-16, 8-14 and 1-7, then C to B.
    sent = octave_tuning_message(1, [0, -100, 99, -14, *[0] * 8])
    assert sent[:7] == [0x7F, 0x7F, 0x08, 0x09, 0, 0, 2] and sent[7:17] == [64, 0, 0, 0, 127, 47, 55, 6, 64, 0] and len(sent) == 7 + 24
    assert [octave_tuning_message(channel, [0] * 12)[4:7] for channel in (6, 7, 9, 15)] == [[0, 0, 64], [0, 1, 0], [0, 4, 0], [2, 0, 0]]


def test_a_pan_given_to_the_part_goes_after_the_mix_s_there_and_holds_until_the_next_pan(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": name, "bars": 4} for name in "ABC"], "order": ["A", "B", "C"]}))
    payload(tool(empty, "create_track", {"track": "Keys", "instrument": 0, "mix": {"pan": 40}, "gs": {"pan": "random"}}))
    curve = {"section": "B", "kind": "notes", "notes": [], "controllers": [{"controller": "pan", "points": [["2:1:0", 20]]}]}
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [curve]}))

    def pans():
        """Each pan the track sends, in the order sent: the controller's value, or what its part is given."""
        return [(t, m.value if m.type == "control_change" else "random" if m.data[7] == 0 else f"part {m.data[7]}") for t, m in named(exported(empty), "Keys")
                if m.type == "control_change" and m.control == PAN or m.type == "sysex" and m.data[4:7] == (0x40, 0x11, 0x1C)]

    # The mix's goes out before it at the start, not over it, and no section's start or end sends it again.
    curved = (5 * 1920, 20)  # the point of B's curve
    assert pans() == [(0, 40), (0, "random"), curved]

    def placed(*entries, **track):
        rows = [{"section": section, "bar": bar, "settings": {} if pan is None else {"gs": {"pan": pan}}} for section, bar, pan in entries]
        payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": rows, **track}))
        return pans()

    # It is random again where that is written again; an entry without a setting gives the track's own.
    assert placed(("A", 2, 100), ("B", 1, "random"), ("C", 3, None)) == [
        (0, 40), (0, "random"), (1920, "part 100"), (4 * 1920, "random"), curved, (10 * 1920, "random")]
    # A track that gives its part none has the mix's back there, before what a later entry of the place gives; a pan a
    # curve has set since is the clip's, and stays.
    assert placed(("A", 1, "random"), ("A", 3, None), gs={"pan": None}) == [(0, 40), (0, "random"), (2 * 1920, 40), curved]
    assert placed(("A", 1, 20), ("A", 2, None), ("A", 2, "random")) == [(0, 40), (0, "part 20"), (1920, 40), (1920, "random"), curved]
    assert placed(("B", 1, "random"), ("B", 3, None)) == [(0, 40), (4 * 1920, "random"), curved]
    # A part takes none in General MIDI 1, so an entry has none to take back.
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "gm_on"}]}))
    assert placed(("A", 2, "random"), ("A", 3, None)) == [(0, 40), (1920, "random"), curved]
    # A reset message ends what an entry gave.
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 3, "data": GM_OFF}]}))
    assert placed(("A", 2, "random"), ("A", 4, None)) == [(0, 40), (1920, "random"), curved]


def bend_clip(points, **more) -> dict[str, object]:
    return {"section": "A", "kind": "notes", "notes": [], "bend": [{"points": points, "shape": "step"}], **more}


def test_an_entry_changes_the_bend_range_and_bends_stay_the_semitones_written(empty) -> None:
    build(empty, ("Keys", 0))
    entries = [{"section": "A", "bar": 3, "settings": {"bend_range": 4}}, {"section": "A", "bar": 4, "settings": {}}]
    assert payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": entries}))["system_exclusive"] == entries
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 0], ["2:1:0", 2], ["4:1:0", 0]])]}))
    keys = named(exported(empty), "Keys")
    # The bend that holds where the range widens goes out again in the new one, after it: the pitch stays 2 semitones.
    assert [(t, m.pitch) for t, m in keys if m.type == "pitchwheel"] == [(0, 0), (1920, 8191), (2 * 1920, 4096), (3 * 1920, 0)]
    at_change = [(m.control, m.value) if m.type == "control_change" else m.type for t, m in keys if t == 2 * 1920]
    assert at_change == [(101, 0), (100, 0), (6, 4), (38, 0), (101, 127), (100, 127), "pitchwheel"]
    # The track's own range is sent again though it is the one a channel starts with.
    assert [(m.control, m.value) for t, m in keys if t == 3 * 1920 and m.type == "control_change"][:4] == [(101, 0), (100, 0), (6, 2), (38, 0)]

    # A bend is refused where it plays wider than the range there, and so is a range under a bend that holds.
    err = error(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 0], ["2:1:0", 3], ["4:1:0", 0]])]}))
    assert err["code"] == "BEND_TOO_WIDE" and err["where"].startswith("Keys@A.bend") and "2:1:0" in err["message"]
    err = error(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 3, "settings": {"bend_range": 1}}]}))
    assert (err["code"], err["where"]) == ("BEND_TOO_WIDE", "system_exclusive")

    # One that a change of the form moves out of its range is kept and told: in the answer, the track's read and the export.
    payload(tool(empty, "set_structure", {"sections": [{"name": "Intro", "bars": 4}], "order": ["Intro", "A"]}))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "Intro", "bar": 1, "settings": {"bend_range": 4}}]}))
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 0], ["3:1:0", 3], ["4:1:0", 0]])]}))
    moved = payload(tool(empty, "set_structure", {"order": ["A", "Intro"]}))
    told = {"from": "3:1:0", "to": "3:1:0", "widest": 3, "bend_range": 2}
    assert moved["tracks_beyond_bend_range"] == {"Keys": told}
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Keys"}))["bends_beyond_range"] == told
    warning, = export_bytes(empty["store"].state).warnings
    assert warning.startswith("Keys: from 3:1:0")
    assert (2 * 1920, 8191) in [(t, m.pitch) for t, m in named(exported(empty), "Keys") if m.type == "pitchwheel"]
    # It is no reason to refuse the clip's next change, in whatever order the points are written; a wider one is.
    note = {"notes": [{"position": "3:1:0", "pitch": 60, "duration": "4n"}]}
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["3:1:0", 3], ["4:1:0", 0], ["1:1:0", 0]], **note)]}))
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 0], ["2:1:0", 1], ["3:1:0", 3], ["4:1:0", 0]], **note)]}))
    assert error(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["3:1:0", 4]], **note)]}))["code"] == "BEND_TOO_WIDE"


def test_a_range_narrower_than_the_track_s_holds_from_the_start_as_anywhere(empty) -> None:
    # One range for the whole song, but not the track's own: a bend wider than it is refused as one past any other.
    build(empty, ("Keys", 0))
    narrow = [{"section": "A", "bar": 1, "settings": {"bend_range": 1}}]
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": narrow}))
    wide, key = bend_clip([["1:1:0", 1.75]]), {"section": "A", "kind": "notes", "notes": [], "key_bend": [{"pitch": "C4", "points": [["1:1:0", -1.5]]}]}
    for clip in (wide, key):
        assert error(tool(empty, "write_clips", {"track": "Keys", "clips": [clip]}))["code"] == "BEND_TOO_WIDE"
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": []}))
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [wide]}))
    err = error(tool(empty, "set_track", {"track": "Keys", "system_exclusive": narrow}))
    assert (err["code"], err["where"]) == ("BEND_TOO_WIDE", "system_exclusive")


def test_a_bend_is_held_to_the_range_where_it_plays_whatever_the_track_gives_elsewhere(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "bend_range": 1}))
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 2, "message": "gs_reset"}]}))
    # The reset leaves 2 semitones, wider than the track's own: a bend after it has those, one before it has not.
    after_reset = [["1:1:0", 0], ["2:2:0", 1.5]]
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip(after_reset)]}))
    assert (1920 + 480, 6144) in [(t, m.pitch) for t, m in named(exported(empty), "Keys") if m.type == "pitchwheel"]
    for later in ([], [{"section": "A", "bar": 4, "settings": {"bend_range": 12}}]):  # a range given later changes neither
        if later:
            payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": later}))
        err = error(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 1.5]])]}))
        assert err["code"] == "BEND_TOO_WIDE" and "1:1:0" in err["message"]

    # A point the song does not play has no such place: the widest range the track gives holds for it.
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([*after_reset, ["4:2:0", 12]])]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}], "order": ["A"]}))
    err = error(tool(empty, "set_track", {"track": "Keys", "unset": ["system_exclusive"]}))
    assert (err["code"], err["where"]) == ("BEND_TOO_WIDE", "system_exclusive") and "does not play" in err["message"]
    # One that played and no longer does is no reason to refuse a write that leaves it so.
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [], "unset": ["bend"]}]}))
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip(after_reset)]}))
    payload(tool(empty, "set_track", {"track": "Keys", "unset": ["system_exclusive"]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    note = {"position": "1:1:0", "pitch": 60, "duration": "4n"}
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 0]], notes=[note])]}))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 1, "settings": {"fine_tuning": 5}}]}))


def test_a_bend_ordered_before_the_track_s_range_is_held_to_the_range_before_it(empty) -> None:
    # At the song's start the range goes out at order 0: a bend put before it plays in the synthesizer's own 2 semitones.
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "bend_range": 12}))
    err = error(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 7, "step", -1]])]}))
    assert err["code"] == "BEND_TOO_WIDE" and err["message"].endswith("is 2") and "1:1:0" in err["message"]
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [bend_clip([["1:1:0", 7]])]}))
    made = export_bytes(empty["store"].state)
    assert made.warnings == [] and [(t, m.pitch) for t, m in named(exported(empty), "Keys") if m.type == "pitchwheel"] == [(0, round(7 / 12 * 8192))]


def test_tracks_that_share_a_channel_share_its_bend_range(empty) -> None:
    build(empty, ("Lead", 73))
    payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 12}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [bend_clip([["1:1:0", 0], ["2:1:0", 7]])]}))
    # A later track sets the channel up after it: a narrower range would cut the bend of the first, and one that gives
    # none leaves the first's.
    narrow = error(tool(empty, "create_track", {"track": "Arm", "instrument": 73, "channel": 1, "bend_range": 2}))
    assert (narrow["code"], narrow["where"]) == ("BEND_TOO_WIDE", "bend_range") and "Lead@A" in narrow["message"]
    payload(tool(empty, "create_track", {"track": "Arm", "instrument": 73, "channel": 1}))
    payload(tool(empty, "set_track", {"track": "Arm", "system_exclusive": [{"section": "A", "bar": 3, "settings": {"bend_range": 24}}]}))
    # The range it changes there is the channel's, so it sends the first track's bend again in it, told as that track's.
    midi = exported(empty)
    assert [(t, m.pitch) for t, m in named(midi, "Lead") if m.type == "pitchwheel"] == [(0, 0), (1920, round(7 / 12 * 8192))]
    assert [(t, m.pitch) for t, m in named(midi, "Arm") if m.type == "pitchwheel"] == [(2 * 1920, round(7 / 24 * 8192))]
    state = empty["store"].state
    again, = [values for _, kind, values, _ in performed_view(state, nothing_held(state["revision"]), "3", track="Arm")["sent"]["messages"] if kind == "pitchwheel"]
    assert again["bend_of"] == "Lead"
    # A track that leaves the channel changes no other's bend, and one moved off it takes its own range along.
    payload(tool(empty, "set_track", {"track": "Arm", "port": 2}))
    assert [(t, m.pitch) for t, m in named(exported(empty), "Lead") if m.type == "pitchwheel"] == [(0, 0), (1920, round(7 / 12 * 8192))]
    assert not [m for _, m in named(exported(empty), "Arm") if m.type == "pitchwheel"]


def test_another_port_s_settings_and_kits_are_addressed_there(empty) -> None:
    """The bytes are the channel's of its port, whichever port it is: a part's address has no port in it."""
    build(empty, ("Keys", 0))
    for name, instrument, port, channel in (("Pad", 88, 2, 1), ("Kit", "drums", 2, 3), ("Bells", 14, 2, 10)):
        payload(tool(empty, "create_track", {"track": name, "instrument": instrument, "port": port, "channel": channel}))
    tuned = {"section": "A", "bar": 1, "settings": {"octave_tuning": [10] * 12}}
    payload(tool(empty, "set_track", {"track": "Pad", "gs": {"velocity_sense_depth": 90}, "xg": {"dry_level": 100}, "synthesizer": {"gain": 0.5}, "system_exclusive": [tuned]}))
    midi = exported(empty)
    assert after_the_program(named(midi, "Pad")) == [
        tuple(gs_data((0x40, 0x11, 0x1A), 90)), tuple(xg_data((0x08, 0, 0x11), 100)), tuple(octave_tuning_message(0, [10] * 12))]
    # A kit off channel 10 is made a drum part there, and an instrument on channel 10 one that plays an instrument.
    assert before_the_program(named(midi, "Kit")) == [tuple(gs_data((0x40, 0x13, 0x15), 1))]
    assert before_the_program(named(midi, "Bells")) == [tuple(gs_data((0x40, 0x10, 0x15), 0))]
    # In Bandroom's synthesizer each goes to the second 16 channels, and its settings with it.
    made = export_bytes(empty["store"].state)
    assert made.channels == 32 and {(row.port, row.offset) for row in made.schedule if row.port is not None} == {(1, 0), (2, 16)}
    assert made.synthesizer["parts"] == {"16": {"gain": 0.5}}


def test_a_reset_ends_the_bends_and_their_range_whether_named_or_given_as_bytes(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "bend_range": 12, "system_exclusive": [{"section": "A", "bar": 3, "settings": {"bend_range": 8}}]}))
    held = bend_clip([["1:1:0", 5]], key_bend=[{"pitch": "C4", "points": [["1:1:0", -3]]}])
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [held]}))
    later = bend_clip([["1:1:0", 5], ["2:3:0", 5]])
    for reset in ({"message": "gs_reset"}, {"data": GM_OFF}):
        payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 2, **reset}]}))
        # The range at bar 3 changes under no bend: the reset ended both, and neither is sent again.
        made = export_bytes(empty["store"].state)
        assert [(t, m.pitch) for t, m in named(exported(empty), "Keys") if m.type == "pitchwheel"] == [(0, 3413)]
        assert [(row.tick, row.bend) for row in made.beside if isinstance(row, KeyBend)] == [(0, -2048)]
        # After it the synthesizer's 2 semitones are in force: a wider bend cannot be written there ...
        err = error(tool(empty, "write_clips", {"track": "Keys", "clips": [later]}))
        assert err["code"] == "BEND_TOO_WIDE" and "2:3:0" in err["message"]
    # ... until the track's own range is given back.
    own = [{"section": "A", "bar": 2, "settings": {}}]
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": own}))
    payload(tool(empty, "write_clips", {"track": "Keys", "clips": [later]}))
    assert [(t, m.pitch) for t, m in named(exported(empty), "Keys") if m.type == "pitchwheel"] == [(0, 3413), (1920 + 960, 3413)]
    # A bend already written that loses its range to a reset is kept, and told.
    told = {"from": "2:3:0", "to": "2:3:0", "widest": 5, "bend_range": 2}
    assert payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": []}))["bends_beyond_range"] == told
    payload(tool(empty, "set_song_info", {"system_exclusive": []}))
    assert payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 2, "data": GM_OFF}]}))["tracks_beyond_bend_range"] == {"Keys": told}


def test_a_change_of_the_bend_range_sends_a_key_s_bend_again_only_while_it_holds(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 3, "settings": {"bend_range": 4}}]}))

    def key_bends(**bend):
        key = {"section": "A", "kind": "notes", "notes": [], "key_bend": [{"pitch": "E4", "points": [["1:1:0", 0], ["2:1:0", 1]], "shape": "step"}], **bend}
        payload(tool(empty, "write_clips", {"track": "Keys", "clips": [key]}))
        return [(row.tick, row.bend) for row in export_bytes(empty["store"].state).beside if isinstance(row, KeyBend)]

    assert key_bends() == [(0, 0), (1920, 4096), (2 * 1920, 2048)]
    # The channel's bend at bar 2, beat 3 ends the key's own, and the new range does not bring it back.
    assert key_bends(bend=[{"points": [["1:1:0", 0], ["2:3:0", 0.5]], "shape": "step"}]) == [(0, 0), (1920, 4096)]
    assert [(t, m.pitch) for t, m in named(exported(empty), "Keys") if m.type == "pitchwheel"] == [(0, 0), (1920 + 960, 2048), (2 * 1920, 1024)]


def test_the_synthesizers_own_settings_change_at_a_place_beside_the_file(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 2, "synthesizer": {"reverb_gain": 0.5}}]}))
    payload(tool(empty, "set_track", {"track": "Keys", "synthesizer": {"gain": 0.8}, "system_exclusive": [
        {"section": "A", "bar": 2, "settings": {"synthesizer": {"gain": 0.5, "interpolation": None}}}, {"section": "A", "bar": 3, "settings": {}}]}))
    made = export_bytes(empty["store"].state)
    changes = [(row.tick, row.channel, row.settings) for row in made.beside if isinstance(row, SynthesizerChange)]
    assert changes == [(1920, None, {"reverb_gain": 0.5}), (1920, 0, {"gain": 0.5, "interpolation": None}), (2 * 1920, 0, {"gain": 0.8, "interpolation": None})]
    # The file has no place for them, and says so by the fields that set them.
    assert not any(t for t, _ in sysex(named(exported(empty), "Keys"))) and not sysex(track(exported(empty), 0))
    assert made.not_in_file == ["system_exclusive.synthesizer.reverb_gain", "Keys.synthesizer.gain", "Keys.system_exclusive.synthesizer.gain",
                                "Keys.system_exclusive.synthesizer.interpolation"]


def test_the_tracks_own_settings_take_back_only_what_was_set_before_them(empty) -> None:
    build(empty, ("Keys", 0))
    own = {"section": "A", "bar": 2, "settings": {}}
    later = {"section": "A", "bar": 4, "settings": {"octave_tuning": [10] * 12, "bend_range": 4, "synthesizer": {"gain": 0.6}}}

    def at_bar_2(*entries):
        """What goes out where the own settings come back, and the names of what the file cannot carry."""
        payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": list(entries)}))
        made = export_bytes(empty["store"].state)
        return ([m.data if m.type == "sysex" else (m.control, m.value) for t, m in named(exported(empty), "Keys") if t == 1920],
                [row.settings for row in made.beside if isinstance(row, SynthesizerChange) and row.tick == 1920], made.not_in_file)

    # A setting the track has no value of its own for stays as an earlier entry gave it; one given later changes nothing.
    scale = {"section": "A", "bar": 1, "settings": {"gs": {"scale_tuning": [25] * 12}}}
    assert at_bar_2(scale, own) == ([], [], [])
    assert at_bar_2(scale, own, later) == ([], [], ["Keys.system_exclusive.synthesizer.gain"])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}], "order": ["A"]}))
    assert export_bytes(empty["store"].state).not_in_file == []
    # Given before, each is taken back, once.
    before, in_tune, gain = {**later, "bar": 1}, tuple(octave_tuning_message(0, [0] * 12)), ["Keys.system_exclusive.synthesizer.gain"]
    assert at_bar_2(before, own, {"section": "A", "bar": 3, "settings": {}}) == (
        [(101, 0), (100, 0), (6, 2), (38, 0), (101, 127), (100, 127), in_tune], [{"gain": 1}], gain)
    assert not [t for t, m in named(exported(empty), "Keys") if t == 2 * 1920 and m.type in ("sysex", "control_change")]
    # What something sent since took over is not taken back: a reset ends all but the synthesizer's own settings, and the
    # scale tuning is written over the octave's, but in General MIDI 1, which takes none, so the octave's still holds.
    octave, scale = {"section": "A", "bar": 1, "settings": {"octave_tuning": [10] * 12}}, {**scale, "beat": 3}
    assert at_bar_2(before, {"section": "A", "bar": 1, "beat": 2, "message": "gs_reset"}, scale, own) == ([], [{"gain": 1}], gain)
    assert at_bar_2(octave, scale, own) == ([], [], [])
    assert at_bar_2(scale, {**octave, "beat": 4}, own) == ([in_tune], [], [])
    assert at_bar_2({"section": "A", "bar": 1, "message": "gm_on"}, octave, scale, own) == ([in_tune], [], [])


def test_a_tracks_settings_go_out_again_where_an_entry_places_them(empty) -> None:
    build(empty, ("Keys", 0), ("Drums", "drums"))
    payload(tool(empty, "set_track", {"track": "Keys", "bend_range": 12, "fine_tuning": -25, "gs": {"eq": False, "velocity_sense_depth": 80}}))
    entries = [{"section": "A", "bar": 2, "settings": {"fine_tuning": 50, "gs": {"velocity_sense_depth": 90}}}, {"section": "A", "bar": 3, "settings": {}}]
    assert payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": entries}))["system_exclusive"] == entries
    payload(tool(empty, "set_track", {"track": "Drums", "gs": {"drum_map": 2}, "system_exclusive": [{"section": "A", "bar": 2, "settings": {"gs": {"drum_map": 1}}}]}))
    midi = exported(empty)
    keys = named(midi, "Keys")

    def sent(tick):
        return [m.data if m.type == "sysex" else (m.control, m.value) for t, m in keys
                if t == tick and (m.type == "sysex" or m.type == "control_change" and m.control in (100, 101, 6, 38))]

    # RPN 0 (12 semitones) and 1 (the fine tuning's 14 bits), none selected, then the GS part settings.
    bend_range, none = [(101, 0), (100, 0), (6, 12), (38, 0)], [(101, 127), (100, 127)]
    own = [*bend_range, (101, 0), (100, 1), (6, 48), (38, 0), *none, *map(tuple, part_messages(0, {"gs": {"eq": False, "velocity_sense_depth": 80}}))]
    # An entry sends what it gives and nothing else; an empty one sends the track's own again.
    given = [(101, 0), (100, 1), (6, 96), (38, 0), *none, *map(tuple, part_messages(0, {"gs": {"velocity_sense_depth": 90}}))]
    assert [sent(bar * 1920) for bar in range(4)] == [own, given, own, []]
    # The map a drum track's entry gives is sent as it is given; the track can be on either, so it is told with both.
    assert sysex(named(midi, "Drums")) == [(0, tuple(gs_data((0x40, 0x10, 0x15), 2))), (1920, tuple(gs_data((0x40, 0x10, 0x15), 1)))]
    payload(tool(empty, "create_track", {"track": "Kit", "instrument": "drums"}))
    made = payload(tool(empty, "set_track", {"track": "Kit", "gs": {"drum_map": 2}, "system_exclusive": [
        {"section": "A", "bar": 1, "drum_keys": {"gs_map": number, "keys": [{"key": 46, "assign_group": 1}]}} for number in (1, 2)]}))
    assert made["shared_addresses"] == {"gs_map 1": ["Drums"], "gs_map 2": ["Drums", "Kit"]}


def test_an_entry_sends_a_drum_part_only_where_it_gives_one_or_the_kit_is_selected_after_it(empty) -> None:
    # A drum part message can select another kit by its numbers alone, so changing another setting sends none.
    build(empty, ("Drums", "drums"), ("Kit", "drums"))
    payload(tool(empty, "set_track", {"track": "Kit", "xg": {"dry_level": 100}, "instrument_changes": [{"section": "A", "bar": 4, "instrument": "drums"}], "system_exclusive": [
        {"section": "A", "bar": 2, "settings": {"xg": {"velocity_sense_depth": 82}}}, {"section": "A", "bar": 3, "settings": {}}, {"section": "A", "bar": 4, "message": "gs_reset"}, {"section": "A", "bar": 4, "settings": {}}]}))
    kit = named(exported(empty), "Kit")
    dry, velocity = tuple(xg_data((0x08, 0, 0x11), 100)), tuple(xg_data((0x08, 0, 0x0C), 82))
    assert [(t, data) for t, data in sysex(kit) if t] == [
        (1920, velocity), (2 * 1920, dry), (3 * 1920, GS_RESET), (3 * 1920, tuple(drum_part_data(0))), (3 * 1920, dry)]
    # After a reset the channel is a drum part again before its kit is selected, as at the start.
    restored = [m.data if m.type == "sysex" else m.type for t, m in kit if t == 3 * 1920 and m.type in ("sysex", "program_change")]
    assert restored == [GS_RESET, tuple(drum_part_data(0)), dry, "program_change"]


def test_a_drum_map_and_a_drum_setup_the_synthesizer_keeps_as_one_are_told_as_shared(empty) -> None:
    build(empty, ("Drums", "drums"), ("Kit", "drums"), ("Third", "drums"))
    payload(tool(empty, "set_track", {"track": "Kit", "xg": {"part_mode": "drum_setup1"}}))

    def shared(track, kit, number, key=38):
        entries = [{"section": "A", "bar": 1, "drum_keys": {kit: number, "keys": [{"key": key, "note_on": False}]}}]
        return payload(tool(empty, "set_track", {"track": track, "system_exclusive": entries}))["shared_addresses"][f"{kit} {number}"]

    payload(tool(empty, "set_track", {"track": "Third", "gs": {"drum_map": 2}}))
    assert shared("Third", "gs_map", 2) == ["Kit", "Third"] == shared("Kit", "xg_setup", 1)
    payload(tool(empty, "set_track", {"track": "Third", "gs": {"drum_map": 1}}))
    payload(tool(empty, "set_track", {"track": "Kit", "xg": {"part_mode": "drum"}}))
    assert shared("Third", "gs_map", 1) == ["Drums", "Kit", "Third"] and shared("Kit", "xg_setup", 1, key=40) == []
    # In XG the track on channel 10 starts on the setup GS calls map 2.
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "xg_on"}]}))
    assert shared("Third", "gs_map", 2) == ["Drums"]


def test_wrong_named_entries_and_settings_are_refused(empty) -> None:
    build(empty, ("Drums", "drums"), ("Keys", 0))
    revision = empty["store"].latest_revision()
    song, keys = "set_song_info", "set_track"
    for tool_name, args, code, where in (
        (song, {"master": {}}, "BAD_SYSTEM_EXCLUSIVE", "master"),
        (song, {"master": {"volume": 16384}}, "BAD_SYSTEM_EXCLUSIVE", "master.volume"),
        (song, {"master": {"volume": None}}, "BAD_SYSTEM_EXCLUSIVE", "master.volume"),
        (song, {"key_tuning": {"program": 0, "keys": [{"key": 0, "cents": -1}]}}, "BAD_SYSTEM_EXCLUSIVE", "key_tuning.keys[0].cents"),
        (song, {"user_drum_set": {"set": 3, "keys": [{"key": 38, "level": 1}]}}, "BAD_SYSTEM_EXCLUSIVE", "user_drum_set.set"),
        (song, {"user_drum_set": {"set": 1, "keys": [{"key": 38, "soundfont": "a.sf2"}]}}, "BAD_SYSTEM_EXCLUSIVE", "user_drum_set.keys[0]"),
        (song, {"effects": {"gs_insertion": {"parameters": {"drive": 1}}}}, "BAD_SYSTEM_EXCLUSIVE", "effects.gs_insertion"),
        (song, {"effects": {"gs_insertion": {"type": "overdrive", "parameters": {"drive": 128}}}}, "BAD_SYSTEM_EXCLUSIVE", "effects.gs_insertion.parameters.drive"),
        (song, {"drum_keys": {"gs_map": 1, "keys": [{"key": 46, "note_off": True}]}}, "BAD_SYSTEM_EXCLUSIVE", "drum_keys"),  # a track's
        (keys, {"master": {"volume": 1}}, "BAD_SYSTEM_EXCLUSIVE", "master"),  # the song's
        (song, {"synthesizer": {"gain": None}}, "BAD_SYSTEM_EXCLUSIVE", "synthesizer.gain"),  # an entry says a value
        (keys, {"synthesizer": {"gain": 1}}, "BAD_SYSTEM_EXCLUSIVE", "synthesizer"),  # the song's; a track's are its settings
        (keys, {"settings": {"synthesizer": {"gain": None}}}, "BAD_SYSTEM_EXCLUSIVE", "settings.synthesizer.gain"),
        (keys, {"settings": {"octave_tuning": [0] * 11}}, "BAD_SYSTEM_EXCLUSIVE", "settings.octave_tuning"),
        (keys, {"settings": {"octave_tuning": [100] + [0] * 11}}, "BAD_SYSTEM_EXCLUSIVE", "settings.octave_tuning"),
        (keys, {"settings": {"bend_range": 128}}, "BAD_SYSTEM_EXCLUSIVE", "settings.bend_range"),
        (keys, {"settings": {"gs": {"pan": 0}}}, "BAD_SYSTEM_EXCLUSIVE", "settings.gs.pan"),  # a part's 0 is random
        (keys, {"drum_keys": {"gs_map": 1, "keys": [{"key": 46, "note_off": True}]}}, "BAD_SYSTEM_EXCLUSIVE", "drum_keys"),  # a drum track's
    ):
        err = error(tool(empty, tool_name, {**({"track": "Keys"} if tool_name == keys else {}), "system_exclusive": [{"section": "A", "bar": 1, **args}]}))
        assert (err["code"], err["where"]) == (code, f"system_exclusive[0].{where}"), args
    for args, code, where in (
        ({"xg": {"dry_level": 128}}, "BAD_XG", "xg.dry_level"),
        ({"xg": {"modulation_to_lfo1_pitch": 10}}, "BAD_XG", "xg.modulation_to_lfo1_pitch"),  # XG's is the track's modulation_depth_range
        ({"xg": {"eq": True}}, "BAD_XG", "xg"),
        ({"synthesizer": {"gain": -0.5}}, "BAD_SYNTHESIZER", "synthesizer.gain"),
        ({"synthesizer": {"reverb_gain": 1}}, "BAD_SYNTHESIZER", "synthesizer"),  # the song's
    ):
        err = error(tool(empty, "set_track", {"track": "Keys", **args}))
        assert (err["code"], err["where"]) == (code, where), args
    assert empty["store"].latest_revision() == revision


def test_reset_messages_go_wherever_a_file_may_carry_them(empty) -> None:
    # MIDI and SMF limit neither how many there are nor where: a later one, or one on a track, is kept and sent there.
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "gm_on"}, {"section": "A", "bar": 1, "message": "gs_reset"}, {"section": "A", "bar": 3, "data": XG_ON}]}))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 2, "beat": 2, "data": list(GS_RESET)}]}))
    midi = exported(empty)
    assert sysex(track(midi, 0))[:2] == [(0, (0x7E, 0x7F, 0x09, 0x01)), (0, GS_RESET)] and (2 * 1920, tuple(XG_ON)) in sysex(track(midi, 0))
    assert sysex(named(midi, "Keys")) == [(1920 + 480, GS_RESET)]
    state = empty["store"].state  # the entry keeps its section by its id
    assert state["tracks"]["Keys"]["system_exclusive"] == [{"section": state["structure"]["sections"]["A"]["id"], "bar": 2, "beat": 2, "message": "gs_reset"}]
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"section": "A", "bar": 2, "data": gs_data((0x50, 0x00, 0x7F), 0x00)}]}))
    # A track's events are counted where the file sends them: one kept past the end is not. The studio is told the song
    # sends bytes only the synthesizer applies, so it sets no track's mix as the song plays (playback.js mixesLive),
    # until only the resets by name are played.
    view = timeline(empty["store"].state, nothing_held(empty["store"].state["revision"]))
    assert view["tracks"][0]["exclusive_played"] == [[1920, "system_exclusive"]] and view["exclusive_data"]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    view = timeline(empty["store"].state, nothing_held(empty["store"].state["revision"]))
    assert view["tracks"][0]["exclusive_played"] == [] and not view["exclusive_data"]
