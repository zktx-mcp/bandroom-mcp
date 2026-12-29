"""What a track sends over the song, in the one order it is sent (``track_events``).

One place works this out, so the MIDI file, the studio and every read agree. Everything a track sends is put in order
first: its names, its mix and settings at the start, its instrument selections, its entries placed in the sections, its
curves and its notes. Then the order is walked once, and what a message means where it goes out is read from what went
before it: the bend range a bend is carried in, whether the part's own pan still holds, what an entry of {} has to take
back.

At one tick the order is: a reset message of the song or of a track before this one in the file; the track's names; the
values its curves reach at a section's end, which belong to the section before; then everything else by its ``tick_order``
(``TICK_ORDER`` where none is written) and, at one ``tick_order``, by kind (``META`` ... ``ON``) and place within it.

Nothing is sent that is not written, but the track's mix at its start. A value holds until something sets it again: the end
of a section, a rest or the start of another returns none. A bend is the one thing sent again: it is written in semitones,
so where the bend range changes while it stands, it goes out in the new range (``_Walk.carry``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple, TypeVar

import mido

from bandroom.core.layout import Laid, Layout, curve_events
from bandroom.core.placed import PlacedNote
from bandroom.core.state import body_drums
from bandroom.dsl.automation import CURVE_KINDS, DEFAULT_BEND_RANGE, FILL, bend_range_of, bend_value
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_BEND, KEY_PRESSURE, PARAMETER, PRESSURE
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import TICK_ORDER
from bandroom.export.exclusive_entries import OCTAVE_TUNING, entry_messages, octave_tuning_message
from bandroom.export.messages import (
    KeyBendCall, Patch, SettingsCall, channel_message, controller_message, effect_message, midi_instrument_name, mode_message, nrpn_messages,
    program_messages, settings_messages, text_meta,
)
from bandroom.export.mix import track_mix
from bandroom.export.synthesizer import PART_SYNTHESIZER
from bandroom.export.system_exclusive import GM, GS, XG, chosen_drum_part, drum_part_messages, reset_system
from bandroom.midi.numbers import (
    CENTS_PER_SEMITONE, DATA_DECREMENT, DATA_ENTRY, DATA_ENTRY_LSB, DATA_INCREMENT, MODE_CONTROLLERS, NRPN, NULL_PARAMETER, PAN, RPN, RPN_BEND_RANGE, join_14_bit,
    split_14_bit, whole_cents,
)

# The parts of one tick, in order (see the module's text). ``AFTER`` holds what a change of the bend range leaves to send
# once the tick's own messages are out.
BEFORE, OPENING, ENDS, PLACED, AFTER, LATER = range(6)

# The kinds of what is sent, in the order they go out where nothing else decides: names and texts; sequencer-specific
# events; system exclusive (a reset before what it would undo); the song's effects; the track's mix, before the settings
# that may give its part another pan; what makes a drum track's part the drum part it plays as (it sets the part's bank and
# program to its own, so it goes before the selection); instrument selections; single keys of the kit selected (a
# selection sets them to the kit's own); channel mode messages (a reset of all controllers before what it would undo); a
# track's settings; single channel messages; curves; note ends; lyrics; note starts. What one entry sends stays together,
# at the earliest of these it has something in.
(META, SEQUENCER_SPECIFIC, EXCLUSIVE, EFFECT, MIX, DRUM_PART, PROGRAM, DRUM_KEY, MODE, SETTINGS, CHANNEL, CURVE, OFF, LYRIC, ON) = range(15)

Key = tuple[int, int, int, int, Any]  # (tick, part of the tick, tick_order, kind, place within the kind)

MIX_SOURCE = ("mix",)  # where a level of the track's mix comes from (``Sent.source``): it moves with the mix and nothing else


def order_key(tick: int, kind: int, place: Any, *, order: int = TICK_ORDER, part: int = PLACED) -> Key:
    """Where something goes in a track's order."""
    return (tick, part, order, kind, place)


