"""Reading a Standard MIDI File into events with absolute times.

Only bytes go in; nothing is opened or written here. Every message is kept,
including running-status shortcuts written out in full, system exclusive data
and every meta event, so what a file holds can be checked without loss.

The file's structure is read here, in one place (``_track``): the chunks, each
event's delta time, running status (which only continues a channel message
right before it: system exclusive and meta events end it, SMF 1.0) and the
length of every event, as long as the file gives it within its chunk. An
event's time is the sum of the deltas before it, the delta of an event of a
kind the MIDI library has no name for included. The library only decodes the
values of what is read here: a meta event's data as framed here, by its type.

One spelling is folded into the other: a Note On with velocity 0 is a Note
Off with release velocity 64, as the MIDI specification defines it.

Text in meta events (names, lyrics, markers) is kept as its raw bytes, read
one byte per character, because files do not say which encoding they use;
``text_of`` reads it as UTF-8 when it is valid UTF-8.

``paired_notes`` turns Note On and Note Off events into notes. Notes of one
pitch on one channel may overlap; each Note Off ends the earliest note of that
pitch still sounding (first in, first out). The 16 channels of each port
(FF 21, ``with_ports``) are channels of their own.
"""

from __future__ import annotations

import base64
import struct
from fractions import Fraction
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any

import mido
from mido.messages import SPEC_BY_STATUS
from mido.midifiles.meta import KeySignatureError, build_meta_message

from bandroom.errors import BandroomError
from bandroom.midi.numbers import DATA_BYTE_MAX, KEY_SIGNATURE_META, NEUTRAL_RELEASE_VELOCITY, TEMPO_META, TEXT_META


@dataclass(frozen=True)
class Event:
    tick: int  # from the start of the file
    track: int  # index of the track in the file
    order: int  # position in its track, for events at the same tick
    kind: str  # the message type, as mido names it: note_on, control_change, set_tempo, sysex ...
    channel: int | None  # 0-15 for channel messages
    values: tuple[tuple[str, Any], ...]  # every other field, sorted by name

    meta: tuple[int, bytes] | None = field(default=None, compare=False, repr=False)

    def get(self, name: str, default: Any = None) -> Any:
        return dict(self.values).get(name, default)


@dataclass(frozen=True)
class MidiFile:
    format: int  # 0, 1 or 2
    ticks_per_beat: int
    track_count: int
    events: tuple[Event, ...] = field(default=())
    extensions: tuple[tuple[str, bytes], ...] = ()  # extra header data and opaque chunks beside the MIDI tracks

    def track(self, index: int) -> list[Event]:
        return [e for e in self.events if e.track == index]


def frame_rate(division: int) -> Fraction:
    """Ticks per second for time-code division. The signed -29 denotes 30 drop-frame."""
    rate = -(division >> 8)
    return (Fraction(30_000, 1001) if rate == 29 else Fraction(rate)) * (division & 255)


def read_midi(data: bytes) -> MidiFile:
    """Parse the bytes of a .mid file. Raises BAD_MIDI when they are not one."""
    hint = "Check that the file is a Standard MIDI File (.mid)."
    try:
        midi = _file(bytes(data))
    except Exception as exc:  # whatever cannot be read, here or by the library's decoding, is not a MIDI file here
        raise BandroomError("BAD_MIDI", f"Not a readable MIDI file: {exc}", hint=hint) from exc
    return midi


_HEADER = struct.Struct(">HHh")  # format, number of tracks, division
_CHUNK = struct.Struct(">4sL")  # a chunk's type and length
_META, _EXCLUSIVE, _ESCAPE, _BEGIN = 0xFF, 0xF0, 0xF7, 0x80  # the statuses of a meta event and system exclusive events; the lowest status
_TEXTS = {type_byte: kind for kind, type_byte in TEXT_META.items()}  # meta events that carry text, by type byte
_NAMES = frozenset({"track_name", "instrument_name", "program_name", "device_name"})  # those whose text is a name


def _chunk(data: bytes, at: int, kind: bytes) -> tuple[int, int]:
    """Where the chunk of type ``kind`` at ``at`` holds its data: (start, end)."""
    if len(data) - at < _CHUNK.size:
        raise ValueError("the file ends before a chunk's header")
    found, length = _CHUNK.unpack_from(data, at)
    if found != kind:
        raise ValueError(f"{kind.decode()} not found where a chunk starts")
    return at + _CHUNK.size, at + _CHUNK.size + length


