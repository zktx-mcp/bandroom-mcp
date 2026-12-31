"""Comparing two MIDI files by what they mean, not how their bytes are laid out.

Two files mean the same when every track holds the same events, value for value, at the same ticks, in an order that
means the same. Differences that carry no meaning are ignored: how times are split into deltas, running status, a Note
On with velocity 0 written for a Note Off, and the order at one tick of events the file shows cannot act on each other.

What the file attaches an event to is compared as part of it, at the event (``_attached``). A channel message, a system
exclusive message and a channel prefix go to the port their track named last before them (FF 21, ``read.with_ports``), or
to none it names: a track that names no port leaves it to the reader of the file, which is not the same as naming the
first. A channel is one of the 16 of its port (``Line``). A program name (FF 08)
names the program selection immediately after it in its track, its bank selects if any and its program change on one
channel (RP-019; anything else in between, and it names none), the selection known by its place (the channel, the tick
and which of that channel's program changes at the tick it is); a channel
prefix (FF 20) gives the other meta and system exclusive events after it in its track its channel, until a channel
message or another prefix comes. So a name, a prefix, a port event or a channel message moved across another is a
difference where the attachment changes. A difference shows the attachment by its place and what it selects. The prefix
and the port event themselves are meta events.

Events at one tick of a track are compared in the order written within each group (``_group``):
- all messages of one channel of one port (a bank select, then the program it picks; a program, then the notes that use
  it; a reset, then new controller values; the pedal, then the note offs it holds),
- all system exclusive messages of a track (a type resets the settings sent before it),
- each kind of meta event of a track.

Between groups that hold the same events in both files, even beside groups that changed, the order of a track's channel
messages and system exclusive messages at one tick is compared too, unless each file shows the two cannot act on each
other (``_apart``), by what it shows before the later of the two is sent (``_Evidence``): so a message that changes
what is shown counts on the side of it each file puts the other message. Messages are sent as the file is played
(``_evidence``): in a format 0 or 1 file the tracks together, by tick, then track, then place in the track; in a format
2 file each track is a pattern of its own, from its own start. Each goes to the device its track names before it (FF 09
device name, RP-019) or, with no name, to a device that may be any of them, by the port it goes to: the ports of a file
may be one device's or several's, so what is sent to one port may reach what plays another.

A file shows two messages cannot act on each other only while, for their device, every system exclusive message since
the start or the last reset message (``RESET_MESSAGES``) sent to it is one this comparison reads (a reset message, a
song effect setting of ``effects.SETTINGS`` or a GS part setting of ``PART_SETTINGS`` and the rhythm part, each exactly
as Bandroom writes it). Then each part plays its own channel of its port (``gs_channel``): messages of two channels, or a
part setting and the messages of another channel, do not act on each other, unless one receiver may take both messages
(``_Evidence.joins``), judged by each message's channel and what it is to a receiver (``_reach``: a channel mode message
of ``MODE_RANGE``, another controller, or another voice message): both channels' parts go through the shared insertion
effect (``efx``), where a controller of one channel can change what the other plays; both channels' parts play one
drum map (the rhythm part setting: part 10 of each port plays map 1 from the start and after a reset, another part as the
setting gives it), whose drum set either part's program selects; or a receiver the channel mode
messages (``MODE_CONTROLLERS``) set takes both (``_takes``). A receiver takes mode messages on its basic channel only,
the channel its mode messages came on. With Omni On, until Omni Off on its channel, it takes every other message on
every channel of its port; with Mono On (MIDI 1.0 Mode 4), until Poly On on its channel, every other message on the number of
channels the message gives from its own (0: every channel from it on) and controllers on its global controller
channel, the one below its own (16 below 1). Any other system exclusive message (of another device, or at another address, such as a part's receive channel) can change which part plays which channel or what the channels
share, so from it on until a reset every such order is compared. What a message may add (other bytes, a part put
through the effect or into a drum map, Omni On, Mono On) counts for every device it may reach; what takes evidence back
(a reset, a part taken off the effect or out of a drum map, Omni Off, Poly On, Mono On replacing an earlier one) only
for its own device and port, and a reset leaves the channel modes as they were. A reset message or a song effect setting is compared in order with every channel
message beside it. Meta events act on no message here.

This says what differs in the file, not how a synthesizer sounds it: an order reported as different can sound the same
on a particular synthesizer. The synthesizer engine alone decides what a receiver holds and plays.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Any, NamedTuple

from bandroom.export.effects import SETTINGS as EFFECT_SETTINGS
from bandroom.export.system_exclusive import PART_SETTINGS, RESET_MESSAGES, RHYTHM_PART, Parameter, gs_channel, gs_data_set
from bandroom.midi.numbers import BANK_SELECT, BANK_SELECT_LSB, CHANNELS, DRUM_CHANNEL, MODE_CONTROLLERS, MODE_RANGE
from bandroom.midi.read import Event, MidiFile, with_ports

SYSTEM_EXCLUSIVE = "system exclusive"
CHANNEL_PREFIX = "channel_prefix"  # the meta event (FF 20) naming the channel of the meta and system exclusive events after it
PROGRAM_NAMING = "program_name"  # the meta event (FF 08) naming the program selection after it
DEVICE_NAME = "device_name"  # the meta event (FF 09) naming the device its track's events after it go to


@dataclass(frozen=True)
class Difference:
    track: int
    tick: int
    group: str
    left: tuple[str, ...]
    right: tuple[str, ...]

    def __str__(self) -> str:
        return f"track {self.track}, tick {self.tick}, {self.group}: {list(self.left)} != {list(self.right)}"


class Line(NamedTuple):
    """A channel (0-15) of a port, counted from 1 (None: one the file does not name)."""

    port: int | None
    channel: int

    def __str__(self) -> str:
        return f"{_on_port(self.port)}channel {self.channel + 1}"

    def may_be(self, other: Line) -> bool:
        """Whether both can be one channel: a port not named may be any."""
        return self.channel == other.channel and _may_be(self.port, other.port)


def _on_port(port: int | None) -> str:
    return "" if port is None else f"port {port} "


def _may_be(port: int | None, other: int | None) -> bool:
    return port == other or None in (port, other)


def _group(event: Event, port: int | None) -> str:
    """The events whose order at one tick matters to each other share a group."""
    channel = _channel(event)
    if channel is not None:
        return str(Line(port, channel))
    if event.kind in ("sysex", "packet"):
        return SYSTEM_EXCLUSIVE
    return event.kind


def describe(event: Event, attached: str | None = None, port: int | None = None) -> str:
    """An event as a difference shows it: with its channel, or what the file attaches it to (``attached``, as shown),
    the port it goes to when its track names one, and a long value shortened. What is compared is the whole event."""
    values = ", ".join(f"{name}={_short(value)}" for name, value in event.values)
    shown = f"{event.kind}({values})" if values else event.kind
    if event.channel is not None:  # a channel message, or a prefix naming its channel
        return f"{shown} on {Line(port, event.channel)}"
    shown = shown if port is None else f"{shown} on port {port}"
    return shown if attached is None else f"{shown} {attached}"


def compare(left: MidiFile, right: MidiFile) -> list[Difference]:
    """Every position where the two files mean something different, in time order. Empty when they mean the same."""
    out: list[Difference] = []
    if left.format != right.format or left.ticks_per_beat != right.ticks_per_beat or left.track_count != right.track_count:
        head = lambda f: (f"format {f.format}", f"ticks_per_beat {f.ticks_per_beat}", f"tracks {f.track_count}")  # noqa: E731
        out.append(Difference(-1, 0, "header", head(left), head(right)))
    if left.extensions != right.extensions:
        def contents(file):
            return tuple(f"{place}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}" for place, data in file.extensions)
        out.append(Difference(-1, 0, "extensions", contents(left), contents(right)))
    a, b = _placed(left), _placed(right)
    for place in sorted(set(a) | set(b)):
        here, there = a.get(place, {}), b.get(place, {})
        groups = sorted(set(here) | set(there))
        changed = {group for group in groups if _identities(here.get(group, [])) != _identities(there.get(group, []))}
        out += [Difference(*place, group, _described(here.get(group, [])), _described(there.get(group, []))) for group in groups if group in changed]
        out += _order(place, here, there, [group for group in groups if group not in changed])
    return sorted(out, key=lambda d: (d.tick, d.track, d.group))


def _channel(event: Event) -> int | None:
    """The channel of a channel message; None for any other event (a channel prefix only names one)."""
    return None if event.kind == CHANNEL_PREFIX else event.channel


Where = tuple[int, int]  # an event's track and place in the track


@dataclass(frozen=True)
class _Attachment:
    """What the file attaches an event to: as compared (``identity``) and as a difference shows it (``shown``)."""

    identity: tuple[Any, ...]
    shown: str


@dataclass(frozen=True)
class _Told:
    """What an event's track tells of it before it comes: what it attaches it to (a program name's selection, a prefix's
    channel), the device it names, and the port it names (None: none), which only what goes to a port has."""

    attached: _Attachment | None
    device: str | None
    port: int | None


@dataclass(frozen=True)
class _Placed:
    """An event as it is compared: with what its track tells of it (``told``), and what its file shows before it is sent
    (``shown``, ``_evidence``)."""

    event: Event
    told: _Told
    shown: _Evidence


def _placed(midi: MidiFile) -> dict[tuple[int, int], dict[str, list[_Placed]]]:
    """Each track's events at each tick (track, tick), by group, each group in the order written."""
    told = _attached(midi)
    shown = _evidence(midi, told)
    out: dict[tuple[int, int], dict[str, list[_Placed]]] = defaultdict(lambda: defaultdict(list))
    for event in sorted(midi.events, key=lambda e: (e.track, e.order)):
        where = event.track, event.order
        out[event.track, event.tick][_group(event, told[where].port)].append(_Placed(event, told[where], shown[where]))
    return out