@dataclass(frozen=True)
class InstrumentUse:
    """One instrument use the song sends, decided once and carried by the messages that make it (its bank select and
    program change, ``smf.Scheduled.use``): the track by its id, which of the track's uses it is (None for the track's own
    instrument, else the index of the change in its ``instrument_changes``), the library instrument it names as the track
    holds it (``id@version``), and the soundfont that instrument names ("" for the default one)."""

    track: int
    change: int | None
    instrument: str
    soundfont: str


class Sent(NamedTuple):
    """Something a track sends, in its place (``Key``): a message of the file, or what only the engine takes
    (``messages.in_file``); the instrument use it makes, if it does; and where it comes from: ``MIX_SOURCE`` for a level
    of the track's mix, ("note", section id, the note's index in its clip), ("curve", section id, the curve's kind and
    number, its place in the clip, the value's ``Laid``), or the list an entry is placed in and its index there. None for
    the rest."""

    key: Key
    message: Any
    use: InstrumentUse | None = None
    source: tuple[Any, ...] | None = None

    @property
    def tick(self) -> int:
        return self.key[0]


class Beyond(NamedTuple):
    """A written bend wider than the bend range in force where it plays: its tick, the bend and the range in semitones,
    its source (``Sent.source``), and whether something of the track gives that range (``given``) or a reset message left
    the synthesizer's. The channel carries the whole of the range there."""

    tick: int
    semitones: float
    bend_range: int | float
    source: tuple[Any, ...]
    given: bool


class Walked(NamedTuple):
    """What a track sends, in order; its bends wider than the range they play in; and the ticks where it sends a data
    increment or decrement for its bend range, which a device may act on and Bandroom's synthesizer does not: the range
    its bends are written for stays the one last entered."""

    rows: list[Sent]
    beyond: list[Beyond]
    stepped: list[int]


class Reset(NamedTuple):
    """A reset message the song or a track places (``system_exclusive.reset_system``): its tick, who sends it (a track's
    id, None for the song) and the system it puts the synthesizer in."""

    tick: int
    origin: int | None
    system: str


def played_entries(layout: Layout, entries: list[dict[str, Any]] | None) -> Iterator[tuple[int, int, dict[str, Any]]]:
    """The entries of a placed list that the song plays, as (index in the list, song tick, entry), in list order; one
    whose place is not in the song now is kept but not sent."""
    for n, entry in enumerate(entries or []):
        if (at := layout.played_tick(entry)) is not None:
            yield n, at, entry


def exclusive_key(at: int, n: int, entry: dict[str, Any]) -> Key:
    """Where an entry of ``system_exclusive`` goes in its sender's order, the song's or a track's: any but a track's
    ``settings``, whose place depends on what they set (``track_events``)."""
    return order_key(at, DRUM_KEY if "drum_keys" in entry else EXCLUSIVE, n, order=entry.get("tick_order", TICK_ORDER))


T = TypeVar("T", Sent, Reset)


def file_order(senders: Iterable[tuple[int | None, list[T]]]) -> list[tuple[int | None, T]]:
    """What the tracks of the file send, in the one order it is sent in: by tick, at one tick the conductor and the tracks
    in file order, each in its own order. ``senders``: who sends, in file order, with what, in its own order."""
    return sorted(((origin, one) for origin, sent in senders for one in sent), key=lambda found: found[1].tick)  # which keeps the order given


def resets(layout: Layout, owners: list[tuple[int | None, dict[str, Any]]]) -> list[Reset]:
    """Every reset message the song and its tracks place, told by the bytes that go out, whether an entry names one or
    gives its bytes, in the order they are sent (``exclusive_key``, ``file_order``). ``owners``: the song (None) and the
    tracks by id, in file order."""
    senders: list[tuple[int | None, list[Reset]]] = []
    for origin, owner in owners:
        entries = [one for one in played_entries(layout, owner.get("system_exclusive")) if "message" in one[2] or "data" in one[2]]
        entries.sort(key=lambda one: exclusive_key(one[1], one[0], one[2]))
        found: list[Reset] = []
        for _, at, entry in entries:
            for data in entry_messages(entry, {}):
                system = reset_system(data)
                if system is not None:
                    found.append(Reset(at, origin, system))
        senders.append((origin, found))
    return [reset for _, reset in file_order(senders)]


