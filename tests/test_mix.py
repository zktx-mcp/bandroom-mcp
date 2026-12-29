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


def test_every_family_has_a_mix() -> None:
    for program in range(128):
        mix = mix_for({"program": program})
        assert 1 <= mix.volume <= 127 and 0 <= mix.pan <= 127 and 0 <= mix.reverb <= 127
    # The bass stays dry and centered; a cello sits to one side of a violin.
    assert mix_for({"program": 33}).reverb < mix_for({"program": 48}).reverb
    assert mix_for({"program": 40}).pan != mix_for({"program": 42}).pan


def test_export_starts_each_track_with_its_mix(store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "chords": "C | F G"}]})  # chords send no controller
    midi = read_midi(export_bytes(store.state).data)
    piano, drums = track(midi, 1), track(midi, 2)
    assert {tick for tick, _, _ in controllers(piano)} == {0}
    at_zero = {control: value for _, control, value in controllers(piano) if control not in (0, 32)}  # not the bank select
    default = mix_for({"program": 0})  # the piano's own mix
    assert at_zero == {VOLUME: default.volume, PAN: default.pan, REVERB: default.reverb}
    assert {control for _, control, _ in controllers(drums)} == {0, 32, VOLUME, PAN, REVERB}