_BANK_SELECTS = {BANK_SELECT: "bank select", BANK_SELECT_LSB: "bank select LSB"}


def _attached(midi: MidiFile) -> dict[Where, _Told]:
    """What each event's track tells of it (module doc): the program selection a program name names, or the channel
    a prefix gives a meta or system exclusive event; the device named before it, and the port it goes to."""
    told: dict[Where, _Told] = {}
    ports = {(event.track, event.order): port for event, port in with_ports(midi.events)}
    for index in range(midi.track_count):
        track = sorted(midi.track(index), key=lambda e: e.order)
        prefix: Line | None = None
        device = None
        banks: dict[Line, dict[int, int]] = defaultdict(dict)  # each channel's bank selects in force
        counted: dict[tuple[Line, int], int] = defaultdict(int)  # each channel's program changes so far at a tick
        selections: dict[int, _Attachment] = {}  # the selection each program change makes, by its place in the track
        for event in track:
            attached = None
            channel, port = _channel(event), ports[index, event.order]
            before = device
            if event.kind == DEVICE_NAME:
                device = event.get("name")
            if event.kind == CHANNEL_PREFIX:
                prefix = Line(port, event.channel)  # type: ignore[arg-type]
            elif channel is not None:
                prefix = None
            elif prefix is not None:
                attached = _Attachment(("prefix", prefix), f"under prefix {prefix}")
            told[index, event.order] = _Told(attached, before, port if event.channel is not None or event.kind in ("sysex", "packet") else None)
            if channel is None:
                continue
            line = Line(port, channel)
            if event.kind == "control_change" and event.get("control") in _BANK_SELECTS:
                banks[line][event.get("control")] = event.get("value")
            elif event.kind == "program_change":
                counted[line, event.tick] += 1
                nth = counted[line, event.tick]
                facts = [f"{_BANK_SELECTS[control]} {value}" for control, value in sorted(banks[line].items())]
                facts.append(f"program {event.get('program')}")
                selections[event.order] = _Attachment(
                    ("program", line, event.tick, nth),
                    f"naming program change {nth} of {line} at tick {event.tick}: {', '.join(facts)}",
                )
        for place, event in enumerate(track):
            if event.kind == PROGRAM_NAMING and (named := _named_selection(track[place + 1:], selections)) is not None:
                told[index, event.order] = replace(told[index, event.order], attached=named)  # its program change's channel, not the prefix's
    return told


