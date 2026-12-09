"""What of MIDI the tools can write, each checked by reading the exported file back.

One song is written through the MCP tools only. Every entry in SUPPORTED names
something a Standard MIDI File can carry and has a check below that finds it
in the exported bytes, as written.
"""

from __future__ import annotations

import mido
import pytest

from bandroom.dsl.automation import CONTROLLER_NAMES
from bandroom.export.effects import gs_data
from bandroom.export.smf import export_bytes
from bandroom.midi.read import MidiFile, paired_notes, read_midi

from .midi_view import track
from .test_server import payload, tool
from .test_sounds import soundfont
from .test_write_tools import empty  # noqa: F401

OTHER_CONTROLLERS = (4, 84, 94)  # controllers without a name, given by number
B_START = 3840  # section B starts at bar 3
SUPPORTED = (
    "smf.type1", "smf.ppq480", "channel.drums_on_10", "channel.one_per_track",
    "note.on_off", "note.velocity", "note.release_velocity", "note.off_grid_ticks", "note.same_pitch_overlap", "note.cross_section",
    "program.at_start", "program.mid_track", "bank.select", "bank.drum_kits", "channel.second_drum_part", "controller.named", "controller.by_number", "controller.segment_shapes", "pressure.channel", "pitch_bend",
    "rpn.bend_range", "gs.reverb", "gs.chorus",
    "meta.track_name", "meta.lyric", "meta.marker", "meta.tempo", "meta.time_signature", "meta.key_signature",
    "meta.end_of_track", "meta.text", "meta.instrument_name", "meta.sequence_number", "meta.copyright", "meta.cue_point",
    "meta.program_name", "meta.device_name", "meta.smpte_offset",
)  # fmt: skip


@pytest.fixture
def song(empty):  # noqa: F811
    folder = empty["ws"].root / "soundfonts"
    for old in folder.glob("*"):
        old.unlink()
    (folder / "Test.sf2").write_bytes(soundfont())  # a variation of program 0 at bank 8, and the Brush kit
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "chords": {"A": "C | G"}, "tempo_map": [{"bar": 2, "bpm": 80}, {"bar": 2, "beat": 2, "tick": 240, "bpm": 84}]}))
    payload(tool(empty, "set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "3/4"}], "key_changes": [{"bar": 3, "key": "E"}]}))
    payload(tool(empty, "set_song_info", {
        "copyright": "(c) 2026 Test", "sequence_number": 3, "smpte_offset": {"frame_rate": 25, "minutes": 2, "frames": 12},
        "markers": [{"bar": 2, "beat": 3, "text": "turn"}], "cue_points": [{"bar": 3, "text": "door"}], "texts": [{"bar": 1, "beat": 2, "text": "count in"}],
    }))
    payload(tool(empty, "set_effects", {"reverb": {"type": "hall1", "time": 90}, "chorus": {"type": "chorus2", "level": 50}}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin", "bend_range": 12}))
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "Brush"}))
    payload(tool(empty, "create_track", {"track": "Perc", "instrument": "drums"}))
    payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"bar": 2, "instrument": "Mellow Grand Piano"}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "program_name": "Bright Lead", "device_name": "Synth A", "texts": [{"bar": 2, "text": "softer"}]}))
    shapes = {"modulation": "step", "expression": "smooth"}  # the rest join their points in straight lines
    automation = [{"controller": name, "points": [["1:1:0", 100], ["2:1:0", 20]], "shape": shapes.get(name, "linear")} for name in CONTROLLER_NAMES]
    automation += [{"controller": number, "points": [["1:1:0", 100], ["2:1:0", 20]]} for number in OTHER_CONTROLLERS]
    lead = {
        "section": "A", "kind": "notes",
        "notes": [{"position": "1:1:7", "pitch": "E5", "duration": 457, "velocity": 83, "release_velocity": 41, "lyric": "la "}, {"position": "2:1:0", "pitch": "G5", "duration": "2n", "velocity": 64},
                  {"position": "2:2:0", "pitch": "G5", "duration": 2400, "velocity": 70}],  # overlaps the G5 before it and runs on into B
        "controllers": automation,
        "bend": {"points": [["1:1:0", 0], ["1:2:0", -7.5]]},
        "pressure": {"points": [["1:1:0", 0], ["1:3:0", 90]]},
    }  # fmt: skip
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [lead]}))
    for drums in ("Drums", "Perc"):
        payload(tool(empty, "write_clips", {"track": drums, "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n", "velocity": 100}]}]}))
    return read_midi(export_bytes(empty["store"].state).data)


