"""Reading a Standard MIDI File into events with absolute times.

Only bytes go in; nothing is opened or written here. Every message is kept,
including running-status shortcuts written out in full, system exclusive data
and every meta event, so what a file holds can be checked without loss.

One spelling is folded into the other: a Note On with velocity 0 is a Note
Off with release velocity 64, as the MIDI specification defines it.

Text in meta events (names, lyrics, markers) is kept as its raw bytes, read
one byte per character, because files do not say which encoding they use;
``text_of`` reads it as UTF-8 when it is valid UTF-8.

``paired_notes`` turns Note On and Note Off events into notes. Notes of one
pitch on one channel may overlap; each Note Off ends the earliest note of that
pitch still sounding (first in, first out).
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

import mido

from bandroom.errors import BandroomError
from bandroom.midi.numbers import NEUTRAL_RELEASE_VELOCITY, PROGRAM_NAME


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
    hint = "Check that the file is a Standard MIDI File (.mid)."
    try:
        parsed = mido.MidiFile(file=io.BytesIO(data), charset="latin1", clip=False)
    except Exception as exc:  # the parser's errors have no common class: whatever it cannot read is not a MIDI file here
        raise BandroomError("BAD_MIDI", f"Not a readable MIDI file: {exc}", hint=hint) from exc
    if parsed.ticks_per_beat <= 0:  # the header's top bit set: times in SMPTE frames, not in beats
        raise BandroomError("BAD_MIDI", "The file counts time in SMPTE frames, not in ticks per beat", hint=f"{hint} Save it with its times in beats.")
    events: list[Event] = []
    for index, track in enumerate(parsed.tracks):
        tick = 0
        for order, message in enumerate(track):
            tick += message.time
            events.append(_event(message, tick, index, order))
    return MidiFile(parsed.type, parsed.ticks_per_beat, len(parsed.tracks), tuple(events))


_NAMED_METAS = {PROGRAM_NAME: "program_name"}


def _file_order(event: Event) -> tuple[int, int, int]:
    """The order events stand in the file: by track, then tick, then their place in the track."""
    return event.track, event.tick, event.order


def _event(message: Any, tick: int, track: int, order: int) -> Event:
    fields = dict(message.dict())
    fields.pop("time", None)
    kind = fields.pop("type")
    channel = fields.pop("channel", None)
    if kind == "note_on" and fields.get("velocity") == 0:
        kind, fields["velocity"] = "note_off", NEUTRAL_RELEASE_VELOCITY
    if kind == "unknown_meta" and fields.get("type_byte") in _NAMED_METAS:  # meta events mido has no name for
        kind = _NAMED_METAS[fields["type_byte"]]
        fields = {"name": bytes(fields["data"]).decode("latin-1")}
    for name, value in fields.items():
        if isinstance(value, list):  # system exclusive data and other byte lists
            fields[name] = tuple(value)
    return Event(tick, track, order, kind, channel, tuple(sorted(fields.items())))


@dataclass(frozen=True)
class PairedNote:
    start: int  # tick
    duration: int  # ticks
    track: int
    channel: int
    pitch: int
    velocity: int
    release: int  # Note Off velocity


def paired_notes(events: list[Event] | tuple[Event, ...]) -> tuple[list[PairedNote], list[Event]]:
    """Notes from their starts and ends, in start order, and the events left without a partner.

    Events are taken in file order (tick, then position in the track). A Note
    Off with no note sounding, and a Note On never ended, are returned as left over.
    """
    sounding: dict[tuple[int, int, int], list[Event]] = {}
    notes: list[PairedNote] = []
    left: list[Event] = []
    for event in sorted(events, key=_file_order):
        if event.kind not in ("note_on", "note_off"):
            continue
        key = (event.track, event.channel or 0, event.get("note"))
        if event.kind == "note_on":
            sounding.setdefault(key, []).append(event)
        elif sounding.get(key):
            on = sounding[key].pop(0)
            notes.append(PairedNote(on.tick, event.tick - on.tick, on.track, key[1], key[2], on.get("velocity"), event.get("velocity")))
        else:
            left.append(event)
    left += [event for waiting in sounding.values() for event in waiting]
    notes.sort(key=lambda n: (n.track, n.start, n.channel, n.pitch, n.duration))
    left.sort(key=_file_order)
    return notes, left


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
