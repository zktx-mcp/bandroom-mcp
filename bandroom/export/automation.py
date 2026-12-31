"""What the song's tracks send, in the one order it is sent (``song_events``).

One place works this out, so the MIDI file, the studio and every read agree. Everything a track sends is put in order
first: its names, its mix and settings at the start, its instrument selections, its entries placed in the sections, its
curves and its notes, each to the port and channel it goes to (``core.destinations``). Then the whole song is walked once,
tick by tick, the conductor and the tracks in file order at each, and what a message means where it goes out is read from
what went to its channel before it, whichever track sent it: the bend range a bend is carried in, whether the part's own
pan still holds, what an entry of {} has to take back.

Within a track the order at one tick is: the track's names; the values its curves reach at a section's end, which belong
to the section before; then everything else by its ``tick_order`` (``TICK_ORDER`` where none is written) and, at one
``tick_order``, by kind (``META`` ... ``ON``) and place within it.

Nothing is sent that is not written, but what a track that selects its instrument at its start gives its channel with it:
the kind of part the instrument needs and its mix. A value holds until something sets it again: the end of a section, a
rest or the start of another returns none. A bend is the one thing sent again: it is written in semitones, so where the
bend range of its channel changes while it stands, it goes out in the new range, from the track that changed it
(``_Walk.carry``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import mido

from bandroom.core.destinations import Destination, routed, sent_to, setup_destinations
from bandroom.core.layout import Layout, curve_events
from bandroom.core.placed import PlacedNote
from bandroom.core.state import INSTRUMENT_AT_START, body_drums
from bandroom.dsl.automation import CURVE_KINDS, DEFAULT_BEND_RANGE, FILL, bend_range_of, bend_value
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_BEND, KEY_PRESSURE, PRESSURE
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import TICK_ORDER
from bandroom.export.exclusive_entries import OCTAVE_TUNING, entry_messages, octave_tuning_message
from bandroom.export.messages import (
    KeyBendCall, Patch, SettingsCall, channel_message, controller_message, file_message, midi_instrument_name, mode_message, nrpn_messages,
    program_messages, settings_messages, text_meta,
)
from bandroom.export.mix import sends_default_mix, start_levels
from bandroom.export.synthesizer import PART_SYNTHESIZER
from bandroom.export.system_exclusive import GM, GS, XG, chosen_drum_part, drum_part_messages, reset_system
from bandroom.midi.numbers import (
    CENTS_PER_SEMITONE, DATA_DECREMENT, DATA_ENTRY, DATA_ENTRY_LSB, DATA_INCREMENT, MODE_CONTROLLERS, NRPN, NULL_PARAMETER, PAN, RPN, RPN_BEND_RANGE, join_14_bit,
    split_14_bit, whole_cents,
)

# The parts of one tick of a track, in order (see the module's text). ``AFTER`` holds what a change of the bend range
# leaves to send once the track's own messages of the tick are out.
OPENING, ENDS, PLACED, AFTER = range(4)

# The kinds of what is sent, in the order they go out where nothing else decides: names and texts; sequencer-specific
# events; system exclusive (a reset before what it would undo); the song's effects; the track's mix, before the settings
# that may give its part another pan; what makes a part the drum part, or the instrument's, the track plays as (it sets the
# part's bank and program to its own, so it goes before the selection); instrument selections; single keys of the kit
# selected (a selection sets them to the kit's own); channel mode messages (a reset of all controllers before what it would
# undo); a track's settings; single channel messages; curves; note ends; lyrics; note starts. What one entry sends stays
# together, at the earliest of these it has something in.
(META, SEQUENCER_SPECIFIC, EXCLUSIVE, EFFECT, MIX, DRUM_PART, PROGRAM, DRUM_KEY, MODE, SETTINGS, CHANNEL, CURVE, OFF, LYRIC, ON) = range(15)

Key = tuple[int, int, int, int, Any]  # (tick, part of the tick, tick_order, kind, place within the kind)

MIX_SOURCE = ("mix",)  # where a level of the track's mix comes from (``Sent.source``): it moves with the mix and nothing else
# Where a bend comes from that a track sends again for the range it changed, when the bend is another track's: ("carried",
# that track's id, the bend's own source). Sent again by its own track, it keeps its own.
CARRIED = "carried"
# Where what is written in no list and no clip comes from: ("setting", what sets it), the song's or the track's own.
SETTING = "setting"


def order_key(tick: int, kind: int, place: Any, *, order: int = TICK_ORDER, part: int = PLACED) -> Key:
    """Where something goes in a track's order."""
    return (tick, part, order, kind, place)


