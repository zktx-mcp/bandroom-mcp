from __future__ import annotations

import io

import mido

from bandroom.core.events import EventStore
from bandroom.dsl.parse import parse_time_sig
from bandroom.export.mix import PAN, REVERB, SUSTAIN, VOLUME, chord_starts, mix_for, pedal_changes
from bandroom.export.smf import export_bytes
from tests.conftest import build_song

FOUR_FOUR = parse_time_sig("4/4")


def controls(track: mido.MidiTrack) -> list[tuple[int, int, int]]:
    tick, out = 0, []
    for message in track:
        tick += message.time
        if message.type == "control_change":
            out.append((tick, message.control, message.value))
    return out


def test_every_family_has_a_mix_and_only_pianos_pedal() -> None:
    for program in range(128):
        mix = mix_for({"program": program})
        assert 1 <= mix.volume <= 127 and 0 <= mix.pan <= 127 and 0 <= mix.reverb <= 127
    # Acoustic and electric pianos pedal; the harpsichord and clavinet next to them, and everything else, do not.
    assert [program for program in range(128) if mix_for({"program": program}).pedal] == [0, 1, 2, 3, 4, 5]
    assert mix_for({"program": 0, "drums": True}).pedal is False
    # The bass stays dry and centered; a cello sits to one side of a violin.
    assert mix_for({"program": 33}).reverb < mix_for({"program": 48}).reverb
    assert mix_for({"program": 40}).pan != mix_for({"program": 42}).pan


def test_chord_starts_follow_the_written_harmony() -> None:
    assert chord_starts("C | Am7 G | Dm7:3 G7:1", 4, FOUR_FOUR) == [0, 1920, 2880, 3840, 5280, 5760]
    # No harmony: once per bar.
    assert chord_starts(None, 2, FOUR_FOUR) == [0, 1920]
    # Harmony longer than the section is cut off.
    assert chord_starts("C | F | G", 1, FOUR_FOUR) == [0]


def test_pedal_lifts_at_each_change_and_at_the_end() -> None:
    assert pedal_changes([0, 1920], 3840) == [(0, 0), (30, 127), (1920, 0), (1950, 127), (3840, 0)]


def test_export_starts_each_track_with_its_mix(store: EventStore) -> None:
    build_song(store)
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(store.state).data), charset="utf-8")
    piano, drums = midi.tracks[1], midi.tracks[2]
    at_zero = {control: value for tick, control, value in controls(piano) if tick == 0 and control != SUSTAIN}
    assert at_zero == {VOLUME: 100, PAN: 64, REVERB: 45}
    assert {control for _, control, _ in controls(drums)} == {VOLUME, PAN, REVERB}


def test_piano_pedal_covers_only_the_sections_it_plays(store: EventStore) -> None:
    build_song(store)  # A2 B1 A2 in 4/4 at 1920 ticks a bar; the piano plays A only
    store.append("ai.main", "skeleton_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "harmony": {"A": "C | F G"}})
    midi = mido.MidiFile(file=io.BytesIO(export_bytes(store.state).data), charset="utf-8")
    pedal = [(tick, value) for tick, control, value in controls(midi.tracks[1]) if control == SUSTAIN]
    first_a = [(0, 0), (30, 127), (1920, 0), (1950, 127), (2880, 0), (2910, 127), (3840, 0)]
    assert pedal == first_a + [(tick + 5760, value) for tick, value in first_a]
