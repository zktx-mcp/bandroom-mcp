"""System exclusive and sequencer-specific events on the song's bars, a track's GS part settings and
its delay send, from the tool to the bytes in the file."""

from __future__ import annotations

from bandroom.core.state import state_hash
from bandroom.core.views import timeline
from bandroom.export.mix import DELAY
from bandroom.export.system_exclusive import RESET_MESSAGES, drum_part_data, gs_data, part_messages, reset_system

from .conftest import new_occurrences, error, payload, tool
from .midi_view import exported, named, track

GS_RESET = (0x41, 0x10, 0x42, 0x12, 0x40, 0x00, 0x7F, 0x00, 0x41)
EFX_TYPE = (0x41, 0x10, 0x42, 0x12, 0x40, 0x03, 0x00, 0x01, 0x11, 0x2B)  # GS insertion effect type 01 11


def build(song, *tracks: tuple[str, object]) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 4}], "occurrences": new_occurrences("A")}))
    for name, instrument in tracks:
        payload(tool(song, "create_track", {"track": name, "instrument": instrument}))


def sysex(events) -> list[tuple[int, tuple[int, ...]]]:
    return [(t, m.data) for t, m in events if m.type == "sysex"]


GM2_ON = [0x7E, 0x7F, 0x09, 0x03]
XG_ON = [0x43, 0x10, 0x4C, 0x00, 0x00, 0x7E, 0x00]


def test_system_messages_are_the_standard_bytes() -> None:
    # The Roland GS reset as the SC-8850 manual writes it.
    assert tuple(gs_data((0x40, 0x00, 0x7F), 0x00)) == GS_RESET
    # The Roland checksum makes address, data and checksum add up to a multiple of 128 (SC-8850 manual's example).
    assert gs_data((0x40, 0x11, 0x1C), 0x00) == [0x41, 0x10, 0x42, 0x12, 0x40, 0x11, 0x1C, 0x00, 0x13]
    # Parts 1-9 are channels 1-9, part 0 is channel 10 and parts A-F are channels 11-16.
    assert [part_messages(channel, {"eq": True})[0][5] for channel in (0, 8, 9, 10, 15)] == [0x41, 0x49, 0x40, 0x4A, 0x4F]
    assert drum_part_data(10) == gs_data((0x40, 0x1A, 0x15), 1)


def test_reset_messages_are_told_by_their_bytes() -> None:
    # The system each sets, on a device or in the studio's synthesizer, whatever the device number.
    for data, system in (
        (RESET_MESSAGES["gm_on"], "gm"), ([0x7E, 0x10, 0x09, 0x01], "gm"), ([0x7E, 0x7F, 0x09, 0x02], "gs"), (GM2_ON, "gm2"),
        (RESET_MESSAGES["gs_reset"], "gs"), (gs_data((0x00, 0x00, 0x7F), 0x00), "gs"), (gs_data((0x00, 0x00, 0x7F), 0x01), "gs"),
        (gs_data((0x40, 0x00, 0x7F), 0x7F), "gm"), (gs_data((0x50, 0x00, 0x7F), 0x00), "gs"),
        (XG_ON, "xg"), ([0x43, 0x11, 0x4C, 0x00, 0x00, 0x7F, 0x00], "xg"), ([0x43, 0x00, 0x4C, 0x00, 0x00, 0x7E, 0x00], "xg"),
    ):  # fmt: skip
        assert reset_system(list(data), "gs") == system, data
    for data in (
        EFX_TYPE, gs_data((0x40, 0x11, 0x40), 0), gs_data((0x00, 0x00, 0x7F), 0x05), [0x7E, 0x7F, 0x08, 0x01],
        [0x43, 0x30, 0x4C, 0x00, 0x00, 0x7E, 0x00], [0x43, 0x10, 0x4C, 0x00, 0x00, 0x7E], [0x7D, 0x01],
    ):  # fmt: skip
        assert reset_system(list(data), "gs") is None, data
    # In General MIDI 1 the studio's synthesizer reads no Roland message but the system mode set and those at 40 00 7F.
    assert reset_system(gs_data((0x50, 0x00, 0x7F), 0x00), "gm") is None
    for data, system in ((gs_data((0x00, 0x00, 0x7F), 0x01), "gs"), (RESET_MESSAGES["gs_reset"], "gs"), (XG_ON, "xg")):
        assert reset_system(data, "gm") == system, data