@dataclass(frozen=True)
class InstrumentUse:
    """One instrument use the song sends, decided once and carried by the messages that make it (its bank select and
    program change, ``smf.Scheduled.use``): the track by its id, which of the track's uses it is (None for the track's own
    instrument, which goes to each channel it sets up, else the index of the change in its ``instrument_changes``), the
    library instrument it names as the track holds it (``id@version``), and the soundfont that instrument names ("" for the
    default one)."""

    track: int
    change: int | None
    instrument: str
    soundfont: str


class Sent(NamedTuple):
    """Something a track sends, in its place (``Key``): a message of the file, or what only the engine takes
    (``messages.in_file``); the instrument use it makes, if it does; where it comes from: ``MIX_SOURCE`` for a level
    of the track's mix, ("note", section id, the note's index in its clip), ("curve", section id, the curve's kind and
    number, its place in the clip, the value's ``Laid``), another track's bend (``CARRIED``), the list an entry is placed
    in and its index there, where a tempo or key is written (``tempo.Written``), a section's marker ("section", its id), or
    a setting (``SETTING``), None for the end of a track; and the port it goes to, None for what
    goes to none (a text)."""

    key: Key
    message: Any
    use: InstrumentUse | None = None
    source: tuple[Any, ...] | None = None
    port: int | None = None
    file_track: int | None = None  # placement of a song mark originating outside the first track

    @property
    def tick(self) -> int:
        return self.key[0]


class Beyond(NamedTuple):
    """A written bend wider than the bend range in force on its channel where it plays: its tick, the bend and the range in
    semitones, its source (``Sent.source``), where it goes, and whether a track gives that range (``given``) or it is the
    synthesizer's own, which a reset message left or nothing changed. The channel carries the whole of the range there."""

    tick: int
    semitones: float
    bend_range: int | float
    source: tuple[Any, ...]
    to: Destination
    given: bool


@dataclass
class Walked:
    """What a track sends, in order; its bends wider than the range they play in, whichever track set it; and the ticks
    where it sends a data increment or decrement for a bend range, which a device may act on and Bandroom's synthesizer
    does not: the range bends are written for stays the one last entered."""

    rows: list[Sent] = field(default_factory=list)
    beyond: list[Beyond] = field(default_factory=list)
    stepped: list[int] = field(default_factory=list)


def played_entries(layout: Layout, entries: list[dict[str, Any]] | None, *, closing: bool = False) -> Iterator[tuple[int, int, dict[str, Any]]]:
    """The entries of a placed list that the song plays, as (index in the list, song tick, entry), in list order; one
    whose place is not in the song now is kept but not sent."""
    for n, entry in enumerate(entries or []):
        if (at := layout.played_tick(entry, closing=closing)) is not None:
            yield n, at, entry


def exclusive_key(at: int, n: int, entry: dict[str, Any]) -> Key:
    """Where an entry of ``system_exclusive`` goes in its sender's order, the song's or a track's: any but a track's
    ``settings``, whose place depends on what they set (``_track_items``)."""
    return order_key(at, DRUM_KEY if "drum_keys" in entry else EXCLUSIVE, n, order=entry.get("tick_order", TICK_ORDER))


def prefix_rows(layout: Layout, owner: dict[str, Any], own: int) -> list[Sent]:
    """The channel prefixes (FF 20) the song or a track places: each says which channel the texts and other channel-less
    events after it are about, so it goes before the texts of its place. The channel is of the port the entry names, or of
    ``own``, the owner's."""
    return [Sent(order_key(at, META, (-1, n), order=entry.get("tick_order", TICK_ORDER)), mido.MetaMessage("channel_prefix", channel=entry["channel"] - 1),
                 None, ("channel_prefixes", n), entry.get("port", own)) for n, at, entry in played_entries(layout, owner.get("channel_prefixes"))]