def _gives_pan(settings: dict[str, Any]) -> bool:
    return any("pan" in settings.get(system, {}) for system in (GS, XG))


@dataclass
class _Walk:
    """A track's channel as the order is walked: what it has sent, and what of it later messages depend on. ``send``
    reads each message as the channel would, whoever wrote it: a bend range set by the track's settings and one set by
    the messages of ``channel_messages`` are one thing."""

    track: dict[str, Any]
    channel: int | None
    channels: Mapping[int, int]  # each track's channel by its id: where an effect that names a track finds it
    mix_pan: int = 0
    rows: list[Sent] = field(default_factory=list)
    beyond: list[Beyond] = field(default_factory=list)
    stepped: list[int] = field(default_factory=list)
    key: Key = (0, BEFORE, 0, 0, 0)  # the place of what is being sent
    system: str = GS
    cents: int = DEFAULT_BEND_RANGE * CENTS_PER_SEMITONE  # the bend range in force
    carried: int = DEFAULT_BEND_RANGE * CENTS_PER_SEMITONE  # the one the bends that stand were last sent in
    given: bool = True  # whether something of the track gives the bend range (``Beyond.given``)
    registered: list[int] = field(default_factory=lambda: list(NULL_PARAMETER))  # the registered parameter's number, MSB and LSB
    selects: bool = True  # whether data entry reaches it, not a non-registered one
    data: int = 0  # the data entered since a parameter was selected, in 14 bits
    # the settings a track has a value of without setting one that an entry gave and nothing took over since
    standing: dict[str, Any] = field(default_factory=dict)
    part_pan: bool = False  # whether a pan given to the track's part (``gs.pan``, ``xg.pan``) still holds
    bend: tuple[float, tuple[Any, ...]] = (0, ())  # the channel's bend that stands, in semitones, and its source
    wheel: int | None = None  # the bend as last sent, since the last reset
    keys: dict[int, tuple[float, tuple[Any, ...]]] = field(default_factory=dict)  # each key's own bend that stands

    @property
    def bend_range(self) -> int | float:
        whole, cents = divmod(self.cents, CENTS_PER_SEMITONE)
        return self.cents / CENTS_PER_SEMITONE if cents else whole

    def send(self, message: Any, source: tuple[Any, ...] | None = None, use: InstrumentUse | None = None) -> None:
        self.rows.append(Sent(self.key, message, use, source))
        kind = getattr(message, "type", None)
        if kind == "control_change":
            self._control(message.control, message.value)
        elif kind == "pitchwheel":  # it ends every key's own
            self.wheel, self.carried = message.pitch, self.cents
            self.keys.clear()
        elif kind == "sysex" and (system := reset_system(message.data)) is not None:
            self.reset(system)

    def send_all(self, messages: list[Any], source: tuple[Any, ...] | None = None) -> None:
        for message in messages:
            self.send(message, source)

    def _control(self, number: int, value: int) -> None:
        if number in RPN:
            self.registered[RPN.index(number)] = value
            self.selects, self.data = True, 0
        elif number in NRPN:
            self.selects, self.data = False, 0
        elif number in (DATA_ENTRY, DATA_ENTRY_LSB):  # an MSB sets its LSB to 0 (MIDI 1.0); Bandroom's synthesizer keeps the last one, as the guide tells
            self.data = join_14_bit(value, 0) if number == DATA_ENTRY else join_14_bit(split_14_bit(self.data)[0], value)
            if self.selects and join_14_bit(*self.registered) == RPN_BEND_RANGE:
                semitones, cents = split_14_bit(self.data)
                self.cents, self.given = semitones * CENTS_PER_SEMITONE + cents, True
        elif number in (DATA_INCREMENT, DATA_DECREMENT):
            if self.selects and join_14_bit(*self.registered) == RPN_BEND_RANGE:
                self.stepped.append(self.key[0])
        elif number == PAN:  # the part's pan and its channel's are one thing: the later holds
            self.part_pan = False
        elif number == MODE_CONTROLLERS["reset_all_controllers"]:  # it leaves the parameters' values (RP-015)
            self.registered[:] = NULL_PARAMETER
            self._no_bend()

    def _no_bend(self) -> None:
        self.bend, self.wheel, self.carried = (0, ()), None, self.cents
        self.keys.clear()

    def reset(self, system: str) -> None:
        """The whole synthesizer reset: every channel at what the system starts with, but the synthesizer's own settings,
        which no message resets."""
        self.system, self.cents, self.given, self.part_pan = system, DEFAULT_BEND_RANGE * CENTS_PER_SEMITONE, False, False
        self.registered[:] = NULL_PARAMETER
        self.standing = {name: value for name, value in self.standing.items() if name == "synthesizer"}
        self._no_bend()

    def carry(self, but: int | None = None) -> None:
        """The bends that stand, sent again where the bend range changed under them, or their pitch would move: the
        channel's, then every key's own, which the channel's ends. ``but``: a key about to be bent anew."""
        if self.cents == self.carried:
            return
        (standing, source), keys = self.bend, dict(self.keys)
        self.carried = self.cents
        if standing:
            self._bend(None, standing, source)
        for key, (semitones, source) in keys.items():
            if (semitones or standing) and key != but:
                self._bend(key, semitones, source)

    def _bend(self, key: int | None, semitones: float, source: tuple[Any, ...]) -> None:
        value = bend_value(semitones, self.bend_range)
        if key is None:
            self.send(mido.Message("pitchwheel", channel=self.channel, pitch=value), source)
            self.bend = (semitones, source)
        else:
            self.send(KeyBendCall(self.channel, key, value), source)
            self.keys[key] = (semitones, source)
        if abs(semitones) > self.bend_range:
            self.beyond.append(Beyond(self.key[0], semitones, self.bend_range, source, self.given))

    # what stands in the order, each sent by one of these

    def select(self, use: InstrumentUse, body: dict[str, Any], names: dict[str, Any], patch: Patch) -> None:
        """An instrument selection with the names that go with it, right before it (RP-019): ``names`` holds them as the
        track or the change has them, "" for none."""
        source = None if use.change is None else ("instrument_changes", use.change)
        if name := names.get("midi_instrument_name", midi_instrument_name(body)):
            self.send(text_meta("instrument_name", name), source)
        if "program_name" in names:
            self.send(text_meta("program_name", names["program_name"]), source)
        for message in program_messages(self.channel, patch):
            self.send(message, source, use)

    def open_settings(self) -> None:
        """The track's own settings at its start."""
        self.given = True
        self.send_all(settings_messages(self.channel, self.track))
        self.part_pan = _gives_pan(self.track) and self.system != GM

    def entry(self, n: int, entry: dict[str, Any], kit: bool | None) -> None:
        """What an entry of ``system_exclusive`` sends. ``settings`` send what they give and nothing the entry does not
        name; empty, they send the track's own again. A drum part message can select another kit (``chosen_drum_part``), so
        besides one the entry gives there is only the track's own, where its instrument is selected after it. ``kit``:
        whether that is so at the entry's place, None for no drum track. A track without a channel has none to set."""
        source = ("system_exclusive", n)
        if "settings" not in entry:
            for data in entry_messages(entry, self.channels):  # an entry of effects can choose what only the synthesizer has
                self.send(effect_message(data) if "effects" in entry else mido.Message("sysex", data=data), source)
        elif self.channel is not None and entry["settings"]:
            given = entry["settings"]
            self.send_all([mido.Message("sysex", data=data) for data in ([] if kit is None else chosen_drum_part(self.channel, given))], source)
            self.send_all(settings_messages(self.channel, given, ranged="bend_range" in given), source)
            if self.system != GM:  # which takes no part setting
                if "scale_tuning" in given.get(GS, {}):  # written where the octave's tuning is
                    self.standing.pop(OCTAVE_TUNING, None)
                self.part_pan = self.part_pan or _gives_pan(given)
            if OCTAVE_TUNING in given:
                self.send(mido.Message("sysex", data=octave_tuning_message(self.channel, given[OCTAVE_TUNING])), source)
                self.standing[OCTAVE_TUNING] = given[OCTAVE_TUNING]
            if "synthesizer" in given:
                self.send(SettingsCall(self.channel, given["synthesizer"]), source)
                self.standing["synthesizer"] = {**self.standing.get("synthesizer", {}), **given["synthesizer"]}
        elif self.channel is not None:
            self._own_again(source, drum_part_messages(self.channel, self.track) if kit else [])

    def _own_again(self, source: tuple[Any, ...], drum_part: list[list[int]]) -> None:
        """The channel back at the track's own settings: what the track itself sets, and what it has a value of without
        setting one, where something else stands: the bend range, the octave in tune, the mix's pan while a pan given to
        the part holds, and the synthesizer's own settings."""
        own = self.track
        if self.part_pan and not _gives_pan(own):
            self.send(controller_message(self.channel, PAN, self.mix_pan), MIX_SOURCE)
        self.send_all([mido.Message("sysex", data=data) for data in drum_part], source)
        self.send_all(settings_messages(self.channel, own, ranged=self.cents != whole_cents(bend_range_of(own)), in_tune=OCTAVE_TUNING in self.standing), source)
        if changed := self.standing.get("synthesizer"):
            set_ = own.get("synthesizer", {})
            self.send(SettingsCall(self.channel, {name: set_.get(name, PART_SYNTHESIZER[name].default) for name in changed}), source)
        self.standing, self.given = {}, True
        self.part_pan = _gives_pan(own) and self.system != GM

    def channel_entry(self, n: int, entry: dict[str, Any]) -> None:
        """The one message an entry of ``channel_messages`` sends, after the program name that goes with it. A bend among
        them is the wheel's own value: it is in no semitones, so no range carries it again."""
        source = ("channel_messages", n)
        if "program_name" in entry:
            self.send(text_meta("program_name", entry["program_name"]), source)
        self.send(channel_message(self.channel, entry), source)
        if "pitch_bend" in entry:
            self.bend = (0, ())

    def curve(self, kind: str, number: int | None, value: Any, source: tuple[Any, ...]) -> None:
        """A value of a clip's curve."""
        laid: Laid = source[-1]
        if kind == CONTROLLER:
            self.send(controller_message(self.channel, number, value), source)
        elif kind == BEND:
            if laid.by == FILL and self.cents == self.carried and bend_value(value, self.bend_range) == self.wheel:
                self.bend = (value, source)  # a filled step that moves nothing
            else:
                self._bend(None, value, source)
        elif kind == KEY_BEND:
            self.carry(but=number)
            self._bend(number, value, source)
        elif kind == PRESSURE:
            self.send(mido.Message("aftertouch", channel=self.channel, value=value), source)
        elif kind == KEY_PRESSURE:
            self.send(mido.Message("polytouch", channel=self.channel, note=number, value=value), source)
        else:  # each value selects its parameter again, so it is set whatever was selected before
            self.send_all(nrpn_messages(self.channel, number, *value), source)

    def note_on(self, placed: PlacedNote, source: tuple[Any, ...]) -> None:
        self.carry()
        self.send(mido.Message("note_on", channel=self.channel, note=placed.pitch, velocity=placed.note.velocity), source)

    def note_off(self, placed: PlacedNote, source: tuple[Any, ...]) -> None:
        self.send(mido.Message("note_off", channel=self.channel, note=placed.pitch, velocity=placed.note.release_velocity), source)


