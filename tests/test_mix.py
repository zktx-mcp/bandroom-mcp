from __future__ import annotations

from bandroom.core.events import EventStore
from bandroom.dsl.parse import Grid, parse_time_sig
from bandroom.export.mix import PEDAL_GAP_TICKS as GAP, chord_starts, mix_for, pedal_changes
from bandroom.midi.numbers import PAN, REVERB, SUSTAIN, VOLUME
from bandroom.export.smf import export_bytes
from bandroom.midi.read import read_midi

from .conftest import new_occurrences, build_song
from .midi_view import track

FOUR_FOUR = Grid((parse_time_sig("4/4"),))


def controllers(events) -> list[tuple[int, int, int]]:
    return [(t, m.control, m.value) for t, m in events if m.type == "control_change"]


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


def test_chord_starts_follow_the_written_chords() -> None:
    assert chord_starts("C | Am7 G | Dm7:3 G7:1", 4, FOUR_FOUR) == [0, 1920, 2880, 3840, 5280, 5760]
    # No chords: once per bar.
    assert chord_starts(None, 2, FOUR_FOUR) == [0, 1920]
    # Chords longer than the section is cut off.
    assert chord_starts("C | F | G", 1, FOUR_FOUR) == [0]
    # A chord whose beat falls between ticks starts on the nearest one, shared evenly or given.
    assert chord_starts("C Dm Em F G Am Bdim", 1, FOUR_FOUR) == [0, 274, 549, 823, 1097, 1371, 1646]
    assert chord_starts("C:1.333 G:2.667", 1, FOUR_FOUR) == [0, 640]
    assert chord_starts("C:1.009375 G:2.990625", 1, FOUR_FOUR) == [0, 485]  # half a tick: up


def test_pedal_lifts_at_each_change_and_at_the_end() -> None:
    assert pedal_changes([0, 1920], 3840) == [(0, 0), (GAP, 127), (1920, 0), (1920 + GAP, 127), (3840, 0)]
    # The same lifts given twice and out of order, as bars, chords, saved lifts and passes may give them.
    assert pedal_changes([1920, 0, 1920], 3840) == pedal_changes([0, 1920], 3840)


def test_a_return_never_overrides_a_later_lift() -> None:
    # A chord shorter than the gap: its lift's return would land on or after the next lift, so it does not go down.
    assert pedal_changes([0, 1920 - GAP, 1920], 3840) == [(0, 0), (GAP, 127), (1920 - GAP, 0), (1920, 0), (1920 + GAP, 127), (3840, 0)]
    assert pedal_changes([0, 1896, 1920], 3840) == [(0, 0), (GAP, 127), (1896, 0), (1920, 0), (1920 + GAP, 127), (3840, 0)]
    assert pedal_changes([0, 3840 - GAP], 3840) == [(0, 0), (GAP, 127), (3840 - GAP, 0), (3840, 0)]


def test_the_bar_lift_comes_before_the_note_it_releases(store: EventStore) -> None:
    """A 64th-note pickup into the next bar under a passing chord: at the bar the pedal lifts, before the pickup's Note
    Off, and goes down again only after the new chord's note has started."""
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "chords": "C:3.9375 G7:0.0625 | C"}]})
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [
        {"position": "1:1:0", "pitch": "C4", "duration": "2n"}, {"position": "1:4:450", "pitch": "B3", "duration": 30},
        {"position": "2:1:0", "pitch": "C4", "duration": "2n"}]}]})
    at_bar = [(m.type, m.event.get("control"), m.event.get("value"), m.event.get("note")) for t, m in track(read_midi(export_bytes(store.state).data), 1)
              if t == 1920 and m.type in ("control_change", "note_on", "note_off") and m.event.get("control") in (None, SUSTAIN)]
    assert at_bar == [("control_change", SUSTAIN, 0, None), ("note_off", None, None, 59), ("note_on", None, None, 60)]


def test_export_starts_each_track_with_its_mix(store: EventStore) -> None:
    build_song(store)
    midi = read_midi(export_bytes(store.state).data)
    piano, drums = track(midi, 1), track(midi, 2)
    at_zero = {control: value for tick, control, value in controllers(piano) if tick == 0 and control not in (SUSTAIN, 0, 32)}  # not the bank select
    default = mix_for({"program": 0})  # the piano's own mix
    assert at_zero == {VOLUME: default.volume, PAN: default.pan, REVERB: default.reverb}
    assert {control for _, control, _ in controllers(drums)} == {0, 32, VOLUME, PAN, REVERB}


def test_piano_pedal_covers_only_the_sections_it_plays(store: EventStore) -> None:
    build_song(store)  # A2 B1 A2 in 4/4 at 1920 ticks a bar; the piano plays A only
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2, "chords": "C | F G"}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")})
    pedal = [(tick, value) for tick, control, value in controllers(track(read_midi(export_bytes(store.state).data), 1)) if control == SUSTAIN]
    first_a = [(0, 0), (GAP, 127), (1920, 0), (1920 + GAP, 127), (2880, 0), (2880 + GAP, 127), (3840, 0)]
    assert pedal == first_a + [(tick + 5760, value) for tick, value in first_a]
