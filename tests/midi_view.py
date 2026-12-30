"""Reading MIDI in tests through Bandroom's own reader (bandroom.midi.read; test_midi_read checks it against mido)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import mido

from bandroom.export.smf import export_bytes
from bandroom.midi.read import Event, MidiFile, read_midi, text_of


class Msg:
    """One read event, with the attribute names the tests use (type, control, value, ...)."""

    def __init__(self, event: Event):
        self.event = event
        self.type = event.kind
        self.channel = event.channel
        self.is_meta = event.channel is None and event.kind != "sysex"

    def __getattr__(self, name: str) -> Any:
        if name in ("text", "name"):
            return text_of(self.event)
        values = dict(self.event.values)
        if name not in values:
            raise AttributeError(name)
        return values[name]


def song_bytes(session) -> bytes:
    """The song of a session as an export writes it now, without writing a file."""
    return export_bytes(session["store"].state).data


def exported(session) -> MidiFile:
    """The song of a session as an export writes it now."""
    return read_midi(song_bytes(session))


def written(path: Path) -> MidiFile:
    """A MIDI file on disk, such as exports/song.mid."""
    return read_midi(path.read_bytes())


def track(midi: MidiFile, index: int, *, meta: bool = True) -> list[tuple[int, Msg]]:
    read = [(e.tick, Msg(e)) for e in midi.track(index)]
    return [(t, m) for t, m in read if meta or not m.is_meta]


def named(midi: MidiFile, name: str) -> list[tuple[int, Msg]]:
    """The track with this track name."""
    return next(read for read in map(lambda i: track(midi, i), range(midi.track_count)) if any(m.type == "track_name" and m.name == name for _, m in read))


def tempos(midi: MidiFile) -> list[tuple[int, float]]:
    """Every tempo change as (tick, bpm), the bpm to two decimals."""
    return [(t, round(mido.tempo2bpm(m.tempo), 2)) for t, m in track(midi, 0) if m.type == "set_tempo"]


def programs(midi: MidiFile) -> list[int]:
    """Every program change, track by track."""
    return [m.program for i in range(midi.track_count) for _, m in track(midi, i) if m.type == "program_change"]