def file_number(track: dict[str, Any]) -> int:
    """Tracks sharing an imported MTrk stay together. New tracks follow in creation order."""
    return track["file_track"] if "file_track" in track else track["id"] if track else 0


def file_key(number: int, key: Key):
    return key[0], number, *key[1:4]


def file_order(senders: Iterable[tuple[Any, Iterable[Any]]], tick: Callable[[Any], int]) -> list[tuple[Any, Any]]:
    """What the tracks of the file send, in the one order it is sent in: by tick, at one tick the conductor and the tracks
    in file order, each in its own order. ``senders``: who sends, in file order, with what, in its own order; ``tick``:
    the tick something of it is sent at. The song is walked in this order (``song_events``) and sent in it
    (``smf.export_bytes``)."""
    return sorted(((who, one) for who, sent in senders for one in sent), key=lambda found: tick(found[1]))  # which keeps the order given


def _song_resets(layout: Layout, song: dict[str, Any]) -> list[tuple[Key, str]]:
    """Every reset message the song places itself, told by the bytes that go out, whether an entry names one or gives its
    bytes, in the order they are sent, with the system each puts the synthesizer in."""
    entries = sorted((exclusive_key(at, n, entry), entry) for n, at, entry in played_entries(layout, song.get("system_exclusive")) if "message" in entry or "data" in entry)
    return [(key, system) for key, entry in entries for data in entry_messages(entry, {}) if (system := reset_system(data)) is not None]


def _gives_pan(settings: dict[str, Any]) -> bool:
    return any("pan" in settings.get(system, {}) for system in (GS, XG))


@dataclass
class _Sender:
    """A track as the song is walked: the track, whether its instrument is a drum kit, the levels it sends at its start,
    and what it has sent."""

    track: dict[str, Any]
    drums: bool
    mix: dict[int, int]
    walked: Walked = field(default_factory=Walked)


class _Bend(NamedTuple):
    """A bend that stands: in semitones, with its source and the track that wrote it (None: none was written)."""

    semitones: float = 0
    source: tuple[Any, ...] = ()
    writer: _Sender | None = None


@dataclass
class _Channel:
    """A channel as the song is walked: what was sent to it, by any track, that later messages depend on."""

    to: Destination
    system: str = GS
    cents: int = DEFAULT_BEND_RANGE * CENTS_PER_SEMITONE  # the bend range in force
    carried: int = DEFAULT_BEND_RANGE * CENTS_PER_SEMITONE  # the one the bends that stand were last sent in
    given: bool = False  # whether a track gives the bend range (``Beyond.given``)
    registered: list[int] = field(default_factory=lambda: list(NULL_PARAMETER))  # the registered parameter's number, MSB and LSB
    selects: bool = True  # whether data entry reaches it, not a non-registered one
    data: int = 0  # the data entered since a parameter was selected, in 14 bits
    # the settings a track has a value of without setting one that an entry gave and nothing took over since
    standing: dict[str, Any] = field(default_factory=dict)
    part_pan: bool = False  # whether a pan given to the part (``gs.pan``, ``xg.pan``) still holds
    bend: _Bend = _Bend()  # the channel's bend that stands
    wheel: int | None = None  # the bend as last sent, since the last reset
    keys: dict[int, _Bend] = field(default_factory=dict)  # each key's own bend that stands

    @property
    def number(self) -> int:
        return self.to.channel

    @property
    def bend_range(self) -> int | float:
        whole, cents = divmod(self.cents, CENTS_PER_SEMITONE)
        return self.cents / CENTS_PER_SEMITONE if cents else whole

    def no_bend(self) -> None:
        self.bend, self.wheel, self.carried = _Bend(), None, self.cents
        self.keys.clear()

    def reset(self, system: str) -> None:
        """The channel at what a system starts with, but the synthesizer's own settings, which no message resets."""
        self.system, self.cents, self.given, self.part_pan = system, DEFAULT_BEND_RANGE * CENTS_PER_SEMITONE, False, False
        self.registered[:] = NULL_PARAMETER
        self.standing = {name: value for name, value in self.standing.items() if name == "synthesizer"}
        self.no_bend()