def _named_selection(after: list[Event], selections: dict[int, _Attachment]) -> _Attachment | None:
    """The program selection a program name names: the one immediately after it in its track (RP-019), its bank
    selects if any, then its program change, all on one channel; None when anything else comes first."""
    channel = None
    for event in after:
        if channel not in (None, _channel(event)):
            return None
        if event.kind == "control_change" and event.get("control") in _BANK_SELECTS:
            channel = _channel(event)
        elif event.kind == "program_change":
            return selections[event.order]
        else:
            return None
    return None


def _identities(placed: list[_Placed]) -> list[tuple[Any, ...]]:
    """Events as they are compared: whole, every value in full, with where they go and what the file attaches them to."""
    return [(p.event.kind, p.told.port, p.event.channel, p.told.attached and p.told.attached.identity, p.event.values) for p in placed]


def _described(placed: list[_Placed]) -> tuple[str, ...]:
    return tuple(describe(p.event, p.told.attached and p.told.attached.shown, p.told.port) for p in placed)


# --- order between groups ----------------------------------------------------------------------------------------

_RESETS = {tuple(data) for data in RESET_MESSAGES.values()}
_SONG_SETTINGS = {parameter.address: parameter for table in EFFECT_SETTINGS.values() for parameter in table.values()}
_PART_SETTINGS = {parameter.address: parameter for parameter in (*PART_SETTINGS.values(), RHYTHM_PART)}
_EFX = PART_SETTINGS["efx"]  # the part goes through the insertion effect, which all parts so assigned share
_PART_NIBBLE = 0x0F  # where a part's setting carries its part, in the second address byte
_MODES = {MODE_CONTROLLERS[name]: name for name in ("omni_on", "omni_off", "mono_on", "poly_on")}