def narrowest_range(track: dict[str, Any], *, reset: bool) -> int | float:
    """A bend range no wider than any in force on a track's channel: no bend within it is ever too wide. ``reset``:
    whether a reset message acts on the song."""
    if any(entry.get("controller") in (DATA_ENTRY, DATA_ENTRY_LSB) for entry in track.get("channel_messages", [])):
        return 0  # they may set any
    return min([
        bend_range_of(track),
        *(entry["settings"]["bend_range"] for entry in track.get("system_exclusive", []) if "bend_range" in entry.get("settings", {})),
        *([DEFAULT_BEND_RANGE] if reset else []),
    ])


@dataclass(frozen=True)
class Uses:
    """Where a track's channel selects an instrument, as (tick, the use, its instrument's body, what holds its names: the
    track or the change)."""

    rows: tuple[tuple[int, InstrumentUse, dict[str, Any], dict[str, Any]], ...]

    @property
    def body(self) -> dict[str, Any]:
        """The track's own instrument."""
        return self.rows[0][2]


def track_events(layout: Layout, name: str, track: dict[str, Any], *, channel: int | None, channels: Mapping[int, int], uses: Uses, authors: list[str],
                 compiled: dict[str, Compiled], placed: list[PlacedNote], reset: list[Reset], patches: Mapping[InstrumentUse, Patch],
                 patch_of: Callable[[dict[str, Any]], Patch]) -> Walked:
    """Everything a track sends, in order, but the lyrics (``smf.lyric_events``). ``compiled`` holds its clips, compiled,
    by section; ``placed`` its notes on the song; ``authors`` who wrote its clips; ``reset`` every reset message of the
    song, in file order; ``patches`` the numbers an instrument use is sent with in place of its own (``patch_of``). A
    track without a channel sends what needs none: its names, texts, system exclusive and sequencer-specific events."""
    items: list[tuple[Key, Callable[..., None], tuple[Any, ...]]] = []
    drums = body_drums(uses.body)
    mix = track_mix(uses.body, track.get("mix")).levels()
    walk = _Walk(track, channel, channels, mix[PAN])

    def put(key: Key, does: Callable[..., None], *given: Any) -> None:
        items.append((key, does, given))

    def placed_in(field_name: str) -> Iterator[tuple[int, int, dict[str, Any], int]]:
        for n, at, entry in played_entries(layout, track.get(field_name)):
            yield n, at, entry, entry.get("tick_order", TICK_ORDER)

    names = [text_meta("track_name", name)]
    if "device_name" in track:
        names.append(text_meta("device_name", track["device_name"]))
    author = track.get("file_author", f"bandroom:author={','.join(authors)}" if authors else "")
    if author:
        names.append(text_meta("text", author))
    if channel is None and "program_name" in track:  # it names no selection there, and stays a name of the track
        names.append(text_meta("program_name", track["program_name"]))
    for n, message in enumerate(names):
        put(order_key(0, META, (n,), part=OPENING), walk.send, message)

    for n, at, entry, order in placed_in("texts"):
        put(order_key(at, META, (n,), order=order), walk.send, text_meta(TEXT_KINDS[entry.get("kind", "text")], entry["text"]), ("texts", n))
    for n, at, entry, order in placed_in("sequencer_specific"):
        put(order_key(at, SEQUENCER_SPECIFIC, n, order=order), walk.send, mido.MetaMessage("sequencer_specific", data=entry["data"]), ("sequencer_specific", n))
    selections = [(at, names.get("tick_order", TICK_ORDER) if use.change is not None else TICK_ORDER) for at, use, _, names in uses.rows]
    for n, at, entry, order in placed_in("system_exclusive"):
        kit = any(tick == at and after >= order for tick, after in selections) if drums else None
        if "settings" not in entry:
            key = exclusive_key(at, n, entry)
        else:
            key = order_key(at, DRUM_PART if kit and not entry["settings"] or kit is not None and chosen_drum_part(0, entry["settings"]) else SETTINGS, n, order=order)
        put(key, walk.entry, n, entry, kit)

    if channel is not None:
        for one in reset:  # the file's order: the conductor's and earlier tracks' before all this track sends at a tick
            if one.origin != track["id"]:
                put(order_key(one.tick, EXCLUSIVE, 0, part=BEFORE if one.origin is None or one.origin < track["id"] else LATER), walk.reset, one.system)
        for at, use, body, names_of in uses.rows:
            opens = use.change is None
            put(order_key(at, PROGRAM, -1 if opens else use.change, order=TICK_ORDER if opens else names_of.get("tick_order", TICK_ORDER)),
                walk.select, use, body, names_of, patches.get(use, patch_of(body)))
        if drums:
            put(order_key(0, DRUM_PART, -1), walk.send_all, [mido.Message("sysex", data=data) for data in drum_part_messages(channel, track)])
        put(order_key(0, SETTINGS, -1), walk.open_settings)
        for n, at, entry, order in placed_in("mode_messages"):
            put(order_key(at, MODE, n, order=order), walk.send, mode_message(channel, entry), ("mode_messages", n))
        for n, at, entry, order in placed_in("channel_messages"):
            put(order_key(at, CHANNEL, n, order=order), walk.channel_entry, n, entry)
        opened: dict[int, Key] = {}  # the controllers a curve gives at the song's start, with the place of the first value there
        for standing in layout.standing(compiled, drums=drums):
            for curve, number, outside in standing.curves:
                for k, (at, value, laid) in enumerate([] if outside else curve_events(curve, standing.section)):
                    key = order_key(at, CURVE, (CURVE_KINDS.index(curve.kind), number or 0, k), order=laid.tick_order, part=ENDS if laid.ends else PLACED)
                    if at == 0 and curve.kind == CONTROLLER:
                        opened[number] = min(key, opened.get(number, key))
                    put(key, walk.curve, curve.kind, number, value, ("curve", standing.section.id, curve.kind, curve.number, curve.place, laid))
        first_notes = []  # the places of the notes at the song's start
        for n, one in enumerate(placed):
            note, source = one.note, ("note", one.section.id, one.note.index)
            key = order_key(one.start, ON, (note.pitch, n, 0), order=note.tick_order)
            if one.start == 0:
                first_notes.append(key)
            put(key, walk.note_on, one, source)
            if note.duration == 0 and note.end_tick_order == note.tick_order:  # it lasts no time: its end is right after its start
                put(order_key(one.start, ON, (note.pitch, n, 1), order=note.tick_order), walk.note_off, one, source)
            else:
                put(order_key(one.end, OFF, (note.pitch, n), order=note.end_tick_order), walk.note_off, one, source)
        for number, level in mix.items():  # but one whose place a curve's value takes before a note could sound with it
            key = order_key(0, MIX, number)
            if number not in opened or any(key < start < opened[number] for start in first_notes):
                put(key, walk.send, controller_message(channel, number, level), MIX_SOURCE)

    def close() -> None:
        """The end of a tick's own messages."""
        walk.key = (walk.key[0], AFTER, 0, 0, 0)
        walk.carry()

    for key, does, given in sorted(items, key=lambda item: item[0]):
        if key[0] != walk.key[0] or key[1] > AFTER:
            close()
        walk.key = key
        does(*given)
    close()
    return Walked(walk.rows, walk.beyond, walk.stepped)


# The meta event each kind of a track's texts goes out as.
TEXT_KINDS = {"text": "text", "lyric": "lyrics", "marker": "marker", "cue": "cue_marker"}