class _Walk:
    """The song's channels as the order is walked. ``send`` reads each message as its channel would, whoever wrote it: a
    bend range set by a track's settings and one set by the messages of ``channel_messages``, its own or another track's,
    are one thing. What a track sends stays among its own events, whichever track's bend it carries."""

    def __init__(self) -> None:
        self.channels: dict[Destination, _Channel] = {}
        self.system = GS  # what the last reset message put the synthesizer in
        self.key: Key = (0, OPENING, 0, 0, 0)  # the place of what is being sent
        self.sender: _Sender = None  # type: ignore[assignment]  # the track that sends it
        self._ranged: dict[Destination, _Channel] = {}  # the channels whose range the track changed at this tick

    def _on(self, to: Destination) -> _Channel:
        if to not in self.channels:
            self.channels[to] = _Channel(to, self.system)
        return self.channels[to]

    def send(self, message: Any, source: tuple[Any, ...] | None = None, use: InstrumentUse | None = None, port: int | None = None) -> None:
        """Something that goes to no one channel: a text, or system exclusive to a port."""
        self.sender.walked.rows.append(Sent(self.key, message, use, source, port))
        if getattr(message, "type", None) == "sysex" and (system := reset_system(message.data)) is not None:
            self.reset(system)

    def _to(self, on: _Channel, messages: Iterable[Any], source: tuple[Any, ...] | None = None, use: InstrumentUse | None = None) -> None:
        """What goes to one channel, and what it leaves there."""
        for message in messages:
            self.send(message, source, use, port=on.to.port)
            kind = getattr(message, "type", None)
            if kind == "control_change":
                self._control(on, message.control, message.value)
            elif kind == "pitchwheel":  # it ends every key's own
                on.wheel, on.carried = message.pitch, on.cents
                on.keys.clear()

    def _control(self, on: _Channel, number: int, value: int) -> None:
        if number in RPN:
            on.registered[RPN.index(number)] = value
            on.selects, on.data = True, 0
        elif number in NRPN:
            on.selects, on.data = False, 0
        elif number in (DATA_ENTRY, DATA_ENTRY_LSB):  # an MSB sets its LSB to 0 (MIDI 1.0); Bandroom's synthesizer keeps the last one, as the guide tells
            on.data = join_14_bit(value, 0) if number == DATA_ENTRY else join_14_bit(split_14_bit(on.data)[0], value)
            if on.selects and join_14_bit(*on.registered) == RPN_BEND_RANGE:
                semitones, cents = split_14_bit(on.data)
                on.cents, on.given = semitones * CENTS_PER_SEMITONE + cents, True
                self._ranged[on.to] = on
        elif number in (DATA_INCREMENT, DATA_DECREMENT):
            if on.selects and join_14_bit(*on.registered) == RPN_BEND_RANGE:
                self.sender.walked.stepped.append(self.key[0])
        elif number == PAN:  # the part's pan and its channel's are one thing: the later holds
            on.part_pan = False
        elif number == MODE_CONTROLLERS["reset_all_controllers"]:  # it leaves the parameters' values (RP-015)
            on.registered[:] = NULL_PARAMETER
            on.no_bend()

    def reset(self, system: str) -> None:
        """A reset message: the whole synthesizer, every channel of every port."""
        self.system = system
        for on in self.channels.values():
            on.reset(system)

    def close(self) -> None:
        """The end of what a track sends at a tick."""
        if self._ranged:
            self.key = (self.key[0], AFTER, 0, 0, 0)
            for on in self._ranged.values():
                self.carry(on)
            self._ranged.clear()

    def carry(self, on: _Channel, but: int | None = None) -> None:
        """The bends that stand on a channel, sent again where its bend range changed under them, or their pitch would
        move: the channel's, then every key's own, which the channel's ends. ``but``: a key about to be bent anew."""
        if on.cents == on.carried:
            return
        standing, keys = on.bend, dict(on.keys)
        on.carried = on.cents
        if standing.semitones:
            self._bend(on, None, standing)
        for key, bend in keys.items():
            if (bend.semitones or standing.semitones) and key != but:
                self._bend(on, key, bend)

    def _bend(self, on: _Channel, key: int | None, bend: _Bend) -> None:
        value = bend_value(bend.semitones, on.bend_range)
        writer = bend.writer or self.sender
        source = bend.source if writer is self.sender else (CARRIED, writer.track["id"], bend.source)
        if key is None:
            self._to(on, [mido.Message("pitchwheel", channel=on.number, pitch=value)], source)
            on.bend = bend
        else:
            self._to(on, [KeyBendCall(on.number, key, value)], source)
            on.keys[key] = bend
        if abs(bend.semitones) > on.bend_range:
            writer.walked.beyond.append(Beyond(self.key[0], bend.semitones, on.bend_range, bend.source, on.to, on.given))

    # what stands in the order, each sent by one of these

    def levels(self, to: Destination, levels: list[tuple[int, int]]) -> None:
        on = self._on(to)
        self._to(on, [controller_message(on.number, number, level) for number, level in levels], MIX_SOURCE)

    def drum_part(self, to: Destination, messages: list[list[int]]) -> None:
        self._to(self._on(to), [mido.Message("sysex", data=data) for data in messages], (SETTING, "drum part"))

    def select(self, to: Destination, use: InstrumentUse, body: dict[str, Any], names: dict[str, Any], patch: Patch) -> None:
        """An instrument selection with the names that go with it, right before it (RP-019): ``names`` holds them as the
        track or the change has them, "" for none."""
        on, source = self._on(to), (SETTING, "instrument") if use.change is None else ("instrument_changes", use.change)
        if name := names.get("midi_instrument_name", midi_instrument_name(body)):
            self._to(on, [text_meta("instrument_name", name)], source)
        if "program_name" in names:
            self._to(on, [text_meta("program_name", names["program_name"])], source)
        self._to(on, program_messages(on.number, patch), source, use)

    def open_settings(self, to: Destination) -> None:
        """The track's own settings at its start."""
        on, own = self._on(to), self.sender.track
        self._to(on, settings_messages(on.number, own), (SETTING, "channel settings"))
        on.given = True  # by the track, or as what every channel has where the track says nothing else
        on.part_pan = on.part_pan or _gives_pan(own) and on.system != GM

    def exclusive(self, port: int, n: int, entry: dict[str, Any]) -> None:
        """What an entry of ``system_exclusive`` other than ``settings`` sends to a port. The effects, which can name a
        track, are the song's alone (``TRACK_ENTRIES``)."""
        for data in entry_messages(entry, {}):
            self.send(mido.Message("sysex", data=data), ("system_exclusive", n), port=port)

    def settings(self, to: Destination, n: int, given: dict[str, Any], selected: bool) -> None:
        """The ``settings`` of an entry of ``system_exclusive``: they send what they give and nothing the entry does not
        name; empty, they send the track's own again. A drum part message can select another sound of the part
        (``chosen_drum_part``), so besides one the entry gives there is only the track's own, where an instrument is
        selected after it (``selected``: whether that is so at the entry's place)."""
        on, source = self._on(to), ("system_exclusive", n)
        if not given:
            self._own_again(on, source, drum_part_messages(on.number, self.sender.track, drums=self.sender.drums) if selected else [])
            return
        self._to(on, [mido.Message("sysex", data=data) for data in chosen_drum_part(on.number, given)], source)
        self._to(on, settings_messages(on.number, given), source)
        if on.system != GM:  # which takes no part setting
            if "scale_tuning" in given.get(GS, {}):  # written where the octave's tuning is
                on.standing.pop(OCTAVE_TUNING, None)
            on.part_pan = on.part_pan or _gives_pan(given)
        if OCTAVE_TUNING in given:
            self._to(on, [mido.Message("sysex", data=octave_tuning_message(on.number, given[OCTAVE_TUNING]))], source)
            on.standing[OCTAVE_TUNING] = given[OCTAVE_TUNING]
        if "synthesizer" in given:
            self._to(on, [SettingsCall(on.number, given["synthesizer"])], source)
            on.standing["synthesizer"] = {**on.standing.get("synthesizer", {}), **given["synthesizer"]}

    def _own_again(self, on: _Channel, source: tuple[Any, ...], drum_part: list[list[int]]) -> None:
        """A channel back at the track's own settings: what the track itself sets, and what it has a value of without
        setting one, where something else stands: the bend range, the octave in tune, the pan the track starts with while a
        pan given to the part holds, and the synthesizer's own settings."""
        own = self.sender.track
        if on.part_pan and not _gives_pan(own) and PAN in self.sender.mix:
            self._to(on, [controller_message(on.number, PAN, self.sender.mix[PAN])], MIX_SOURCE)
        self._to(on, [mido.Message("sysex", data=data) for data in drum_part], source)
        self._to(on, settings_messages(on.number, own, ranged=on.cents != whole_cents(bend_range_of(own)), in_tune=OCTAVE_TUNING in on.standing), source)
        if changed := on.standing.get("synthesizer"):
            set_ = own.get("synthesizer", {})
            self._to(on, [SettingsCall(on.number, {name: set_.get(name, PART_SYNTHESIZER[name].default) for name in changed})], source)
        on.standing, on.given = {}, True
        on.part_pan = _gives_pan(own) and on.system != GM

    def mode(self, to: Destination, n: int, entry: dict[str, Any]) -> None:
        on = self._on(to)
        self._to(on, [mode_message(on.number, entry)], ("mode_messages", n))

    def channel_entry(self, to: Destination, n: int, entry: dict[str, Any]) -> None:
        """The one message an entry of ``channel_messages`` sends, after the program name that goes with it. A bend among
        them is the wheel's own value: it is in no semitones, so no range carries it again."""
        on, source = self._on(to), ("channel_messages", n)
        if "program_name" in entry:
            self._to(on, [text_meta("program_name", entry["program_name"])], source)
        self._to(on, [channel_message(on.number, entry)], source)
        if "pitch_bend" in entry:
            on.bend = _Bend()

    def curve(self, to: Destination, kind: str, number: int | None, value: Any, source: tuple[Any, ...]) -> None:
        """A value of a clip's curve."""
        on, laid = self._on(to), source[-1]
        if kind == CONTROLLER:
            self._to(on, [controller_message(on.number, number, value)], source)  # type: ignore[arg-type]
        elif kind == BEND:
            bend = _Bend(value, source, self.sender)
            if laid.by == FILL and on.cents == on.carried and bend_value(value, on.bend_range) == on.wheel:
                on.bend = bend  # a filled step that moves nothing
            else:
                self._bend(on, None, bend)
        elif kind == KEY_BEND:
            self.carry(on, but=number)
            self._bend(on, number, _Bend(value, source, self.sender))
        elif kind == PRESSURE:
            self._to(on, [mido.Message("aftertouch", channel=on.number, value=value)], source)
        elif kind == KEY_PRESSURE:
            self._to(on, [mido.Message("polytouch", channel=on.number, note=number, value=value)], source)
        else:  # each value selects its parameter again, so it is set whatever was selected before
            self._to(on, nrpn_messages(on.number, number, *value), source)  # type: ignore[arg-type]

    def note_on(self, to: Destination, placed: PlacedNote, source: tuple[Any, ...]) -> None:
        on = self._on(to)
        self.carry(on)
        self._to(on, [mido.Message("note_on", channel=on.number, note=placed.pitch, velocity=placed.note.velocity)], source)

    def note_off(self, to: Destination, placed: PlacedNote, source: tuple[Any, ...]) -> None:
        on = self._on(to)
        self._to(on, [mido.Message("note_off", channel=on.number, note=placed.pitch, velocity=placed.note.release_velocity)], source)


