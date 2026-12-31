"""What of MIDI the tools can write, each checked by reading the exported file back.

Songs are written and imported through the MCP tools only. Every entry in SUPPORTED names
something a Standard MIDI File can carry and has a check below that finds it
in the exported bytes, as written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bandroom.dsl.automation import CONTROLLER_NAMES
from bandroom.export.system_exclusive import gs_data
from bandroom.midi.read import MidiFile, paired_notes

from .conftest import Session, new_project, opened, payload, tool, use_soundfonts
from .midi_view import exported, tempos, track
from .support import smf

OTHER_CONTROLLERS = (4, 84, 95)  # controllers without a name, given by number
B_START = 3840  # section B starts at bar 3
SONG_END = B_START + 1440  # after its one bar of 3/4
SUPPORTED = (
    "smf.type0", "smf.type2", "smf.smpte_division", "smf.type1", "smf.ppq480", "channel.drums_on_10", "channel.one_per_track", "channel.more_than_16",
    "channel.of_a_note", "channel.of_a_curve", "channel.setup", "channel.melodic_on_10", "meta.port", "meta.channel_prefix",
    "note.on_off", "note.velocity", "note.release_velocity", "note.off_grid_ticks", "note.same_pitch_overlap", "note.cross_section",
    "program.at_start", "program.mid_track", "bank.select", "bank.drum_kits", "channel.second_drum_part", "controller.named", "controller.by_number", "controller.segment_shapes", "pressure.channel", "pitch_bend",
    "rpn.bend_range", "gs.reverb", "gs.chorus",
    "meta.track_name", "meta.lyric", "meta.marker", "meta.tempo", "meta.time_signature", "meta.key_signature",
    "meta.end_of_track", "meta.text", "meta.instrument_name", "meta.sequence_number", "meta.copyright", "meta.cue_point",
    "meta.program_name", "meta.device_name", "meta.smpte_offset",
    "rpn.fine_tuning", "rpn.coarse_tuning", "rpn.modulation_depth", "nrpn", "note.poly_pressure", "bank.lsb",
    "mode.all_sound_off", "mode.reset_controllers", "mode.all_notes_off", "mode.omni_mono_poly", "mode.local_control",
    "channel.single_messages", "order.same_tick",
    "gs.delay", "gs.eq", "gs.part_settings", "system.gm_on", "system.gs_reset", "system.other_sysex", "meta.sequencer_specific",
)  # fmt: skip
EFX_TYPE = [0x41, 0x10, 0x42, 0x12, 0x40, 0x03, 0x00, 0x01, 0x11, 0x2B]  # GS insertion effect type 01 11, as the SC-8850 manual writes it
SCALE = [0, -10, 4, -6, 8, -2, -12, 2, -8, 6, -4, 10]


@pytest.fixture(scope="module")
def midi(tmp_path_factory: pytest.TempPathFactory) -> MidiFile:
    """The song, written once for every check: building it takes most of this module's time."""
    root = tmp_path_factory.mktemp("coverage")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(root))  # nothing here may use the real home folder
        with opened(new_project(root).workspace) as empty:
            write_song(empty)
            return exported(empty)


def patch(address: int, value: int) -> list[int]:
    """A GS data set for patch parameter 40 01 <address> (reverb, chorus, delay)."""
    return gs_data((0x40, 0x01, address), value)