@dataclass(frozen=True)
class _Exclusive:
    """A system exclusive message as this comparison reads it (``what``): a reset message ("reset"), a song effect
    setting ("song"), a GS part setting ("part", with the channel of its part, the setting and its value) or other
    bytes ("other")."""

    what: str
    channel: int | None = None
    parameter: Parameter | None = None
    value: Any = None


def _exclusive(event: Event) -> _Exclusive:
    data = tuple(event.get("data", ()))
    if data in _RESETS:
        return _Exclusive("reset")
    found = gs_data_set(data)
    if found is not None:
        (first, second, third), values = found
        song = _SONG_SETTINGS.get((first, second, third))
        if song is not None and song.value_of(values) is not None:
            return _Exclusive("song")
        part = _PART_SETTINGS.get((first, second & ~_PART_NIBBLE, third))
        if part is not None and (value := part.value_of(values)) is not None:
            return _Exclusive("part", gs_channel(second & _PART_NIBBLE), part, value)
    return _Exclusive("other")


def _held(lines: frozenset[Line], line: Line, on: bool, own: bool) -> frozenset[Line]:
    """A set of channels after a message adds ``line`` to it (``on``) or takes it out, on its own device only."""
    return lines | {line} if on else lines - {line} if own else lines


# What a channel message is to a receiver (MIDI 1.0): a channel mode message (the controllers of ``MODE_RANGE``), a
# controller (the other controllers) or another voice message (notes, programs, pressure, bend; a GS part setting too).
MODE, CONTROLLER, VOICE = "mode", "controller", "voice"
Reach = tuple[Line, str]  # what a message acts through: its channel and what it is to a receiver (``_reach``)


def _takes(receiver: tuple[Line, int | None], line: Line, kind: str) -> bool:
    """Whether a receiver the channel mode messages set (its basic channel, and the channel count of Mono On, or None
    with Omni On) takes a message (MIDI 1.0), of its own port alone: a mode message only on its basic channel; with Omni
    On, every other message on every channel; in Mono mode, every other message on the channels it plays, the count from
    its basic channel (every one from it on for 0), and a controller on its global controller channel, the one below its
    basic channel (channel 16 for channel 1)."""
    (port, basic), count = receiver
    if not _may_be(port, line.port):
        return False
    if kind == MODE:
        return line.channel == basic
    if count is None:
        return True
    end = CHANNELS if count == 0 else min(basic + count, CHANNELS)
    return basic <= line.channel < end or (kind == CONTROLLER and line.channel == (basic - 1) % CHANNELS)


