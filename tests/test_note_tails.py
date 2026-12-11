"""Notes that run past their section, notes of one pitch that overlap, and tempo changes between beats."""

import io

import mido
import pytest

from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.core.layout import song_layout
from bandroom.core.views import not_played
from bandroom.export.tempo import tempo_points
from bandroom.midi.read import paired_notes, read_midi
from bandroom.core.tracks import create_track

from .conftest import new_occurrences, build_song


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
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "C", "bars": 2}], "occurrences": new_occurrences("A", "B", "A", "C")})
    write(store, "A", [{"position": "2:1:0", "pitch": "G4", "duration": "1n."}])  # runs into B the first time, into C the second
    notes = [n for n in piano_notes(store) if n.pitch == 67]
    assert [(n.start, n.duration) for n in notes] == [(BAR, 2880), (4 * BAR, 2880)]


def test_a_note_that_would_ring_past_the_end_of_the_song_is_cut_there_and_kept_as_written(store):
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "C", "bars": 1}], "occurrences": new_occurrences("A", "B", "A", "C")})
    write(store, "A", [{"position": "2:1:0", "pitch": "G4", "duration": 4800}])  # 2.5 bars: fits after the first A, not after the second
    notes = [n for n in piano_notes(store) if n.pitch == 67]
    assert [(n.start, n.duration) for n in notes] == [(BAR, 4800), (4 * BAR, 2 * BAR)]  # the second runs to the end of the 6-bar song
    assert store.state["clips"]["Piano"]["A"]["clip"]["notes"][0]["duration"] == 4800


def test_a_note_must_start_inside_its_section(store):
    build_song(store)
    with pytest.raises(BandroomError) as exc:
        write(store, "B", [{"position": "2:1:0", "pitch": "E4", "duration": "4n"}])
    assert exc.value.code == "COMPILE_ERROR" and exc.value.where == "Piano@B.notes[0]"


def test_a_shorter_song_cuts_a_running_note_at_its_end_and_a_longer_one_lets_it_ring_again(store):
    build_song(store)  # A(2) B(1) A(2)
    write(store, "B", [{"position": "1:3:0", "pitch": "E4", "duration": "1n."}])  # 2880 ticks from bar 3, beat 3
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")})  # B is now last
    assert [(n.start, n.duration) for n in piano_notes(store) if n.pitch == 64] == [(2 * BAR + 960, 960)]
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")})
    assert [(n.start, n.duration) for n in piano_notes(store) if n.pitch == 64] == [(2 * BAR + 960, 2880)]


def test_same_pitch_notes_overlap_as_stored(store):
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


def test_notes_of_one_pitch_starting_together_all_go_out(store):
    build_song(store)
    twin = {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}
    # Twins alike but for their releases: both go out, each with its own.
    write(store, "A", [{**twin, "release_velocity": 20}, {**twin, "release_velocity": 70}])
    assert [(n.start, n.duration, n.velocity, n.release) for n in piano_notes(store) if n.start < BAR] == [(0, 480, 90, 20), (0, 480, 90, 70)]
    # Of different lengths, the longer written first: both go out, the shorter first, so that each end read back pairs
    # with its own start, velocity and lyric.
    write(store, "A", [{**twin, "duration": "2n", "velocity": 50, "release_velocity": 70, "lyric": "long"}, {**twin, "release_velocity": 20, "lyric": "short"}])
    midi = read_midi(export_bytes(store.state).data)
    assert [(e.tick, e.kind, e.get("velocity")) for e in midi.track(1) if e.kind in ("note_on", "note_off") and e.tick < BAR] == [
        (0, "note_on", 90),
        (0, "note_on", 50),
        (480, "note_off", 20),
        (960, "note_off", 70),
    ]
    assert [(n.start, n.duration, n.velocity, n.release) for n in piano_notes(store) if n.start < BAR] == [(0, 480, 90, 20), (0, 960, 50, 70)]
    lyrics = [m.text for m in mido.MidiFile(file=io.BytesIO(export_bytes(store.state).data)).tracks[1] if m.type == "lyrics"]
    assert lyrics[:2] == ["short", "long"]  # each note's lyric goes out with its start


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
    store.append("ai.main", "structure_set", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 2, "beat": 2, "tick": 360, "bpm": 90}, {"bar": 2, "beat": 2, "tick": 240, "bpm": 100}]}]})
    assert store.state["structure"]["occurrence_settings"][0]["tempo_map"] == [{"bar": 2, "beat": 2, "tick": 240, "bpm": 100}, {"bar": 2, "beat": 2, "tick": 360, "bpm": 90}]
    assert tempo_points(store.state, song_layout(store.state)) == [(0, 96), (2 * BAR, 96), (3 * BAR, 96), (4 * BAR + 720, 100), (4 * BAR + 840, 90)]
    midi = read_midi(export_bytes(store.state).data)
    assert [e.tick for e in midi.track(0) if e.kind == "set_tempo"] == [0, 2 * BAR, 3 * BAR, 4 * BAR + 720, 4 * BAR + 840]


