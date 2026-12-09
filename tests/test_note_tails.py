"""Notes that run past their section, notes of one pitch that overlap, and tempo changes between beats."""

import io

import mido
import pytest

from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.core.layout import song_layout
from bandroom.export.tempo import tempo_points
from bandroom.midi.read import paired_notes, read_midi

from .conftest import build_song


BAR = 1920  # a 4/4 bar


def write(store, section, notes, track="Piano"):
    return store.append("ai.main", "clips_written", {"track": track, "clips": [{"section": section, "kind": "notes", "notes": notes}]})


def piano_notes(store):
    midi = read_midi(export_bytes(store.state).data)
    notes, left = paired_notes(midi.track(1))
    assert left == []
    return notes


def test_a_note_runs_on_into_the_next_section(store):
    build_song(store)  # A(2) B(1) A(2): B is bar 3
    write(store, "B", [{"position": "1:3:0", "pitch": "E4", "duration": "1n."}])  # 2880 ticks: through bar 4 and into bar 5
    notes = [n for n in piano_notes(store) if n.pitch == 64]
    assert [(n.start, n.duration) for n in notes] == [(2 * BAR + 960, 2880)]


def test_a_repeated_section_rings_the_same_length_whatever_follows(store):
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}, {"name": "C", "bars": 2}]})
    write(store, "A", [{"position": "2:1:0", "pitch": "G4", "duration": "1n."}])  # runs into B the first time, into C the second
    notes = [n for n in piano_notes(store) if n.pitch == 67]
    assert [(n.start, n.duration) for n in notes] == [(BAR, 2880), (4 * BAR, 2880)]


def test_a_note_must_end_by_the_end_of_the_song_wherever_its_section_plays(store):
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}, {"name": "C", "bars": 1}]})
    with pytest.raises(BandroomError) as exc:
        write(store, "A", [{"position": "2:1:0", "pitch": "G4", "duration": 4800}])  # 2.5 bars: fits after the first A, not after the second
    assert exc.value.code == "COMPILE_ERROR" and "end of the song" in exc.value.message
    assert exc.value.where == "Piano@A.notes[0]"


def test_a_note_must_start_inside_its_section(store):
    build_song(store)
    with pytest.raises(BandroomError) as exc:
        write(store, "B", [{"position": "2:1:0", "pitch": "E4", "duration": "4n"}])
    assert exc.value.code == "COMPILE_ERROR" and exc.value.where == "Piano@B.notes[0]"


def test_the_structure_cannot_leave_a_running_note_past_the_end(store):
    build_song(store)
    write(store, "B", [{"position": "1:3:0", "pitch": "E4", "duration": "1n."}])
    before = store.latest_revision()
    with pytest.raises(BandroomError) as exc:
        store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}]})  # B is now last
    assert exc.value.code == "STRUCTURE_CONFLICT" and "end of the song" in exc.value.message
    assert store.latest_revision() == before


def test_same_pitch_notes_overlap_and_come_back_in_order(store):
    build_song(store)
    write(
        store,
        "A",
        [
            {"position": "1:1:0", "pitch": "C4", "duration": "2n", "velocity": 80, "release_velocity": 10},
            {"position": "1:2:0", "pitch": "C4", "duration": "2n", "velocity": 100, "release_velocity": 100},
            {"position": "1:4:0", "pitch": "C4", "duration": "4n", "velocity": 60},  # starts on the tick the second one ends
        ],
    )
    midi = read_midi(export_bytes(store.state).data)
    first = [(e.tick, e.kind, e.get("velocity")) for e in midi.track(1) if e.kind in ("note_on", "note_off") and e.tick <= BAR]
    assert first == [
        (0, "note_on", 80),
        (480, "note_on", 100),
        (960, "note_off", 10),
        (1440, "note_off", 100),  # an end before a start on the same tick
        (1440, "note_on", 60),
        (1920, "note_off", 64),  # no release velocity given: the neutral 64
    ]
    notes, left = paired_notes(midi.track(1))
    assert left == []
    assert [(n.start, n.duration, n.velocity, n.release) for n in notes if n.start < BAR] == [(0, 960, 80, 10), (480, 960, 100, 100), (1440, 480, 60, 64)]


def test_identical_notes_keep_their_own_releases(store):
    build_song(store)
    twin = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}
    write(store, "A", [{**twin, "release_velocity": 20}, {**twin, "release_velocity": 70}])
    notes = [n for n in piano_notes(store) if n.start == 0]
    assert sorted(n.release for n in notes) == [20, 70]


def test_paired_notes_returns_what_has_no_partner():
    track = mido.MidiTrack(
        [
            mido.Message("note_off", note=60, velocity=0, time=0),  # nothing sounding
            mido.Message("note_on", note=62, velocity=90, time=10),
            mido.Message("note_on", note=62, velocity=0, time=10),  # velocity 0 ends it, release 64
            mido.Message("note_on", note=64, velocity=90, time=10),  # never ended
        ]
    )
    buf = io.BytesIO()
    mido.MidiFile(tracks=[track]).save(file=buf)
    notes, left = paired_notes(read_midi(buf.getvalue()).events)
    assert [(n.start, n.duration, n.pitch, n.release) for n in notes] == [(10, 10, 62, 64)]
    assert [(e.tick, e.kind, e.get("note")) for e in left] == [(0, "note_off", 60), (30, "note_on", 64)]


