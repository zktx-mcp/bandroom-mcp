from __future__ import annotations

from bandroom.core.events import EventStore
from bandroom.export.mix import mix_for
from bandroom.midi.numbers import PAN, REVERB, VOLUME
from bandroom.export.smf import export_bytes
from bandroom.midi.read import read_midi

from .conftest import build_song
from .midi_view import track


def controllers(events) -> list[tuple[int, int, int]]:
    return [(t, m.control, m.value) for t, m in events if m.type == "control_change"]


def general_midi_mix(program: int):
    return mix_for({"program": program, "general_midi": True})


def test_every_family_has_a_mix() -> None:
    for program in range(128):
        mix = general_midi_mix(program)
        assert 1 <= mix.volume <= 127 and 0 <= mix.pan <= 127 and 0 <= mix.reverb <= 127
    # The bass stays dry and centered; a cello sits to one side of a violin.
    assert general_midi_mix(33).reverb < general_midi_mix(48).reverb
    assert general_midi_mix(40).pan != general_midi_mix(42).pan


def test_a_sound_of_no_general_midi_soundfont_starts_at_the_synthesizer_s_own_levels() -> None:
    # Its program number says nothing of what it is: the same three levels for every one, and no other send. A drum kit
    # keeps the drums' mix, which is taken by the drum part and not by a program.
    assert {mix_for({"program": program}).levels() == {VOLUME: 100, PAN: 64, REVERB: 40} for program in range(128)} == {True}
    assert mix_for({"program": 0, "drums": True}) == mix_for({"program": 0, "drums": True, "general_midi": True})


def test_export_starts_each_track_with_its_mix(store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "chords": "C | F G"}]})  # chords send no controller
    midi = read_midi(export_bytes(store.state).data)
    piano, drums = track(midi, 1), track(midi, 2)
    assert {tick for tick, _, _ in controllers(piano)} == {0}
    at_zero = {control: value for _, control, value in controllers(piano) if control not in (0, 32)}  # not the bank select
    default = general_midi_mix(0)  # the piano's own mix: the default soundfont is Bandroom's own, a General MIDI one
    assert at_zero == {VOLUME: default.volume, PAN: default.pan, REVERB: default.reverb}
    assert {control for _, control, _ in controllers(drums)} == {0, 32, VOLUME, PAN, REVERB}