def _file(data: bytes) -> MidiFile:
    start, end = _chunk(data, 0, b"MThd")
    if len(data[start:end]) < _HEADER.size:
        raise ValueError("the header is too short")
    form, count, division = _HEADER.unpack_from(data, start)
    if form not in (0, 1, 2) or not count or form == 0 and count != 1:
        raise ValueError("invalid format or track count")
    if not division or division < 0 and (division >> 8 not in (-24, -25, -29, -30) or not division & 255):
        raise ValueError("invalid time division")
    events: list[Event] = []
    extensions = []
    if end > start + _HEADER.size:
        extensions.append(("header", data[start + _HEADER.size:end]))
    for index in range(count):
        before = end
        while data[end:end + 4] != b"MTrk" and end + 8 <= len(data):
            _, end = _chunk(data, end, data[end:end + 4])
        if before < end:
            extensions.append((str(index), data[before:end]))
        start, end = _chunk(data, end, b"MTrk")
        if end > len(data):
            raise ValueError(f"track {index} runs past the end of the file")
        events += _track(data, start, end, index)
    if end < len(data):
        extensions.append(("end", data[end:]))
    return MidiFile(form, division, count, tuple(events), tuple(extensions))


def with_extensions(data: bytes, tracks: list[int], extensions: dict[str, str]) -> bytes:
    """Return opaque SMF data at the header, before its original track or at the end (RP-001, Chunk Types)."""
    extra = {position: base64.b64decode(raw) for position, raw in extensions.items()}
    start, end = _chunk(data, 0, b"MThd")
    header = data[start:end] + extra.get("header", b"")
    output = [_CHUNK.pack(b"MThd", len(header)), header]
    for index in tracks:
        at = end
        _, end = _chunk(data, at, b"MTrk")
        output.extend((extra.get(str(index), b""), data[at:end]))
    return b"".join([*output, extra.get("end", b"")])


def _track(data: bytes, at: int, end: int, index: int) -> list[Event]:
    """A track chunk's events, each with the sum of the deltas up to it."""

    def take(count: int) -> bytes:
        nonlocal at
        if count > end - at:
            raise ValueError(f"an event of track {index} runs past the end of its chunk")
        at += count
        return data[at - count:at]

    def number() -> int:  # a variable-length quantity
        value = 0
        while True:
            byte = take(1)[0]
            value = value << 7 | byte & 0x7F
            if value > 0x0FFFFFFF:
                raise ValueError("variable-length number exceeds four bytes")
            if byte < _BEGIN:
                return value

    out: list[Event] = []
    tick = 0
    continuing = False
    running = None  # the status a data byte in its place continues: only a channel message's, right before it
    while at < end:
        tick += number()
        status = take(1)[0]
        given: list[int] = []
        if status < _BEGIN:  # running status: the byte is the first data byte
            if running is None:
                raise ValueError(f"track {index} has a data byte with no channel message status right before it")
            status, given = running, [status]
        # A system exclusive or meta event ends running status (SMF 1.0); a channel message sets it.
        running = status if status < _EXCLUSIVE else None
        if status == _META:
            type_byte = take(1)[0]
            raw = take(number())
            kind, channel, fields = _meta_fields(type_byte, raw)
        elif status in (_EXCLUSIVE, _ESCAPE):
            body = list(take(number()))
            ends = body[-1:] == [_ESCAPE]
            if status == _EXCLUSIVE and ends and all(b < _BEGIN for b in body[:-1]):
                kind, channel, fields = "sysex", None, {"data": body[:-1]}
            else:
                packet = "start" if status == _EXCLUSIVE else "continue" if continuing else "escape"
                kind, channel, fields = "packet", None, {"packet": packet, "data": body}
            continuing = (status == _EXCLUSIVE or continuing) and not ends
        else:
            if status not in SPEC_BY_STATUS:
                raise ValueError(f"undefined status byte 0x{status:02x}")
            values = given + list(take(SPEC_BY_STATUS[status]["length"] - 1 - len(given)))
            if any(value > DATA_BYTE_MAX for value in values):
                raise ValueError("data byte must be in range 0..127")
            kind, channel, fields = _fields(mido.Message.from_bytes([status, *values]))
        event = _event(kind, channel, fields, tick, index, len(out))
        out.append(replace(event, meta=(type_byte, raw)) if status == _META else event)
    return out


def message_event(data: bytes, tick: int, packet: str | None = None) -> Event:
    """One message of a track that ``smf`` built, by its bytes (``Scheduled.data``), as the event the file's reading
    gives of it."""
    if packet is not None:
        return _event("packet", None, {"packet": packet, "data": list(data[1:])}, tick, 0, 0)
    if data[0] == _META:
        length_end = next(at for at in range(2, len(data)) if data[at] < _BEGIN) + 1  # the last byte of a variable-length quantity
        return _event(*_meta_fields(data[1], data[length_end:]), tick, 0, 0)
    return _event(*_fields(mido.Message.from_bytes(list(data))), tick, 0, 0)