def test_a_tempo_change_may_sit_between_beats(store):
    build_song(store)
    store.append("ai.main", "tempo_set", {"tempo_map": [{"bar": 2, "beat": 2, "tick": 240, "bpm": 100}, {"bar": 2, "beat": 2, "tick": 360, "bpm": 90}]})
    assert store.state["structure"]["tempo_map"] == [{"bar": 2, "beat": 2, "tick": 240, "bpm": 100}, {"bar": 2, "beat": 2, "tick": 360, "bpm": 90}]
    assert tempo_points(store.state, song_layout(store.state))[1:] == [(BAR + 720, 100), (BAR + 840, 90)]
    midi = read_midi(export_bytes(store.state).data)
    assert [e.tick for e in midi.track(0) if e.kind == "set_tempo"] == [0, BAR + 720, BAR + 840]


def test_a_tick_on_the_beat_is_recorded_as_no_tick(store):
    build_song(store)
    store.append("ai.main", "tempo_set", {"tempo_map": [{"bar": 2, "tick": 0, "bpm": 100}]})
    assert store.state["structure"]["tempo_map"] == [{"bar": 2, "bpm": 100}]


@pytest.mark.parametrize(
    "tempo_map, where",
    [
        ([{"bar": 2, "tick": 480, "bpm": 100}], "tempo_map[0].tick"),  # a whole beat: use beat instead
        ([{"bar": 2, "tick": -1, "bpm": 100}], "tempo_map[0].tick"),
        ([{"bar": 2, "tick": 1.5, "bpm": 100}], "tempo_map[0].tick"),
        ([{"bar": 6, "tick": 10, "bpm": 60, "ramp": True}], "tempo_map[0].bar"),  # only beat 1 after the last bar
        ([{"bar": 2, "tick": 200, "bpm": 100}, {"bar": 2, "tick": 100, "bpm": 90}], "tempo_map[1]"),  # out of order
    ],
)
def test_tempo_ticks_are_checked(store, tempo_map, where):
    build_song(store)
    with pytest.raises(BandroomError) as exc:
        store.append("ai.main", "tempo_set", {"tempo_map": tempo_map})
    assert exc.value.code == "BAD_TEMPO" and exc.value.where == where and exc.value.hint


def test_a_note_inside_a_longer_one_of_the_same_pitch_is_refused(store):
    build_song(store)
    before = store.latest_revision()
    with pytest.raises(BandroomError) as exc:
        write(store, "A", [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}, {"position": "1:2:0", "pitch": "C4", "duration": "4n"}])
    assert exc.value.code == "NESTED_NOTES" and exc.value.where == "Piano@A" and "1:2:0" in exc.value.message and exc.value.hint
    assert store.latest_revision() == before


def test_overlaps_that_end_in_order_are_kept(store):
    build_song(store)
    write(
        store,
        "A",
        [
            {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 50},
            {"position": "1:1:0", "pitch": "C4", "duration": "2n", "velocity": 70},  # same start, longer: its end comes second
            {"position": "1:2:0", "pitch": "C4", "duration": 480, "velocity": 90},  # ends with the one before it
        ],
    )
    notes = [(n.start, n.duration, n.velocity) for n in piano_notes(store) if n.start < BAR]
    assert notes == [(0, 480, 50), (0, 960, 70), (480, 480, 90)]


def test_a_ringing_note_may_not_hold_a_shorter_one_in_the_next_section(store):
    build_song(store)  # A(2) B(1) A(2)
    write(store, "A", [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}])
    with pytest.raises(BandroomError) as exc:
        write(store, "B", [{"position": "1:1:0", "pitch": "C4", "duration": "1n."}])  # rings through the second A's first note
    assert exc.value.code == "NESTED_NOTES" and exc.value.where == "Piano@A" and "from B" in exc.value.message


def test_every_section_starts_clean_whatever_follows(store):
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A", "bars": 2}, {"name": "C", "bars": 1}]})
    clip = {"section": "A", "kind": "notes", "notes": [{"position": "2:3:0", "pitch": "E4", "duration": "2n."}], "controllers": [{"controller": "expression", "points": [["1:1:0", 40]]}]}
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [clip]})  # rings 2 beats into B, then into C; Piano has no clip in either
    midi = read_midi(export_bytes(store.state).data)
    expression = [(e.tick, e.get("value")) for e in midi.track(1) if e.kind == "control_change" and e.get("control") == 11]
    assert expression == [(0, 40), (2 * BAR, 127), (3 * BAR, 40), (5 * BAR, 127)]  # back to rest at B and at C, where Piano has no clip


def test_a_section_without_a_clip_also_starts_clean(store):
    build_song(store)  # A2 B1 A2; Piano has no clip in B
    clip = {"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "E4", "duration": "4n"}], "controllers": [{"controller": "expression", "points": [["1:1:0", 40]]}]}
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [clip]})
    midi = read_midi(export_bytes(store.state).data)
    assert [(e.tick, e.get("value")) for e in midi.track(1) if e.kind == "control_change" and e.get("control") == 11] == [(0, 40), (2 * BAR, 127), (3 * BAR, 40)]