def write_song(empty: Session) -> None:
    use_soundfonts(empty["ws"])  # a variation of program 0 at bank 8, and the Brush kit
    payload(tool(empty, "set_structure", {"order": ["A", "B"], "sections": [
        {"name": "A", "bars": 2, "chords": "C | G", "tempo_map": [{"bar": 2, "bpm": 80}, {"bar": 2, "beat": 2, "tick": 240, "bpm": 84}]},
        {"name": "B", "bars": 1},
    ]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "time_sig": "3/4", "key": "E", "metronome": {"clocks_per_click": 72}}]}))
    payload(tool(empty, "set_song_info", {
        "copyright": "(c) 2026 Test", "sequence_number": 3, "smpte_offset": {"frame_rate": 25, "minutes": 2, "frames": 12},
        "markers": [{"section": "A", "bar": 2, "beat": 3, "text": "turn"}], "cue_points": [{"section": "B", "bar": 1, "text": "door"}],
        "texts": [{"section": "A", "bar": 1, "beat": 2, "text": "count in"}],
    }))
    payload(tool(empty, "set_song_info", {
        "system_exclusive": [{"section": "A", "bar": 1, "message": "gm_on"}, {"section": "A", "bar": 1, "message": "gs_reset"}, {"section": "A", "bar": 2, "data": EFX_TYPE}],
        "sequencer_specific": [{"section": "A", "bar": 1, "data": [0x00, 0x00, 0x41, 0x7F]}],
    }))  # a GM System On then a GS Reset, as many GS files begin
    payload(tool(empty, "set_effects", {
        "reverb": {"type": "hall1", "time": 90}, "chorus": {"type": "chorus2", "level": 50},
        "delay": {"type": "pan_delay2", "time": 100, "feedback": -8}, "eq": {"high_frequency": 6000, "high_gain": 4},
    }))  # fmt: skip
    payload(tool(empty, "create_track", {
        "track": "Lead", "instrument": "Violin", "bend_range": 12, "fine_tuning": -12.5, "coarse_tuning": -12, "modulation_depth_range": 0.75,
        "gs": {"scale_tuning": SCALE, "channel_pressure_to_lfo1_pitch": 30, "efx": True},
    }))  # fmt: skip
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "Brush"}))
    payload(tool(empty, "create_track", {"track": "Perc", "instrument": "drums"}))
    payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"section": "A", "bar": 2, "instrument": "Mellow Grand Piano", "midi_instrument_name": "Piano, soft", "program_name": "Mellow"}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "program_name": "Bright Lead", "device_name": "Synth A", "texts": [
        {"section": "A", "bar": 2, "text": "softer"}, {"section": "A", "bar": 2, "beat": 4, "text": "oh ", "kind": "lyric"},
        {"section": "B", "bar": 1, "text": "solo", "kind": "marker"}, {"section": "B", "bar": 1, "beat": 2, "text": "lights", "kind": "cue"},
    ]}))
    payload(tool(empty, "set_track", {"track": "Lead", "mode_messages": [
        {"section": "A", "bar": 1, "message": "mono_on"}, {"section": "A", "bar": 2, "message": "poly_on"},
        {"section": "A", "bar": 2, "beat": 2, "message": "omni_off"}, {"section": "A", "bar": 2, "beat": 2, "message": "omni_on"},
        {"section": "B", "bar": 1, "message": "all_notes_off"}, {"section": "B", "bar": 1, "message": "reset_all_controllers"},
        {"section": "B", "bar": 1, "beat": 2, "message": "local_control", "on": False}, {"section": "B", "bar": 1, "beat": 3, "message": "all_sound_off"},
    ]}))  # fmt: skip
    payload(tool(empty, "create_track", {"track": "Organ", "instrument": {"program": 16, "bank_lsb": 3}, "mix": {"delay": 40}}))
    payload(tool(empty, "set_track", {"track": "Organ", "track_end": {"section": "B", "bar": 1, "beat": 3}, "channel_messages": [
        # the song plays the organ's own sound first, then one it selects by its numbers, and sets a parameter step by step
        {"section": "A", "bar": 2, "controller": 0, "value": 1, "program_name": "Pipes"}, {"section": "A", "bar": 2, "controller": 32, "value": 2}, {"section": "A", "bar": 2, "program": 19},
        {"section": "A", "bar": 2, "beat": 2, "controller": 101, "value": 0}, {"section": "A", "bar": 2, "beat": 2, "controller": 100, "value": 1},
        {"section": "A", "bar": 2, "beat": 2, "controller": 6, "value": 64}, {"section": "A", "bar": 2, "beat": 2, "controller": 96, "value": 0},
        {"section": "A", "bar": 2, "beat": 3, "controller": 99, "value": 1}, {"section": "A", "bar": 2, "beat": 3, "controller": 98, "value": 8},
        {"section": "A", "bar": 2, "beat": 3, "controller": 97, "value": 0}, {"section": "A", "bar": 2, "beat": 4, "pitch_bend": -4096},
        {"section": "B", "bar": 1, "pitch_bend": 0, "tick_order": 1},  # after the note that starts there
    ]}))  # fmt: skip
    shapes = {"modulation": "step", "expression": "smooth"}  # the rest join their points in straight lines
    automation = [{"controller": name, "points": [["1:1:0", 100], ["2:1:0", 20]], "shape": shapes.get(name, "linear")} for name in CONTROLLER_NAMES]
    automation += [{"controller": number, "points": [["1:1:0", 100], ["2:1:0", 20]]} for number in OTHER_CONTROLLERS]
    lead = {
        "section": "A", "kind": "notes",
        "notes": [{"position": "1:1:7", "pitch": "E5", "duration": 457, "velocity": 83, "release_velocity": 41, "lyric": "la "}, {"position": "2:1:0", "pitch": "G5", "duration": "2n", "velocity": 64},
                  {"position": "2:2:0", "pitch": "G5", "duration": 2400, "velocity": 70}],  # overlaps the G5 before it and runs on into B
        "controllers": automation,
        "bend": [{"points": [["1:1:0", 0], ["1:2:0", -7.5]]}],
        "pressure": [{"points": [["1:1:0", 0], ["1:3:0", 90]]}],
        "key_pressure": [{"pitch": "E5", "points": [["1:1:0", 0], ["1:2:0", 80]]}, {"pitch": 79, "points": [["2:1:0", 30], ["2:2:0", 0]], "shape": "step"}],
        "parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 64], ["1:2:0", 64, "step"], ["2:1:0", 90]]}, {"nrpn": [20, 5], "points": [["1:1:0", 10.5]]}],
    }  # fmt: skip
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [lead]}))
    payload(tool(empty, "write_clips", {"track": "Organ", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]}]}))
    for drums in ("Drums", "Perc"):
        payload(tool(empty, "write_clips", {"track": drums, "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n", "velocity": 100}]}]}))
    # two strings of one track on two channels of port 2, one of them channel 10, and one message to a channel of port 1
    payload(tool(empty, "create_track", {"track": "Duo", "instrument": "Cello", "port": 2, "channel": 10, "setup_channels": [{"channel": 11}]}))
    payload(tool(empty, "set_track", {
        "track": "Duo", "mode_messages": [{"section": "B", "bar": 1, "message": "all_notes_off", "port": 1, "channel": 16}],
        "channel_prefixes": [{"section": "A", "bar": 1, "channel": 11}], "texts": [{"section": "A", "bar": 1, "text": "upper string"}],
    }))
    payload(tool(empty, "write_clips", {"track": "Duo", "clips": [{
        "section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "2n"}, {"position": "1:1:0", "pitch": "E4", "duration": "2n", "channel": 11}],
        "bend": [{"points": [["1:2:0", 1]]}, {"channel": 11, "points": [["1:2:0", -1]]}],
    }]}))