def test_a_tick_on_the_beat_is_recorded_as_no_tick(store):
    build_song(store)
    store.append("ai.main", "structure_set", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 2, "tick": 0, "bpm": 100}]}]})
    assert store.state["structure"]["occurrence_settings"][0]["tempo_map"] == [{"bar": 2, "bpm": 100}]


@pytest.mark.parametrize(
    "tempo_map, where",
    [
        ([{"bar": 2, "tick": 480, "bpm": 100}], "tempo_map[0].tick"),  # a whole beat: use beat instead
        ([{"bar": 2, "tick": -1, "bpm": 100}], "tempo_map[0].tick"),
        ([{"bar": 2, "tick": 1.5, "bpm": 100}], "tempo_map[0].tick"),
        ([{"bar": 3, "tick": 10, "bpm": 60, "ramp": True}], "tempo_map[0].bar"),  # the end accepts only beat 1, tick 0
    ],
)
def test_tempo_ticks_are_checked(store, tempo_map, where):
    build_song(store)
    with pytest.raises(BandroomError) as exc:
        store.append("ai.main", "structure_set", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": tempo_map}]})
    assert exc.value.code == "BAD_TEMPO" and exc.value.where.endswith(where) and exc.value.hint


def note_events(store, pitch=60):
    midi = read_midi(export_bytes(store.state).data)
    return [(e.tick, e.kind) for e in midi.track(1) if e.kind in ("note_on", "note_off") and e.get("note") == pitch]


def test_a_note_inside_a_longer_one_of_the_same_pitch_is_taken_and_goes_out_as_stored(store):
    build_song(store)
    write(store, "A", [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}, {"position": "1:2:0", "pitch": "C4", "duration": "4n"}])
    assert note_events(store)[:4] == [(0, "note_on"), (480, "note_on"), (960, "note_off"), (BAR, "note_off")]


def test_a_note_ringing_into_the_next_section_over_a_note_of_its_pitch_goes_out_as_stored(store):
    build_song(store)  # A(2) B(1) A(2)
    write(store, "A", [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}])
    write(store, "B", [{"position": "1:1:0", "pitch": "C4", "duration": "1n."}])  # rings through the second A's first note
    assert note_events(store) == [
        (0, "note_on"),
        (480, "note_off"),
        (2 * BAR, "note_on"),
        (3 * BAR, "note_on"),
        (3 * BAR + 480, "note_off"),
        (3 * BAR + 960, "note_off"),
    ]


def test_a_change_of_bars_moves_notes_and_cuts_only_at_the_end_of_the_song(store):
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")})
    create_track(store, "ai.main", "Piano", "Acoustic Grand Piano")
    write(store, "A", [{"position": "1:1:0", "pitch": "C4", "duration": 2 * BAR}])
    write(store, "B", [{"position": "1:2:0", "pitch": "C4", "duration": "4n"}])
    # A made one bar long: B's C4 now starts inside A's, and both go out as stored.
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")})
    assert note_events(store) == [(0, "note_on"), (BAR + 480, "note_on"), (BAR + 960, "note_off"), (2 * BAR, "note_off")]
    assert not_played(store.state, song_layout(store.state)) == []
    # A one-bar song cuts both A's notes at its end; with B back, they ring as written again.
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}], "occurrences": new_occurrences("A")})
    write(store, "A", [{"position": "1:1:0", "pitch": "C4", "duration": 3 * BAR}, {"position": "1:2:0", "pitch": "C4", "duration": 2 * BAR}])
    assert note_events(store) == [(0, "note_on"), (480, "note_on"), (BAR, "note_off"), (BAR, "note_off")]
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")})
    assert note_events(store) == [(0, "note_on"), (480, "note_on"), (BAR + 480, "note_on"), (BAR + 960, "note_off"), (2 * BAR, "note_off"), (2 * BAR, "note_off")]


def test_every_section_starts_clean_whatever_follows(store):
    build_song(store)
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "C", "bars": 1}], "occurrences": new_occurrences("A", "B", "A", "C")})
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