class Selection(NamedTuple):
    """An instrument a track selects: its tick, the use, the instrument's body, what holds its names (the track or the
    change), and the channels it goes to."""

    tick: int
    use: InstrumentUse
    body: dict[str, Any]
    names: dict[str, Any]
    to: tuple[Destination, ...]

    @property
    def order(self) -> int:
        return TICK_ORDER if self.use.change is None else self.names.get("tick_order", TICK_ORDER)


@dataclass(frozen=True)
class Player:
    """A track as the song's walk is given it: its name and what the song keeps of it; its instrument's body and the
    selections it sends; who wrote its clips; those clips, compiled, by section; and its notes on the song."""

    name: str
    track: dict[str, Any]
    body: dict[str, Any]
    selections: tuple[Selection, ...]
    authors: tuple[str, ...]
    compiled: dict[str, Compiled]
    placed: list[PlacedNote]


_Item = tuple[Key, Callable[..., None], tuple[Any, ...]]


def song_events(layout: Layout, song: dict[str, Any], players: Sequence[Player], *, patches: Mapping[InstrumentUse, Patch],
                patch_of: Callable[[dict[str, Any]], Patch]) -> dict[int, Walked]:
    """Everything each track sends, in order, by the track's id, but the lyrics (``smf.lyric_events``). ``players``: the
    tracks in file order; ``song``: what the song itself places, whose reset messages act on every track; ``patches``: the
    numbers an instrument use is sent with in place of its own (``patch_of``)."""
    walk = _Walk()
    conductor = _Sender({}, False, {})
    order: list[tuple[_Sender, list[_Item]]] = [(conductor, [(key, walk.reset, (system,)) for key, system in _song_resets(layout, song)])]
    for player in players:
        sender = _Sender(player.track, body_drums(player.body), start_levels(player.body, player.track.get("mix"), selected=sends_default_mix(player.track)))
        order.append((sender, sorted(_track_items(walk, layout, player, sender, patches, patch_of), key=lambda item: item[0])))
    now = None
    actions = ((sender, action) for sender, actions in order for action in actions)
    for sender, (key, does, given) in sorted(actions, key=lambda row: file_key(file_number(row[0].track), row[1][0])):
        if now != (group := (key[0], file_number(sender.track))):
            walk.close()
            now = group
        walk.sender, walk.key = sender, key
        does(*given)
    walk.close()
    return {sender.track["id"]: sender.walked for sender, _ in order[1:]}


