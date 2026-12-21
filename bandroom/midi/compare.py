"""Comparing two MIDI files by what they mean, not how their bytes are laid out.

Two files mean the same when every track holds the same events, value for value, at the same ticks, in an order that
means the same. Differences that carry no meaning are ignored: how times are split into deltas, running status, a Note
On with velocity 0 written for a Note Off, and the order at one tick of events the file shows cannot act on each other.

What the file attaches an event to is compared as part of it, at the event (``_attached``): a program name (FF 08)
names the program selection immediately after it in its track, its bank selects if any and its program change on one
channel (RP-019; anything else in between, and it names none), the selection known by its place (the channel, the tick
and which of that channel's program changes at the tick it is); a channel
prefix (FF 20) gives the other meta and system exclusive events after it in its track its channel, until a channel
message or another prefix comes. So a name, a prefix or a channel message moved across another is a difference where
the attachment changes. A difference shows the attachment by its place and what it selects. The prefix itself is a
meta event.

Events at one tick of a track are compared in the order written within each group (``group_of``):
- all messages of one channel (a bank select, then the program it picks; a program, then the notes that use it; a
  reset, then new controller values; the pedal, then the note offs it holds),
- all system exclusive messages of a track (a type resets the settings sent before it),
- each kind of meta event of a track.

Between groups that hold the same events in both files, even beside groups that changed, the order of a track's channel
messages and system exclusive messages at one tick is compared too, unless each file shows the two cannot act on each
other (``_apart``), by what it shows before the later of the two is sent (``_Evidence``): so a message that changes
what is shown counts on the side of it each file puts the other message. Messages are sent as the file is played
(``_evidence``): in a format 0 or 1 file the tracks together, by tick, then track, then place in the track; in a format
2 file each track is a pattern of its own, from its own start. Each goes to the device its track names before it (FF 09
device name, RP-019) or, with no name, to a device that may be any of them.

A file shows two messages cannot act on each other only while, for their device, every system exclusive message since
the start or the last reset message (``RESET_MESSAGES``) sent to it is one this comparison reads (a reset message, a
song effect setting of ``effects.SETTINGS`` or a GS part setting of ``PART_SETTINGS`` and the rhythm part, each exactly
as Bandroom writes it). Then each part plays its own channel (``gs_channel``): messages of two channels, or a part
setting and the messages of another channel, do not act on each other, unless one receiver may take both messages
(``_Evidence.joins``), judged by each message's channel and what it is to a receiver (``_reach``: a channel mode message
of ``MODE_RANGE``, another controller, or another voice message): both channels' parts go through the shared insertion
effect (``efx``), where a controller of one channel can change what the other plays; both channels' parts play one
drum map (the rhythm part setting: part 10 plays map 1 from the start and after a reset, another part as the setting
gives it), whose drum set either part's program selects; or a receiver the channel mode
messages (``MODE_CONTROLLERS``) set takes both (``_takes``). A receiver takes mode messages on its basic channel only,
the channel its mode messages came on. With Omni On, until Omni Off on its channel, it takes every other message on
every channel; with Mono On (MIDI 1.0 Mode 4), until Poly On on its channel, every other message on the number of
channels the message gives from its own (0: every channel from it on) and controllers on its global controller
channel, the one below its own (16 below 1). Any other system exclusive message (of another device, or at another address, such as a part's receive channel) can change which part plays which channel or what the channels
share, so from it on until a reset every such order is compared. What a message may add (other bytes, a part put
through the effect or into a drum map, Omni On, Mono On) counts for every device it may reach; what takes evidence back
(a reset, a part taken off the effect or out of a drum map, Omni Off, Poly On, Mono On replacing an earlier one) only
for its own device, and a reset leaves the channel modes as they were. A reset message or a song effect setting is compared in order with every channel
message beside it. Meta events act on no message here.

This says what differs in the file, not how a synthesizer sounds it: an order reported as different can sound the same
on a particular synthesizer. The synthesizer engine alone decides what a receiver holds and plays.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Any

from bandroom.export.effects import SETTINGS as EFFECT_SETTINGS
from bandroom.export.system_exclusive import PART_SETTINGS, RESET_MESSAGES, RHYTHM_PART, Parameter, gs_channel, gs_data_set
from bandroom.midi.numbers import BANK_SELECT, BANK_SELECT_LSB, CHANNELS, DRUM_CHANNEL, MODE_CONTROLLERS, MODE_RANGE
from bandroom.midi.read import Event, MidiFile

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


def group_of(event: Event) -> str:
    """The events whose order at one tick matters to each other share a group."""
    channel = _channel(event)
    if channel is not None:
        return f"channel {channel + 1}"
    if event.kind == "sysex":
        return SYSTEM_EXCLUSIVE
    return event.kind


def describe(event: Event, attached: str | None = None) -> str:
    """An event as a difference shows it: with its channel, or what the file attaches it to (``attached``, as shown),
    and a long value shortened. What is compared is the whole event."""
    values = ", ".join(f"{name}={_short(value)}" for name, value in event.values)
    shown = f"{event.kind}({values})" if values else event.kind
    if event.channel is not None:  # a channel message, or a prefix naming its channel
        return f"{shown} on channel {event.channel + 1}"
    return shown if attached is None else f"{shown} {attached}"


def compare(left: MidiFile, right: MidiFile) -> list[Difference]:
    """Every position where the two files mean something different, in time order. Empty when they mean the same."""
    out: list[Difference] = []
    if left.format != right.format or left.ticks_per_beat != right.ticks_per_beat or left.track_count != right.track_count:
        head = lambda f: (f"format {f.format}", f"ticks_per_beat {f.ticks_per_beat}", f"tracks {f.track_count}")  # noqa: E731
        out.append(Difference(-1, 0, "header", head(left), head(right)))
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
class _Placed:
    """An event as it is compared: with what the file attaches it to (``attached``), and what its file shows before it
    is sent (``shown``, ``_evidence``)."""

    event: Event
    attached: _Attachment | None
    shown: _Evidence


def _placed(midi: MidiFile) -> dict[tuple[int, int], dict[str, list[_Placed]]]:
    """Each track's events at each tick (track, tick), by group, each group in the order written."""
    attached, devices = _attached(midi)
    shown = _evidence(midi, devices)
    out: dict[tuple[int, int], dict[str, list[_Placed]]] = defaultdict(lambda: defaultdict(list))
    for event in sorted(midi.events, key=lambda e: (e.track, e.order)):
        where = event.track, event.order
        out[event.track, event.tick][group_of(event)].append(_Placed(event, attached[where], shown[where]))
    return out