def test_the_song_sends_its_system_exclusive_first_on_the_conductor(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_effects", {"reverb": {"type": "hall1"}}))
    made = payload(tool(empty, "set_song_info", {
        "sequence_number": 3,
        "system_exclusive": [{"bar": 1, "message": "gs_reset"}, {"bar": 3, "beat": 2, "data": list(EFX_TYPE)}],
        "sequencer_specific": [{"bar": 1, "data": [0x00, 0x00, 0x41, 0x01, 0xFF]}],
    }))  # fmt: skip
    assert made["system_exclusive"] == [{"bar": 1, "message": "gs_reset"}, {"bar": 3, "beat": 2, "data": list(EFX_TYPE)}]
    conductor = track(exported(empty), 0)
    # The sequence number stays first; the reset comes before the effects; the later message at its own position.
    assert conductor[0][1].type == "sequence_number"
    assert sysex(conductor)[:2] == [(0, GS_RESET), (0, tuple(gs_data((0x40, 0x01, 0x30), 3)))]
    assert sysex(conductor)[-1] == (2 * 1920 + 480, EFX_TYPE)
    # One Bandroom does not name goes as bytes, at the start too; bytes that are a named one are kept by its name.
    assert payload(tool(empty, "set_song_info", {"system_exclusive": [{"bar": 1, "data": XG_ON}]}))["system_exclusive"] == [{"bar": 1, "data": XG_ON}]
    assert sysex(track(exported(empty), 0))[0] == (0, tuple(XG_ON))
    assert payload(tool(empty, "set_song_info", {"system_exclusive": [{"bar": 1, "data": list(GS_RESET)}]}))["system_exclusive"] == [{"bar": 1, "message": "gs_reset"}]
    assert [(t, m.data) for t, m in conductor if m.type == "sequencer_specific"] == [(0, (0x00, 0x00, 0x41, 0x01, 0xFF))]
    # An empty list takes them away.
    payload(tool(empty, "set_song_info", {"system_exclusive": [], "sequencer_specific": []}))
    assert "system_exclusive" not in empty["store"].state["song"] and not any(m.type == "sequencer_specific" for _, m in track(exported(empty), 0))


def test_a_track_sends_its_system_exclusive_before_its_channel_messages(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"bar": 1, "data": [0x7D, 0x01]}], "sequencer_specific": [{"bar": 2, "data": [0x7D, 1]}]}))
    keys = named(exported(empty), "Keys")
    first_channel_message = next(i for i, (_, m) in enumerate(keys) if m.channel is not None)
    assert [i for i, (_, m) in enumerate(keys) if m.type == "sysex"] == [first_channel_message - 1]
    assert sysex(keys) == [(0, (0x7D, 0x01))]
    assert [(t, m.data) for t, m in keys if m.type == "sequencer_specific"] == [(1920, (0x7D, 1))]