def _track_items(walk: _Walk, layout: Layout, player: Player, sender: _Sender, patches: Mapping[InstrumentUse, Patch], patch_of: Callable[[dict[str, Any]], Patch]) -> list[_Item]:
    """What a track sends, each with its place in the track's order and what sends it as the song is walked."""
    track, drums = player.track, sender.drums
    selected = track.get(INSTRUMENT_AT_START, True)
    opening = layout.track_start(track)
    items: list[_Item] = []

    def put(key: Key, does: Callable[..., None], *given: Any) -> None:
        items.append((key, does, given))

    def placed_in(field_name: str) -> Iterator[tuple[int, int, dict[str, Any], int]]:
        for n, at, entry in played_entries(layout, track.get(field_name), closing=field_name == "file_events"):
            yield n, at, entry, entry.get("tick_order", TICK_ORDER)

    names = [] if "file_track" in track else [text_meta("track_name", player.name)]
    if "device_name" in track:
        names.append(text_meta("device_name", track["device_name"]))
    author = track.get("file_author", f"bandroom:author={','.join(player.authors)}" if player.authors else "")
    if author:
        names.append(text_meta("text", author))
    if not selected:  # they go with no selection there, and stay names of the track
        names += [text_meta(kind, track[name]) for kind, name in (("instrument_name", "midi_instrument_name"), ("program_name", "program_name")) if track.get(name)]
    for n, message in enumerate(names):
        put(order_key(opening, META, (n,), part=OPENING), walk.send, message, (SETTING, "names"))

    for row in prefix_rows(layout, track, track["port"]):
        put(row.key, lambda row=row: walk.send(row.message, row.source, port=row.port))
    for n, at, entry, order in placed_in("file_events"):
        to = routed(track, entry)
        message = file_message(entry, to.channel)
        port = message.port + 1 if message.type == "midi_port" else None if "meta" in entry else to.port
        put(order_key(at, META, (n,), order=order), walk.send, message, ("file_events", n), None, port)
    for n, at, entry, order in placed_in("texts"):
        put(order_key(at, META, (n,), order=order), walk.send, text_meta(TEXT_KINDS[entry.get("kind", "text")], entry["text"]), ("texts", n))
    for n, at, entry, order in placed_in("sequencer_specific"):
        put(order_key(at, SEQUENCER_SPECIFIC, n, order=order), walk.send, mido.MetaMessage("sequencer_specific", data=entry["data"]), ("sequencer_specific", n))
    for n, at, entry, order in placed_in("system_exclusive"):
        to = routed(track, entry)
        if "settings" not in entry:
            put(exclusive_key(at, n, entry), walk.exclusive, to.port, n, entry)
            continue
        given = entry["settings"]
        before = any(one.tick == at and to in one.to and one.order >= order for one in player.selections)
        early = chosen_drum_part(to.channel, given) if given else before and (drums or drum_part_messages(to.channel, track, drums=drums))
        put(order_key(at, DRUM_PART if early else SETTINGS, (n, 0), order=order), walk.settings, to, n, given, before)

    for one in player.selections:
        for i, to in enumerate(one.to):
            put(order_key(one.tick, PROGRAM, (-1, i) if one.use.change is None else (one.use.change, 0), order=one.order),
                walk.select, to, one.use, one.body, one.names, patches.get(one.use, patch_of(one.body)))
    setup = setup_destinations(track)
    for i, to in enumerate(setup):
        # without its instrument, only what the track says itself of the kind of part it plays
        if messages := drum_part_messages(to.channel, track, drums=drums) if selected and "file_track" not in track else chosen_drum_part(to.channel, track):
            put(order_key(opening, DRUM_PART, (-1, i)), walk.drum_part, to, messages)
        put(order_key(opening, SETTINGS, (-1, i)), walk.open_settings, to)
    for n, at, entry, order in placed_in("mode_messages"):
        put(order_key(at, MODE, n, order=order), walk.mode, routed(track, entry), n, entry)
    for n, at, entry, order in placed_in("channel_messages"):
        put(order_key(at, CHANNEL, n, order=order), walk.channel_entry, routed(track, entry), n, entry)
    opened: dict[tuple[Destination, int], Key] = {}  # the controllers a curve gives a channel at the track's start, with the place of the first value there
    for standing in layout.standing(player.compiled, drums=drums):
        for curve, number, outside in standing.curves:
            to = sent_to(track, curve.route)
            for k, (at, value, laid) in enumerate([] if outside else curve_events(curve, standing.section)):
                key = order_key(at, CURVE, (CURVE_KINDS.index(curve.kind), number or 0, k), order=laid.tick_order, part=ENDS if laid.ends else PLACED)
                if at == opening and curve.kind == CONTROLLER:
                    opened[to, number] = min(key, opened.get((to, number), key))
                put(key, walk.curve, to, curve.kind, number, value, ("curve", standing.section.id, curve.kind, curve.number, curve.place, laid))
    first_notes: dict[Destination, list[Key]] = {}  # the places of the notes at the track's start, by the channel they go to
    for n, one in enumerate(player.placed):
        note, source, to = one.note, ("note", one.section.id, one.note.index), sent_to(track, one.note.route)
        key = order_key(one.start, ON, (note.pitch, n, 0), order=note.tick_order)
        if one.start == opening:
            first_notes.setdefault(to, []).append(key)
        put(key, walk.note_on, to, one, source)
        if note.duration == 0 and note.end_tick_order == note.tick_order:  # it lasts no time: its end is right after its start
            put(order_key(one.start, ON, (note.pitch, n, 1), order=note.tick_order), walk.note_off, to, one, source)
        else:
            put(order_key(one.end, OFF, (note.pitch, n), order=note.end_tick_order), walk.note_off, to, one, source)
    for i, to in enumerate(setup):
        for number, level in sender.mix.items():  # but one whose place a curve's value takes before a note could sound with it
            key = order_key(opening, MIX, (i, number))
            if (to, number) not in opened or any(key < start < opened[to, number] for start in first_notes.get(to, [])):
                put(key, walk.levels, to, [(number, level)])
    return items


# The meta event each kind of a track's texts goes out as.
TEXT_KINDS = {"text": "text", "lyric": "lyrics", "marker": "marker", "cue": "cue_marker",
              **{name: name for name in ("track_name", "instrument_name", "program_name", "device_name")}}