_BANK_SELECTS = {BANK_SELECT: "bank select", BANK_SELECT_LSB: "bank select LSB"}


def _attached(midi: MidiFile) -> tuple[dict[Where, _Attachment | None], dict[Where, str | None]]:
    """What each event's track attaches it to (module doc): the program selection a program name names, or the channel
    a prefix gives a meta or system exclusive event; and the device named before it."""
    attached: dict[Where, _Attachment | None] = {}
    devices: dict[Where, str | None] = {}
    for index in range(midi.track_count):
        track = sorted(midi.track(index), key=lambda e: e.order)
        prefix = device = None
        banks: dict[int, dict[int, int]] = defaultdict(dict)  # each channel's bank selects in force
        counted: dict[tuple[int, int], int] = defaultdict(int)  # each channel's program changes so far at a tick
        selections: dict[int, _Attachment] = {}  # the selection each program change makes, by its place in the track
        for event in track:
            devices[index, event.order] = device
            attached[index, event.order] = None
            channel = _channel(event)
            if event.kind == DEVICE_NAME:
                device = event.get("name")
            if event.kind == CHANNEL_PREFIX:
                prefix = event.channel
            elif channel is not None:
                prefix = None
            elif prefix is not None:
                attached[index, event.order] = _Attachment(("prefix", prefix), f"under prefix channel {prefix + 1}")
            if event.kind == "control_change" and event.get("control") in _BANK_SELECTS:
                banks[channel][event.get("control")] = event.get("value")
            elif event.kind == "program_change":
                counted[channel, event.tick] += 1
                nth = counted[channel, event.tick]
                facts = [f"{_BANK_SELECTS[control]} {value}" for control, value in sorted(banks[channel].items())]
                facts.append(f"program {event.get('program')}")
                selections[event.order] = _Attachment(
                    ("program", channel, event.tick, nth),
                    f"naming program change {nth} of channel {channel + 1} at tick {event.tick}: {', '.join(facts)}",
                )
        for place, event in enumerate(track):
            if event.kind == PROGRAM_NAMING and (named := _named_selection(track[place + 1:], selections)) is not None:
                attached[index, event.order] = named  # its program change's channel, not the prefix's
    return attached, devices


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
    """Events as they are compared: whole, every value in full, with what the file attaches them to."""
    return [(p.event.kind, p.event.channel, p.attached and p.attached.identity, p.event.values) for p in placed]