def map_value(kind, data):
    """Read the known part of a raw tempo or key even with extension bytes (SMF 1.0, Track Chunks).
    Keep the original bytes for the file. A zero tempo supplies no clock."""
    if kind == TEMPO_META and len(data) >= 3:
        return build_meta_message(kind, data[:3]).tempo or None
    if kind == KEY_SIGNATURE_META and len(data) >= 2:
        try:
            return build_meta_message(kind, data[:2]).key
        except KeySignatureError:
            pass
    return None


def _meta_fields(type_byte: int, body: bytes) -> tuple[str, int | None, dict[str, Any]]:
    """A meta event from its type and its data, as ``_track`` framed them: a text kept byte for byte, one character per
    byte (the library would decode it with a character set it keeps for the whole process); the rest as the library
    decodes the data of that type (a channel prefix with the channel it names), an unknown type as its type byte and
    data."""
    if type_byte in _TEXTS:
        kind = _TEXTS[type_byte]
        return kind, None, {"name" if kind in _NAMES else "text": body.decode("latin-1")}
    if type_byte >= 128:
        raise ValueError("invalid meta event type")
    message = build_meta_message(type_byte, list(body))
    if message.type not in ("unknown_meta", "sequencer_specific") and message.bytes() != mido.UnknownMetaMessage(type_byte, data=body).bytes():
        # A known type can carry more bytes than this edition interprets (RP-001, Track Chunks).
        return "unknown_meta", None, {"type_byte": type_byte, "data": list(body)}
    return _fields(message)


def _fields(message: Any) -> tuple[str, int | None, dict[str, Any]]:
    """A decoded message's kind, channel and other values (its time is the file's, not the library's)."""
    fields = dict(message.dict())
    fields.pop("time", None)
    return fields.pop("type"), fields.pop("channel", None), fields


def _file_order(event: Event) -> tuple[int, int, int]:
    """The order events stand in the file: by track, then tick, then their place in the track."""
    return event.track, event.tick, event.order


def _event(kind: str, channel: int | None, fields: dict[str, Any], tick: int, track: int, order: int) -> Event:
    if kind == "note_on" and fields.get("velocity") == 0:
        kind, fields["velocity"] = "note_off", NEUTRAL_RELEASE_VELOCITY
    for name, value in fields.items():
        if isinstance(value, list):  # system exclusive data and other byte lists
            fields[name] = tuple(value)
    return Event(tick, track, order, kind, channel, tuple(sorted(fields.items())))


PORT = "midi_port"  # the meta event (FF 21) naming the port its track's events after it go to


def with_ports(events: Iterable[Event]) -> Iterator[tuple[Event, int | None]]:
    """Events in the order they stand in the file, each with the port its track named last before it, counted from 1
    (the event's byte is one less); None where the track has named none, which a file may leave to its reader. A port
    event has the port it names."""
    ports: dict[int, int] = {}  # by track
    for event in sorted(events, key=_file_order):
        if event.kind == PORT:
            ports[event.track] = event.get("port") + 1
        yield event, ports.get(event.track)


@dataclass(frozen=True)
class PairedNote:
    start: int  # tick
    duration: int  # ticks
    track: int
    channel: int
    pitch: int
    velocity: int
    release: int  # Note Off velocity
    order: int
    end_order: int
    port: int | None = None  # where the note starts (``with_ports``)


def paired_notes(events: list[Event] | tuple[Event, ...]) -> tuple[list[PairedNote], list[Event]]:
    """Notes from their starts and ends, in start order, and the events left without a partner. A note is of one channel
    of one port (``with_ports``): ``events`` are whole tracks, their port events included.

    Events are taken in file order (tick, then position in the track). A Note
    Off with no note sounding, and a Note On never ended, are returned as left over.
    """
    sounding: dict[tuple[int, int | None, int, int], list[Event]] = {}
    notes: list[PairedNote] = []
    left: list[Event] = []
    for event, port in with_ports(events):
        if event.kind not in ("note_on", "note_off"):
            continue
        channel, pitch = event.channel or 0, event.get("note")
        key = (event.track, port, channel, pitch)
        if event.kind == "note_on":
            sounding.setdefault(key, []).append(event)
        elif sounding.get(key):
            on = sounding[key].pop(0)
            notes.append(PairedNote(on.tick, event.tick - on.tick, on.track, channel, pitch, on.get("velocity"), event.get("velocity"), on.order, event.order, port))
        else:
            left.append(event)
    left += [event for waiting in sounding.values() for event in waiting]
    notes.sort(key=lambda n: (n.track, n.start, n.port or 0, n.channel, n.pitch, n.duration))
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