def check(feature: str, midi: MidiFile) -> None:
    conductor, lead, drums, perc, organ, duo = (track(midi, i) for i in range(midi.track_count))
    msgs = [m for _, m in lead]
    if feature == "smf.type1":
        assert midi.format == 1 and midi.track_count == 6
    elif feature == "smf.ppq480":
        assert midi.ticks_per_beat == 480
    elif feature == "channel.drums_on_10":
        assert {m.channel for _, m in drums if not m.is_meta} == {9}
    elif feature == "channel.one_per_track":
        assert {m.channel for m in msgs if not m.is_meta and m.type != "sysex"} == {0}
    elif feature == "channel.of_a_note":
        assert [(t, m.channel, m.note) for t, m in duo if m.type in ("note_on", "note_off")] == [(0, 9, 60), (0, 10, 64), (960, 9, 60), (960, 10, 64)]
    elif feature == "channel.of_a_curve":  # two bends at one tick, each of its own string
        assert [(t, m.channel, m.pitch) for t, m in duo if m.type == "pitchwheel"] == [(480, 9, 4096), (480, 10, -4096)]
    elif feature == "channel.setup":  # both channels get the instrument and the mix
        assert [(m.channel, m.program) for _, m in duo if m.type == "program_change"] == [(9, 42), (10, 42)]
        assert [m.channel for _, m in duo if m.type == "control_change" and m.control == 7] == [9, 10]
    elif feature == "channel.melodic_on_10":  # GS: its part 10 (block 0) plays no rhythm; channel 11 needs nothing
        assert [m.data[4:8] for _, m in duo if m.type == "sysex"] == [(0x40, 0x10, 0x15, 0x00)]
    elif feature == "channel.more_than_16":  # two tracks play on channel 10, each of its own port
        played = set()
        for name, read in (("Drums", drums), ("Duo", duo)):
            port = None
            for _, m in read:
                port = m.port if m.type == "midi_port" else port
                if m.type == "note_on" and m.channel == 9:
                    played.add((name, port))
        assert played == {("Drums", 0), ("Duo", 1)}
    elif feature == "meta.port":  # every track says its port after its names, and again where it changes
        ports = [[(t, m.port) for t, m in read if m.type == "midi_port"] for read in (conductor, lead, drums, perc, organ, duo)]
        assert ports == [*[[(0, 0)]] * 5, [(0, 1), (B_START, 0)]]
        opening = [m.type for _, m in duo][: [m.type for _, m in duo].index("midi_port")]
        assert opening[0] == "track_name" and set(opening) == {"track_name", "text"}
        assert [(t, m.channel, m.control) for t, m in duo if t == B_START and m.type == "control_change"] == [(B_START, 15, 123)]
    elif feature == "meta.channel_prefix":
        kinds = [(m.type, m.channel) for _, m in duo]
        at = kinds.index(("channel_prefix", 10))
        assert kinds[at + 1] == ("text", None) and duo[at + 1][1].text == "upper string"
    elif feature == "note.on_off":
        assert [(t, m.note) for t, m in lead if m.type == "note_on"] == [(7, 76), (1920, 79), (2400, 79)]
        assert [(t, m.note) for t, m in lead if m.type == "note_off"] == [(7 + 457, 76), (1920 + 960, 79), (2400 + 2400, 79)]
    elif feature == "note.velocity":
        assert [m.velocity for m in msgs if m.type == "note_on"] == [83, 64, 70]
    elif feature == "note.release_velocity":
        assert [m.velocity for m in msgs if m.type == "note_off"] == [41, 64, 64]  # 64 when the note gives none
    elif feature == "note.off_grid_ticks":
        assert (7, 76) in [(t, m.note) for t, m in lead if m.type == "note_on"]
    elif feature == "note.same_pitch_overlap":
        notes, left = paired_notes(midi.track(1))
        assert left == [] and [(n.start, n.duration, n.velocity) for n in notes if n.pitch == 79] == [(1920, 960, 64), (2400, 2400, 70)]
    elif feature == "note.cross_section":
        b_starts = [t for t, m in conductor if m.type == "marker" and m.text == "B"]
        assert b_starts == [B_START] and (2400 + 2400, 79) in [(t, m.note) for t, m in lead if m.type == "note_off"]  # ends inside B
        # Lead has no clip in B, and nothing goes back to rest there but what its own reset of all controllers does.
        assert [m.control for t, m in lead if t == B_START and m.type in ("control_change", "pitchwheel", "aftertouch")] == [123, 121]
    elif feature == "program.at_start":
        assert [(t, m.program) for t, m in lead if m.type == "program_change"][0] == (0, 40)
    elif feature == "program.mid_track":
        assert [(t, m.program) for t, m in lead if m.type == "program_change"] == [(0, 40), (1920, 0)]  # bar 2: the piano variation
    elif feature == "bank.select":
        at_bar_2 = [(m.type, getattr(m, "control", None), getattr(m, "value", None)) for t, m in lead if t == 1920 and m.type in ("control_change", "program_change")]
        assert at_bar_2[:3] == [("control_change", 0, 8), ("control_change", 32, 0), ("program_change", None, None)]
    elif feature == "bank.drum_kits":
        assert [(t, m.channel, m.program) for t, m in drums if m.type == "program_change"] == [(0, 9, 40)]  # Brush
    elif feature == "channel.second_drum_part":
        channel = {m.channel for _, m in perc if m.type == "note_on"}.pop()
        assert channel not in (9, 0) and [m.data[4:8] for _, m in perc if m.type == "sysex"] == [(0x40, 0x10 | (channel + 1), 0x15, 0x01)]
    elif feature in ("controller.named", "controller.by_number"):
        numbers = CONTROLLER_NAMES.values() if feature == "controller.named" else OTHER_CONTROLLERS
        for number in numbers:
            values = [(t, m.value) for t, m in lead if m.type == "control_change" and m.control == number and t < B_START]
            assert (0, 100) in values and values[-1][1] == 20, number
    elif feature == "controller.segment_shapes":
        def curve(number):
            return [(t, m.value) for t, m in lead if m.type == "control_change" and m.control == number and 0 < t < B_START]
        assert curve(1) == [(1920, 20)]  # step: holds, then jumps
        def at(number, tick):  # the value in effect at a tick
            return [v for t, v in [(0, 100), *curve(number)] if t <= tick][-1]
        assert at(71, 480) == 80 and at(11, 480) == 88  # a quarter of the way: linear has moved a quarter, smooth about a sixth
        cutoff = [(t, value) for t, value in nrpn_values(lead, 1, 32) if 0 < t < B_START]
        # one curve, one point's own shape: the first segment joins two equal values, so only its end point is sent at
        # 480; that point's step holds 64 until the next point, where 90 is sent at once (a line would send 65 at 520)
        assert cutoff == [(480, (64, None)), (1920, (90, None))]
    elif feature == "pressure.channel":
        values = [m.value for m in msgs if m.type == "aftertouch"]
        assert values[0] == 0 and max(values) == 90
    elif feature == "pitch_bend":
        values = [m.pitch for t, m in lead if m.type == "pitchwheel" and t < B_START]
        assert values[0] == 0 and values[-1] == round(-7.5 / 12 * 8192)
    elif feature.startswith("rpn."):
        setup = [(m.control, m.value) for t, m in lead if t == 0 and m.type == "control_change" and m.control in (101, 100, 6, 38)]  # the bank select comes first
        setup = setup[: setup.index((101, 127)) + 2]  # the registered parameters, up to selecting none
        number, msb, lsb = {
            "rpn.bend_range": (0, 12, 0), "rpn.fine_tuning": (1, 56, 0), "rpn.coarse_tuning": (2, 52, 0), "rpn.modulation_depth": (5, 0, 96),
        }[feature]  # -12.5 cents: 8192 - 1024 = 56 * 128; -12 semitones: 64 - 12; 0.75 semitones: 96/128  # fmt: skip
        at = setup.index((100, number))
        assert setup[at - 1 : at + 3] == [(101, 0), (100, number), (6, msb), (38, lsb)] and setup[-2:] == [(101, 127), (100, 127)]
    elif feature == "nrpn":
        assert nrpn_values(lead, 1, 32)[0] == (0, (64, None)) and nrpn_values(lead, 1, 32)[-1] == (1920, (90, None))  # data entry MSB only
        assert nrpn_values(lead, 20, 5) == [(0, (10, 64))]  # 10.5: the fraction is the data entry LSB in 128ths
    elif feature == "note.poly_pressure":
        e5 = [(t, m.value) for t, m in lead if m.type == "polytouch" and m.note == 76 and t < B_START]
        g5 = [(t, m.value) for t, m in lead if m.type == "polytouch" and m.note == 79]
        assert e5[0] == (0, 0) and e5[-1] == (480, 80) and len(e5) > 2  # a line
        assert g5 == [(1920, 30), (2400, 0)]  # a step
    elif feature == "bank.lsb":
        assert [(m.control, m.value) for t, m in organ if t == 0 and m.type == "control_change" and m.control in (0, 32)] == [(0, 0), (32, 3)]
        assert [m.program for t, m in organ if t == 0 and m.type == "program_change"] == [16]
    elif feature == "channel.single_messages":  # each as it was written, and nothing beside it
        sent = [(t, m.type, *((m.control, m.value) if m.type == "control_change" else (m.program,) if m.type == "program_change" else (m.pitch,) if m.type == "pitchwheel" else (m.text,)))
                for t, m in organ if 0 < t < B_START]
        assert sent == [
            (1920, "program_name", "Pipes"), (1920, "control_change", 0, 1), (1920, "control_change", 32, 2), (1920, "program_change", 19),
            (2400, "control_change", 101, 0), (2400, "control_change", 100, 1), (2400, "control_change", 6, 64), (2400, "control_change", 96, 0),
            (2880, "control_change", 99, 1), (2880, "control_change", 98, 8), (2880, "control_change", 97, 0), (3360, "pitchwheel", -4096),
        ]  # fmt: skip
    elif feature == "order.same_tick":
        assert [m.type for t, m in organ if t == B_START] == ["note_on", "pitchwheel"]  # by itself the bend would go first
    elif feature.startswith("mode."):
        modes = [(t, m.control, m.value) for t, m in lead if m.type == "control_change" and m.control >= 120]
        wanted = {
            "mode.all_sound_off": [(3840 + 960, 120, 0)], "mode.reset_controllers": [(3840, 121, 0)], "mode.all_notes_off": [(3840, 123, 0)],
            "mode.omni_mono_poly": [(0, 126, 1), (1920, 127, 0), (2400, 124, 0), (2400, 125, 0)], "mode.local_control": [(3840 + 480, 122, 0)],
        }[feature]  # fmt: skip
        assert all(item in modes for item in wanted)
        if feature == "mode.reset_controllers":  # it leaves registered parameters as they are (RP-015): nothing goes out again
            assert not [m for t, m in lead if t == 3840 and m.type == "control_change" and m.control in (101, 100, 6, 38)]
    elif feature == "gs.reverb":
        assert tuple(patch(0x30, 3)) in [m.data for _, m in conductor if m.type == "sysex"]
        assert tuple(patch(0x34, 90)) in [m.data for _, m in conductor if m.type == "sysex"]
    elif feature == "gs.chorus":
        assert tuple(patch(0x38, 1)) in [m.data for _, m in conductor if m.type == "sysex"]
        assert tuple(patch(0x3A, 50)) in [m.data for _, m in conductor if m.type == "sysex"]
    elif feature == "gs.delay":
        sent = [m.data for _, m in conductor if m.type == "sysex"]
        assert tuple(patch(0x50, 5)) in sent and tuple(patch(0x52, 100)) in sent and tuple(patch(0x59, 56)) in sent
        assert [(t, m.value) for t, m in organ if m.type == "control_change" and m.control == 94] == [(0, 40)]
    elif feature == "gs.eq":
        sent = [m.data for _, m in conductor if m.type == "sysex"]
        assert tuple(gs_data((0x40, 0x02, 0x02), 1)) in sent and tuple(gs_data((0x40, 0x02, 0x03), 68)) in sent
    elif feature == "gs.part_settings":  # Lead plays on channel 1: part block 1
        assert [m.data for _, m in lead if m.type == "sysex"] == [
            tuple(gs_data((0x40, 0x11, 0x40), [cents + 64 for cents in SCALE])), tuple(gs_data((0x40, 0x21, 0x24), 30)), tuple(gs_data((0x40, 0x41, 0x22), 1)),
        ]  # fmt: skip
    elif feature in ("system.gm_on", "system.gs_reset"):
        first = [(t, m.data) for t, m in conductor if m.type == "sysex"][:3]
        assert first[:2] == [(0, (0x7E, 0x7F, 0x09, 0x01)), (0, (0x41, 0x10, 0x42, 0x12, 0x40, 0x00, 0x7F, 0x00, 0x41))]
        assert first[2][1][4:6] == (0x40, 0x01)  # then the effects
    elif feature == "system.other_sysex":
        assert (1920, tuple(EFX_TYPE)) in [(t, m.data) for t, m in conductor if m.type == "sysex"]
    elif feature == "meta.sequencer_specific":
        assert [(t, m.data) for t, m in conductor if m.type == "sequencer_specific"] == [(0, (0x00, 0x00, 0x41, 0x7F))]
    elif feature == "meta.sequence_number":
        assert conductor[1][1].type == "sequence_number" and conductor[1][1].number == 3
    elif feature == "meta.copyright":
        assert conductor[0][1].type == "copyright" and [m.text for _, m in conductor if m.type == "copyright"] == ["(c) 2026 Test"]
    elif feature == "meta.smpte_offset":
        offset = next(m for _, m in conductor if m.type == "smpte_offset")
        assert (offset.frame_rate, offset.minutes, offset.frames) == (25, 2, 12)
    elif feature == "meta.cue_point":
        assert [(t, m.text) for t, m in conductor if m.type == "cue_marker"] == [(3840, "door")]
        assert [(t, m.text) for t, m in lead if m.type == "cue_marker"] == [(3840 + 480, "lights")]
    elif feature == "meta.program_name":
        assert [(t, m.name) for t, m in lead if m.type == "program_name"] == [(0, "Bright Lead"), (1920, "Mellow")]  # FF 08, named by Bandroom's reader
    elif feature == "meta.device_name":
        assert [m.name for m in msgs if m.type == "device_name"] == ["Synth A"]
    elif feature == "meta.track_name":
        assert [m.name for m in msgs if m.type == "track_name"] == ["Lead"]
    elif feature == "meta.lyric":
        assert [(t, m.text) for t, m in lead if m.type == "lyrics"] == [(7, "la "), (1920 + 1440, "oh ")]  # a note's, and one of its own place
    elif feature == "meta.marker":
        assert [(t, m.text) for t, m in conductor if m.type == "marker"] == [(0, "A"), (1920 + 960, "turn"), (3840, "B")]  # sections and the song's own
        assert [(t, m.text) for t, m in lead if m.type == "marker"] == [(3840, "solo")]
    elif feature == "meta.tempo":
        assert tempos(midi) == [(0, 96.0), (1920, 80.0), (2640, 84.0)]  # created at 96; the last change is between beats and holds through B
    elif feature == "meta.time_signature":
        assert [(t, m.numerator, m.denominator, m.clocks_per_click, m.notated_32nd_notes_per_beat) for t, m in conductor if m.type == "time_signature"] == [
            (0, 4, 4, 24, 8), (3840, 3, 4, 72, 8)]
    elif feature == "meta.key_signature":
        assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "Am"), (3840, "E")]  # the song's own key, then the change
    elif feature == "meta.end_of_track":
        ends = [track(midi, i)[-1] for i in range(midi.track_count)]
        assert all(m.type == "end_of_track" for _, m in ends) and [t for t, _ in ends] == [SONG_END] * 4 + [B_START + 960, SONG_END]  # the organ's is its own, after its last note's end
    elif feature == "meta.instrument_name":
        assert [(t, m.name) for t, m in lead if m.type == "instrument_name"] == [(0, "Violin"), (1920, "Piano, soft")]
    elif feature == "meta.text":
        assert "bandroom:author=ai.main" in [m.text for m in msgs if m.type == "text"] and (1920, "softer") in [(t, m.text) for t, m in lead if m.type == "text"]
        assert (480, "count in") in [(t, m.text) for t, m in conductor if m.type == "text"]
    else:  # pragma: no cover
        raise AssertionError(f"no check for {feature}")