def _described(placed: list[_Placed]) -> tuple[str, ...]:
    return tuple(describe(p.event, p.attached and p.attached.shown) for p in placed)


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


def _held(channels: frozenset[int], channel: int, on: bool, own: bool) -> frozenset[int]:
    """A set of channels after a message adds ``channel`` to it (``on``) or takes it out, on its own device only."""
    return channels | {channel} if on else channels - {channel} if own else channels


# What a channel message is to a receiver (MIDI 1.0): a channel mode message (the controllers of ``MODE_RANGE``), a
# controller (the other controllers) or another voice message (notes, programs, pressure, bend; a GS part setting too).
MODE, CONTROLLER, VOICE = "mode", "controller", "voice"
Reach = tuple[int, str]  # what a message acts through: its channel and what it is to a receiver (``_reach``)


def _takes(receiver: tuple[int, int | None], channel: int, kind: str) -> bool:
    """Whether a receiver the channel mode messages set (its basic channel, and the channel count of Mono On, or None
    with Omni On) takes a message (MIDI 1.0): a mode message only on its basic channel; with Omni On, every other message
    on every channel; in Mono mode, every other message on the channels it plays, the count from its basic channel (every
    one from it on for 0), and a controller on its global controller channel, the one below its basic channel (channel 16
    for channel 1)."""
    basic, count = receiver
    if kind == MODE:
        return channel == basic
    if count is None:
        return True
    end = CHANNELS if count == 0 else min(basic + count, CHANNELS)
    return basic <= channel < end or (kind == CONTROLLER and channel == (basic - 1) % CHANNELS)


# The parts playing a drum map from the start and after a reset, as (channel, map): part 10 plays drum map 1, the value
# of the rhythm part setting (``RHYTHM_PART``) for map 1.
_DRUM_MAPS_AT_RESET = frozenset({(DRUM_CHANNEL, 1)})


@dataclass(frozen=True)
class _Evidence:
    """What a file shows of one device before a message is sent: whether every system exclusive message since the start
    or the last reset message is one this comparison reads (``known``), the channels whose parts go through the shared
    insertion effect (``shared``), the channels whose parts may play a drum map, with the map (``drums``: the parts of
    one map share its drum set), the channels with Omni On (``omni``) and the receivers in Mono mode, by basic channel
    and channel count (``mono``)."""

    known: bool = True
    shared: frozenset[int] = frozenset()
    drums: frozenset[tuple[int, int]] = _DRUM_MAPS_AT_RESET
    omni: frozenset[int] = frozenset()
    mono: frozenset[tuple[int, int]] = frozenset()

    def after(self, change: tuple[str, Any, Any], own: bool) -> _Evidence:
        """After a message (``_change``) sent to this device (``own``) or to one that may be it: only what it may add."""
        what, channel, value = change
        if what == "reset":  # the receiver back at its basic settings; its channel modes are not shown
            if own:
                return replace(self, known=True, shared=frozenset(), drums=_DRUM_MAPS_AT_RESET)
            return replace(self, drums=self.drums | _DRUM_MAPS_AT_RESET)
        if what == "other":
            return replace(self, known=False)
        if what == "efx":
            return replace(self, shared=_held(self.shared, channel, value, own))
        if what == "rhythm":  # the part plays drum map ``value``, or none for 0
            kept = {drum for drum in self.drums if drum[0] != channel or not own}
            return replace(self, drums=frozenset(kept | ({(channel, value)} if value else set())))
        if what in ("omni_on", "omni_off"):
            return replace(self, omni=_held(self.omni, channel, what == "omni_on", own))
        kept = {mono for mono in self.mono if mono[0] != channel or not own}
        return replace(self, mono=frozenset(kept | ({(channel, value)} if what == "mono_on" else set())))

    def joins(self, first: Reach, second: Reach) -> bool:
        """Whether one receiver may take both messages: two parts sharing the insertion effect or one drum map, or a
        receiver the channel mode messages set, in Omni or in Mono mode (``_takes``)."""
        receivers = [*((basic, None) for basic in self.omni), *self.mono]
        one_map = any((first[0], kit) in self.drums and (second[0], kit) in self.drums for _, kit in self.drums)
        return ({first[0], second[0]} <= self.shared or one_map
                or any(_takes(r, *first) and _takes(r, *second) for r in receivers))