def test_messages_past_the_end_are_kept_but_not_sent(empty) -> None:
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"bar": 4, "data": [0x7D, 0]}]}))
    payload(tool(empty, "set_song_info", {"sequencer_specific": [{"bar": 4, "data": [0x7D]}]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    assert shorter["not_played"] == ["sequencer_specific[0] at bar 4", "Keys.system_exclusive[0] at bar 4"]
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
    # The mix comes after them: its pan is the part's pan, so a GS part pan would not last.
    last = max(i for i, m in enumerate(at_start) if m.type == "sysex")
    assert any(m.type == "control_change" and m.control == 10 for m in at_start[last:])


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
        ("set_song_info", {"system_exclusive": [{"bar": 1, "message": "gs_on"}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].message"),
        ("set_song_info", {"system_exclusive": [{"bar": 1, "message": ["gm_on"]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].message"),
        ("set_song_info", {"system_exclusive": [{"bar": 1, "message": {"a": 1}}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].message"),
        ("set_song_info", {"system_exclusive": [{"bar": 1, "data": []}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        ("set_song_info", {"sequencer_specific": [{"bar": 1, "data": []}]}, "BAD_META", "sequencer_specific[0].data"),
        ("set_track", {"track": "Keys", "mode_messages": [{"bar": 1, "message": ["mono_on"]}]}, "BAD_MODE_MESSAGE", "mode_messages[0].message"),
        ("set_song_info", {"system_exclusive": [{"bar": 1, "data": [0xF0, 0x7D]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        ("set_song_info", {"system_exclusive": [{"bar": 1, "message": "gm_on", "data": [0x7D]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0]"),
        ("set_song_info", {"system_exclusive": [{"bar": 1}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0]"),
        ("set_song_info", {"sequencer_specific": [{"bar": 1, "data": [256]}]}, "BAD_META", "sequencer_specific[0].data"),
        ("set_track", {"track": "Keys", "system_exclusive": [{"bar": 1, "data": "F0 7D F7"}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        # A manufacturer ID that starts with 0 takes three bytes.
        ("set_song_info", {"system_exclusive": [{"bar": 1, "data": [0x00, 0x20]}]}, "BAD_SYSTEM_EXCLUSIVE", "system_exclusive[0].data"),
        ("set_song_info", {"sequencer_specific": [{"bar": 1, "data": [0x00]}]}, "BAD_META", "sequencer_specific[0].data"),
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
    assert sysex(kit) == [(0, tuple(drum_part_data(channel))), (0, tuple(part_messages(channel, {"velocity_sense_depth": 100})[0]))]
    # The drum part message comes before the kit's bank and program, which a GS synthesizer reads as a drum kit then.
    first_program = next(i for i, (_, m) in enumerate(kit) if m.type == "program_change")
    assert next(i for i, (_, m) in enumerate(kit) if m.type == "sysex") < first_program


def test_reset_messages_go_wherever_a_file_may_carry_them(empty) -> None:
    # MIDI and SMF limit neither how many there are nor where: a later one, or one on a track, is kept and sent there.
    build(empty, ("Keys", 0))
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"bar": 1, "message": "gm_on"}, {"bar": 1, "message": "gs_reset"}, {"bar": 3, "data": XG_ON}]}))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"bar": 2, "beat": 2, "data": list(GS_RESET)}]}))
    midi = exported(empty)
    assert sysex(track(midi, 0))[:2] == [(0, (0x7E, 0x7F, 0x09, 0x01)), (0, GS_RESET)] and (2 * 1920, tuple(XG_ON)) in sysex(track(midi, 0))
    assert sysex(named(midi, "Keys")) == [(1920 + 480, GS_RESET)]
    assert empty["store"].state["tracks"]["Keys"]["system_exclusive"] == [{"bar": 2, "beat": 2, "message": "gs_reset"}]
    # The studio is told the system each one the file sends resets to, in the order they go out; one past the end is not sent.
    assert timeline(empty["store"].state)["info"]["reset_messages"] == [[0, "gm"], [0, "gs"], [1920 + 480, "gs"], [2 * 1920, "xg"]]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")}))
    assert timeline(empty["store"].state)["info"]["reset_messages"] == [[0, "gm"], [0, "gs"], [1920 + 480, "gs"]]
    # At one tick in list order, not by name; after General MIDI 1 a GS reset at 50 00 7F resets nothing.
    payload(tool(empty, "set_song_info", {"system_exclusive": [{"bar": 1, "message": "gs_reset"}, {"bar": 1, "message": "gm_on"}]}))
    payload(tool(empty, "set_track", {"track": "Keys", "system_exclusive": [{"bar": 2, "data": gs_data((0x50, 0x00, 0x7F), 0x00)}]}))
    assert timeline(empty["store"].state)["info"]["reset_messages"] == [[0, "gs"], [0, "gm"]]
    # A track's events are counted where the file sends them: one kept past the end is not.
    assert timeline(empty["store"].state)["tracks"][0]["exclusive_played"] == [[1920, "system_exclusive"]]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "occurrences": new_occurrences("A")}))
    assert timeline(empty["store"].state)["tracks"][0]["exclusive_played"] == []
