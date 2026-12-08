"""MIDI export: golden bytes plus a semantic check of what the bytes contain.

Regenerate the golden file after an intended change with
``BANDROOM_UPDATE_GOLDEN=1 pytest tests/test_smf.py``, then inspect the diff.
"""

import io
import os

import mido

from bandroom.core.events import EventStore
from bandroom.export.smf import export_bytes

from .conftest import GOLDEN, apply_events, load_events


def golden_state(tmp_path):
    store = EventStore.open(tmp_path / "golden.db", checkpoint_every=5)
    try:
        apply_events(store, load_events("basic_events.json"))
        return store.state
    finally:
        store.close()


def test_golden_midi_bytes(tmp_path):
    data = export_bytes(golden_state(tmp_path)).data
    golden = GOLDEN / "basic.mid"
    if os.environ.get("BANDROOM_UPDATE_GOLDEN") == "1":
        golden.write_bytes(data)
    assert data == golden.read_bytes()


def test_midi_contents(tmp_path):
    result = export_bytes(golden_state(tmp_path))
    assert result.warnings == []
    assert result.notes == 6 * 2 + 4 * 2 + 1 + 3  # Piano and Bass A play twice
    midi = mido.MidiFile(file=io.BytesIO(result.data), charset="utf-8")
    assert midi.type == 1 and midi.ticks_per_beat == 480
    assert len(midi.tracks) == 4

    conductor = absolute(midi.tracks[0])
    assert ("track_name", 0, "Golden ゴールデン") in [(m.type, t, getattr(m, "name", None)) for t, m in conductor]
    meta = {(m.type, t): m for t, m in conductor}
    assert meta[("time_signature", 0)].numerator == 3 and meta[("time_signature", 0)].denominator == 4
    assert meta[("key_signature", 0)].key == "F#m"
    tempos = [(t, round(mido.tempo2bpm(m.tempo), 2)) for t, m in conductor if m.type == "set_tempo"]
    assert tempos == [(0, 92.5), (2 * 1440, 100.0)]
    markers = [(t, m.text) for t, m in conductor if m.type == "marker"]
    assert markers == [(0, "A"), (2 * 1440, "B"), (3 * 1440, "A")]

    names = [next(m.name for m in track if m.type == "track_name") for track in midi.tracks[1:]]
    assert names == ["Piano", "Bass", "Drums"]
    piano, bass, drums = (absolute(t) for t in midi.tracks[1:])
    assert {m.channel for _, m in piano if not m.is_meta} == {0}
    assert {m.channel for _, m in bass if not m.is_meta} == {1}
    assert {m.channel for _, m in drums if not m.is_meta} == {9}
    assert [m.program for _, m in bass if m.type == "program_change"] == [32]
    assert ("text", "bandroom:author=ai.main") in [(m.type, getattr(m, "text", None)) for _, m in piano]

    # Triplets land on exact ticks; the second A repeats the first A three bars later.
    piano_on = [(t, m.note) for t, m in piano if m.type == "note_on"]
    assert (960 + 160, 64) in piano_on and (960 + 320, 66) in piano_on
    assert (3 * 1440 + 960 + 160, 64) in piano_on
    # Every track ends at the end of the song.
    for track in midi.tracks:
        assert absolute(track)[-1][0] == 5 * 1440


def absolute(track):
    now, out = 0, []
    for message in track:
        now += message.time
        out.append((now, message))
    return out