@dataclass(frozen=True)
class _Evidence:
    """What a file shows of one device and port before a message is sent: whether every system exclusive message since the
    start or the last reset message is one this comparison reads (``known``), the channels whose parts go through the
    shared insertion effect (``shared``), the channels whose parts may play a drum map, with the map (``drums``: the parts
    of one map share its drum set), the channels with Omni On (``omni``) and the receivers in Mono mode, by basic channel
    and channel count (``mono``). ``drums_at_reset``: the parts playing a drum map from the start and after a reset: part
    10 of each port plays drum map 1, the value of the rhythm part setting (``RHYTHM_PART``) for map 1."""

    drums_at_reset: frozenset[tuple[Line, int]]
    drums: frozenset[tuple[Line, int]]
    known: bool = True
    shared: frozenset[Line] = frozenset()
    omni: frozenset[Line] = frozenset()
    mono: frozenset[tuple[Line, int]] = frozenset()

    def after(self, change: _Change, own: bool) -> _Evidence:
        """After a message (``_change``) sent to this device and port (``own``) or to one that may be it: only what it may
        add."""
        what, line, value = change
        if what == "reset":  # the receiver back at its basic settings; its channel modes are not shown
            if own:  # of its port: whether another port is the same receiver's is not shown
                return replace(self, known=True, shared=frozenset(one for one in self.shared if one.port != line.port),
                               drums=frozenset(drum for drum in self.drums if drum[0].port != line.port) | self.drums_at_reset)
            return replace(self, drums=self.drums | self.drums_at_reset)
        if what == "other":
            return replace(self, known=False)
        if what == "efx":
            return replace(self, shared=_held(self.shared, line, value, own))
        if what == "rhythm":  # the part plays drum map ``value``, or none for 0
            kept = {drum for drum in self.drums if drum[0] != line or not own}
            return replace(self, drums=frozenset(kept | ({(line, value)} if value else set())))
        if what in ("omni_on", "omni_off"):
            return replace(self, omni=_held(self.omni, line, what == "omni_on", own))
        kept = {mono for mono in self.mono if mono[0] != line or not own}
        return replace(self, mono=frozenset(kept | ({(line, value)} if what == "mono_on" else set())))

    def joins(self, first: Reach, second: Reach) -> bool:
        """Whether one receiver may take both messages: two parts sharing the insertion effect or one drum map, or a
        receiver the channel mode messages set, in Omni or in Mono mode (``_takes``)."""
        receivers = [*((basic, None) for basic in self.omni), *self.mono]
        maps = [{kit for line, kit in self.drums if line.may_be(one)} for one, _ in (first, second)]
        return (all(any(line.may_be(one) for line in self.shared) for one, _ in (first, second)) or not maps[0].isdisjoint(maps[1])
                or any(_takes(r, *first) and _takes(r, *second) for r in receivers))


class _Change(NamedTuple):
    """What a message may change in what its file shows (``_Evidence.after``): a reset message, other bytes, a part put
    through the shared effect or taken off it ("efx"), a part put into a drum map or out of one ("rhythm"), or a channel
    mode message that sets which channels a receiver takes (Omni On or Off, Mono On with its channel count, Poly On); the
    channel it is of (of a reset or other bytes, only the port says something), and its value."""

    what: str
    line: Line
    value: Any = None


def _change(event: Event, port: int | None) -> _Change | None:
    """What a message sent to ``port`` may change; None for one that changes nothing shown."""
    if event.kind in ("sysex", "packet"):
        if event.kind == "packet":
            return _Change("other", Line(port, 0))
        message = _exclusive(event)
        if message.what in ("reset", "other"):
            return _Change(message.what, Line(port, 0))
        if message.parameter is _EFX:
            return _Change("efx", Line(port, message.channel), bool(message.value))  # type: ignore[arg-type]
        return _Change("rhythm", Line(port, message.channel), message.value) if message.parameter is RHYTHM_PART else None  # type: ignore[arg-type]
    if event.kind == "control_change" and event.get("control") in _MODES:
        return _Change(_MODES[event.get("control")], Line(port, event.channel), event.get("value"))  # type: ignore[arg-type]
    return None