def nrpn_values(events, msb: int, lsb: int) -> list[tuple[int, tuple[int, int | None]]]:
    """Where an NRPN is set, as (tick, (data entry MSB, LSB or None)): CC99, CC98, CC6, then CC38 when it follows."""
    controls = [(t, m.control, m.value) for t, m in events if m.type == "control_change"]
    out = []
    for i, (t, control, value) in enumerate(controls):
        if control == 99 and value == msb and controls[i + 1][1:] == (98, lsb) and controls[i + 2][1] == 6:
            fine = controls[i + 3][2] if i + 3 < len(controls) and controls[i + 3][:2] == (t, 38) else None
            out.append((t, (controls[i + 2][2], fine)))
    return out


FILE_HEADERS = {"smf.type0": (0, 1001), "smf.type2": (2, 96), "smf.smpte_division": (1, 0xE728)}


@pytest.mark.parametrize("feature", FILE_HEADERS)
def test_imported_file_clock_and_format(empty, feature):
    form, division = FILE_HEADERS[feature]
    body = "01 90 3c 50 12 80 3c 40"
    data = smf(*([body] if not form else ["00 FF51 03 07a120 09 FF01 01 61", body]), fmt=form, ppq=division)
    path = Path(empty["ws"].references_dir) / "clock.mid"
    path.write_bytes(data)
    payload(tool(empty, "import_midi", {"path": str(path)}))
    assert Path(payload(tool(empty, "export_midi"))["path"]).read_bytes() == data


@pytest.mark.parametrize("feature", [key for key in SUPPORTED if key not in FILE_HEADERS])
def test_written_through_the_tools_and_read_back(midi: MidiFile, feature: str) -> None:
    check(feature, midi)
