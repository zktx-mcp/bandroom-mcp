"""Reading exported MIDI in tests through Bandroom's own reader (bandroom.midi.read)."""

from __future__ import annotations

from typing import Any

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


def song_file(song) -> MidiFile:
    return read_midi(export_bytes(song["store"].state).data)


def track(midi: MidiFile, index: int, *, meta: bool = True) -> list[tuple[int, Msg]]:
    read = [(e.tick, Msg(e)) for e in midi.track(index)]
    return [(t, m) for t, m in read if meta or not m.is_meta]