def check(feature: str, midi: MidiFile) -> None:
    conductor, lead, drums, perc = (track(midi, i) for i in range(midi.track_count))
    msgs = [m for _, m in lead]
    if feature == "smf.type1":
        assert midi.format == 1 and midi.track_count == 4
    elif feature == "smf.ppq480":
        assert midi.ticks_per_beat == 480
    elif feature == "channel.drums_on_10":
        assert {m.channel for _, m in drums if not m.is_meta} == {9}
    elif feature == "channel.one_per_track":
        assert {m.channel for m in msgs if not m.is_meta} == {0}
    elif feature == "note.on_off":
        assert [(t, m.note) for t, m in lead if m.type == "note_on"] == [(7, 76), (1920, 79), (2400, 79)]
        assert [(t, m.note) for t, m in lead if m.type == "note_off"] == [(7 + 457, 76), (1920 + 960, 79), (2400 + 2400, 79)]
    elif feature == "note.velocity":
        assert [m.velocity for m in msgs if m.type == "note_on"] == [83, 64, 70]
    elif feature == "note.release_velocity":
        assert [m.velocity for m in msgs if m.type == "note_off"] == [41, 0, 0]
    elif feature == "note.off_grid_ticks":
        assert (7, 76) in [(t, m.note) for t, m in lead if m.type == "note_on"]
    elif feature == "note.same_pitch_overlap":
        notes, left = paired_notes(midi.track(1))
        assert left == [] and [(n.start, n.duration, n.velocity) for n in notes if n.pitch == 79] == [(1920, 960, 64), (2400, 2400, 70)]
    elif feature == "note.cross_section":
        b_starts = [t for t, m in conductor if m.type == "marker" and m.text == "B"]
        assert b_starts == [B_START] and (2400 + 2400, 79) in [(t, m.note) for t, m in lead if m.type == "note_off"]  # ends inside B
        # Lead has no clip in B, so its controllers, bend and pressure go back to rest where the ringing note enters B.
        at_b = {(m.type, getattr(m, "control", None)): m for t, m in lead if t == B_START and m.type != "note_off"}
        assert at_b[("control_change", 11)].value == 127 and at_b[("pitchwheel", None)].pitch == 0 and at_b[("aftertouch", None)].value == 0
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
    elif feature == "pressure.channel":
        values = [m.value for m in msgs if m.type == "aftertouch"]
        assert values[0] == 0 and max(values) == 90
    elif feature == "pitch_bend":
        values = [m.pitch for t, m in lead if m.type == "pitchwheel" and t < B_START]
        assert values[0] == 0 and values[-1] == round(-7.5 / 12 * 8192)
    elif feature == "rpn.bend_range":
        setup = [(m.control, m.value) for t, m in lead if t == 0 and m.type == "control_change" and m.control not in (0, 32)][:6]  # after the bank select
        assert setup == [(101, 0), (100, 0), (6, 12), (38, 0), (101, 127), (100, 127)]
    elif feature == "gs.reverb":
        assert tuple(gs_data(0x30, 3)) in [m.data for _, m in conductor if m.type == "sysex"]
        assert tuple(gs_data(0x34, 90)) in [m.data for _, m in conductor if m.type == "sysex"]
    elif feature == "gs.chorus":
        assert tuple(gs_data(0x38, 1)) in [m.data for _, m in conductor if m.type == "sysex"]
        assert tuple(gs_data(0x3A, 50)) in [m.data for _, m in conductor if m.type == "sysex"]
    elif feature == "meta.sequence_number":
        assert conductor[0][1].type == "sequence_number" and conductor[0][1].number == 3
    elif feature == "meta.copyright":
        assert [m.text for _, m in conductor if m.type == "copyright"] == ["(c) 2026 Test"]
    elif feature == "meta.smpte_offset":
        offset = next(m for _, m in conductor if m.type == "smpte_offset")
        assert (offset.frame_rate, offset.minutes, offset.frames) == (25, 2, 12)
    elif feature == "meta.cue_point":
        assert [(t, m.text) for t, m in conductor if m.type == "cue_marker"] == [(3840, "door")]
    elif feature == "meta.program_name":
        assert [m.name for m in msgs if m.type == "program_name"] == ["Bright Lead"]  # FF 08, named by Bandroom's reader
    elif feature == "meta.device_name":
        assert [m.name for m in msgs if m.type == "device_name"] == ["Synth A"]
    elif feature == "meta.track_name":
        assert [m.name for m in msgs if m.type == "track_name"] == ["Lead"]
    elif feature == "meta.lyric":
        assert [(t, m.text) for t, m in lead if m.type == "lyrics"] == [(7, "la ")]
    elif feature == "meta.marker":
        assert [(t, m.text) for t, m in conductor if m.type == "marker"] == [(0, "A"), (1920 + 960, "turn"), (3840, "B")]  # sections and the song's own
    elif feature == "meta.tempo":
        assert [(t, round(mido.tempo2bpm(m.tempo), 2)) for t, m in conductor if m.type == "set_tempo"] == [(0, 96.0), (1920, 80.0), (2640, 84.0)]  # created at 96; the last change is between beats
    elif feature == "meta.time_signature":
        assert [(t, m.numerator, m.denominator) for t, m in conductor if m.type == "time_signature"] == [(0, 4, 4), (3840, 3, 4)]
    elif feature == "meta.key_signature":
        assert [(t, m.key) for t, m in conductor if m.type == "key_signature"] == [(0, "Am"), (3840, "E")]  # the song's own key, then the change
    elif feature == "meta.end_of_track":
        ends = [track(midi, i)[-1] for i in range(midi.track_count)]
        assert all(m.type == "end_of_track" and t == 2 * 1920 + 1440 for t, m in ends)  # the last bar is 3/4
    elif feature == "meta.instrument_name":
        assert [m.name for m in msgs if m.type == "instrument_name"][:1] == ["Violin"]
    elif feature == "meta.text":
        assert "bandroom:author=ai.main" in [m.text for m in msgs if m.type == "text"] and (1920, "softer") in [(t, m.text) for t, m in lead if m.type == "text"]
        assert (480, "count in") in [(t, m.text) for t, m in conductor if m.type == "text"]
    else:  # pragma: no cover
        raise AssertionError(f"no check for {feature}")


@pytest.mark.parametrize("feature", SUPPORTED)
def test_written_through_the_tools_and_read_back(song, feature: str) -> None:
    check(feature, song)