def _change(event: Event) -> tuple[str, Any, Any] | None:
    """What a message may change in what its file shows (``_Evidence.after``): a reset message, other bytes, a part put
    through the shared effect or taken off it ("efx"), a part put into a drum map or out of one ("rhythm"), or a channel
    mode message that sets which channels a receiver takes (Omni On or Off, Mono On with its channel count, Poly On);
    None for anything else."""
    if event.kind == "sysex":
        message = _exclusive(event)
        if message.what in ("reset", "other"):
            return message.what, None, None
        if message.parameter is _EFX:
            return "efx", message.channel, bool(message.value)
        return ("rhythm", message.channel, message.value) if message.parameter is RHYTHM_PART else None
    if event.kind == "control_change" and event.get("control") in _MODES:
        return _MODES[event.get("control")], event.channel, event.get("value")
    return None


def _evidence(midi: MidiFile, devices: dict[Where, str | None]) -> dict[Where, _Evidence]:
    """What the file shows before each event is sent, for the device it goes to (module doc). Each device is a stream
    (the pattern of a format 2 file) and the device its track names, or None; a message to None may reach every device
    of its stream, and one to a named device the unnamed one too."""

    def device_of(event: Event) -> tuple[int | None, str | None]:
        return event.track if midi.format == 2 else None, devices[event.track, event.order]

    every = {device_of(event) for event in midi.events}
    now = dict.fromkeys(every, _Evidence())
    out: dict[Where, _Evidence] = {}
    for event in sorted(midi.events, key=lambda e: (e.tick, e.track, e.order)):
        here = device_of(event)
        out[event.track, event.order] = now[here]
        change = _change(event)
        if change is None:
            continue
        for there in every:
            if there == here or (there[0] == here[0] and None in (there[1], here[1])):
                now[there] = now[there].after(change, there == here)
    return out


def _acts(event: Event) -> bool:
    """A channel message or a system exclusive message: one that can act on another."""
    return _channel(event) is not None or event.kind == "sysex"


def _reach(event: Event) -> Reach | None:
    """What a channel message or a GS part setting acts through: the channel, and what the message is to a receiver
    (``MODE``, ``CONTROLLER`` or ``VOICE``, as ``_takes`` reads it); None for a system exclusive message that can act on
    every channel."""
    channel = _channel(event)
    if channel is not None:
        if event.kind != "control_change":
            return channel, VOICE
        return channel, MODE if event.get("control") in MODE_RANGE else CONTROLLER
    message = _exclusive(event)
    return (message.channel, VOICE) if message.what == "part" and message.channel is not None else None


def _apart(one: _Placed, other: _Placed) -> bool:
    """Whether a file shows two of its messages of different groups at one tick cannot act on each other (module doc),
    by what it shows before the later of them is sent: different channels, and no receiver the file sets up may take
    both (``_Evidence.joins``)."""
    first, second = _reach(one.event), _reach(other.event)
    shown = max(one, other, key=lambda p: p.event.order).shown
    return (shown.known and first is not None and second is not None and first[0] != second[0]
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
