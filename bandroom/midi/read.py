"""Reading a Standard MIDI File into events with absolute times.

Only bytes go in; nothing is opened or written here. Every message is kept,
including running-status shortcuts written out in full, system exclusive data
and every meta event, so what a file holds can be checked or brought into a
song without loss.

One spelling is folded into the other: a Note On with velocity 0 is a Note
Off with release velocity 64, as the MIDI specification defines it.

Text in meta events (names, lyrics, markers) is kept as its raw bytes, read
one byte per character, because files do not say which encoding they use;
``text_of`` reads it as UTF-8 when it is valid UTF-8.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

import mido

from bandroom.errors import BandroomError


@dataclass(frozen=True)
class Event:
    tick: int  # from the start of the file
    track: int  # index of the track in the file
    order: int  # position in its track, for events at the same tick
    kind: str  # the message type, as mido names it: note_on, control_change, set_tempo, sysex ...
    channel: int | None  # 0-15 for channel messages
    values: tuple[tuple[str, Any], ...]  # every other field, sorted by name

    def get(self, name: str, default: Any = None) -> Any:
        return dict(self.values).get(name, default)


@dataclass(frozen=True)
class MidiFile:
    format: int  # 0, 1 or 2
    ticks_per_beat: int
    track_count: int
    events: tuple[Event, ...] = field(default=())

    def track(self, index: int) -> list[Event]:
        return [e for e in self.events if e.track == index]


def read_midi(data: bytes) -> MidiFile:
    """Parse the bytes of a .mid file. Raises BAD_MIDI when they are not one."""
    try:
        parsed = mido.MidiFile(file=io.BytesIO(data), charset="latin1", clip=False)
    except (OSError, EOFError, ValueError, KeyError, IndexError) as exc:
        raise BandroomError("BAD_MIDI", f"Not a readable MIDI file: {exc}", hint="Check that the file is a Standard MIDI File (.mid).") from exc
    events: list[Event] = []
    for index, track in enumerate(parsed.tracks):
        tick = 0
        for order, message in enumerate(track):
            tick += message.time
            events.append(_event(message, tick, index, order))
    return MidiFile(parsed.type, parsed.ticks_per_beat, len(parsed.tracks), tuple(events))


def _event(message: Any, tick: int, track: int, order: int) -> Event:
    fields = dict(message.dict())
    fields.pop("time", None)
    kind = fields.pop("type")
    channel = fields.pop("channel", None)
    if kind == "note_on" and fields.get("velocity") == 0:
        kind, fields["velocity"] = "note_off", 64
    for name, value in fields.items():
        if isinstance(value, list):  # system exclusive data and other byte lists
            fields[name] = tuple(value)
    return Event(tick, track, order, kind, channel, tuple(sorted(fields.items())))


TEXT_FIELDS = ("text", "name")


def text_of(event: Event) -> str | None:
    """The text of a meta event: UTF-8 when its bytes are valid UTF-8, otherwise one byte per character."""
    for name in TEXT_FIELDS:
        value = event.get(name)
        if isinstance(value, str):
            raw = value.encode("latin1")
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return value
    return None