def _evidence(midi: MidiFile, told: dict[Where, _Told]) -> dict[Where, _Evidence]:
    """What the file shows before each event is sent, for the device and port it goes to (module doc). Each is a stream
    (the pattern of a format 2 file), the device its track names, or None, and the port, or None; a message to a device not
    named may reach every device of its stream, and one to a named device the unnamed one too, on any port."""

    def goes_to(event: Event) -> tuple[int | None, str | None, int | None]:
        of = told[event.track, event.order]
        return event.track if midi.format == 2 else None, of.device, of.port

    every = {goes_to(event) for event in midi.events}
    ports = {told[event.track, event.order].port for event in midi.events if _acts(event)}
    at_reset = frozenset((Line(port, DRUM_CHANNEL), 1) for port in ports)
    now = dict.fromkeys(every, _Evidence(at_reset, at_reset))
    out: dict[Where, _Evidence] = {}
    for event in sorted(midi.events, key=lambda e: (e.tick, e.track, e.order)):
        here = goes_to(event)
        out[event.track, event.order] = now[here]
        change = _change(event, here[2])
        if change is None:
            continue
        for there in every:
            if there[0] == here[0] and (there[1] == here[1] or None in (there[1], here[1])):
                now[there] = now[there].after(change, there == here)
    return out


def _acts(event: Event) -> bool:
    """A channel message or a system exclusive message: one that can act on another."""
    return _channel(event) is not None or event.kind in ("sysex", "packet")


def _reach(event: Event, port: int | None) -> Reach | None:
    """What a channel message or a GS part setting sent to ``port`` acts through: the channel, and what the message is to
    a receiver (``MODE``, ``CONTROLLER`` or ``VOICE``, as ``_takes`` reads it); None for a system exclusive message that
    can act on every channel."""
    channel = _channel(event)
    if channel is not None:
        if event.kind != "control_change":
            return Line(port, channel), VOICE
        return Line(port, channel), MODE if event.get("control") in MODE_RANGE else CONTROLLER
    if event.kind == "packet":
        return None
    message = _exclusive(event)
    return (Line(port, message.channel), VOICE) if message.what == "part" and message.channel is not None else None


def _apart(one: _Placed, other: _Placed) -> bool:
    """Whether a file shows two of its messages of different groups at one tick cannot act on each other (module doc),
    by what it shows before the later of them is sent: channels that cannot be one, and no receiver the file sets up may
    take both (``_Evidence.joins``)."""
    first, second = _reach(one.event, one.told.port), _reach(other.event, other.told.port)
    shown = max(one, other, key=lambda p: p.event.order).shown
    return (shown.known and first is not None and second is not None and not first[0].may_be(second[0])
            and not shown.joins(first, second))


def _order(place: tuple[int, int], here: dict[str, list[_Placed]], there: dict[str, list[_Placed]], kept: list[str]) -> list[Difference]:
    """The order of a track's channel and system exclusive messages at one tick, between the groups holding the same
    events in both files (``kept``): two messages of different groups come in the same order unless each file shows they
    cannot act on each other."""
    acting = [(group, i, p) for group in kept for i, p in enumerate(here[group]) if _acts(p.event)]
    crossed: set[str] = set()
    for (g1, i1, a1), (g2, i2, a2) in combinations(acting, 2):
        if g1 == g2 or {g1, g2} <= crossed:
            continue
        b1, b2 = there[g1][i1], there[g2][i2]
        if (a1.event.order < a2.event.order) != (b1.event.order < b2.event.order) and not (_apart(a1, a2) and _apart(b1, b2)):
            crossed |= {g1, g2}
    if not crossed:
        return []
    groups = sorted(crossed, key=lambda group: here[group][0].event.order)

    def shown_of(side: dict[str, list[_Placed]]) -> tuple[str, ...]:
        return _described(sorted((p for group in groups for p in side[group]), key=lambda p: p.event.order))

    return [Difference(*place, "order of " + ", ".join(groups), shown_of(here), shown_of(there))]


def _short(value: Any) -> str:
    if isinstance(value, tuple) and len(value) > 12:
        digest = hashlib.sha256(repr(value).encode()).hexdigest()[:12]
        return f"({len(value)} bytes: {', '.join(map(str, value[:8]))}, ... sha256 {digest})"
    return repr(value)
