"""What the engine held, and what the reads take from it: each value the synthesizer holds, over the song.

The held state's types are here, apart from the run that makes them (``bandroom.engine``), so the reads that use them
do no input or output.

Every value here comes from the engine (``Held``); this module names its fields and lists the ticks where each one
changes. A channel's controllers are named as clips name them (``curve_name``) and their 14-bit values are given on
the 0-127 scale with the low byte as a fraction; its pitch wheel is given as a bend in semitones over the bend range
it holds; both are rounded to three decimal places before the changes are found, so two values that round alike are
one value here and a change between them is not listed (a wheel step is under 0.001 semitone at a bend range under
8.192 semitones). Its other fields keep the engine's own names and values. Controllers that choose what a later message changes (bank
select, data entry, parameter numbers) and channel mode messages hold no value of their own and are left out
(``RESERVED``). The sound a channel plays is the preset the engine assigned, with the bank it came from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from bandroom.dsl.automation import RESERVED, curve_name
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_PRESSURE, PRESSURE
from bandroom.export.mix import MIX_LEVELS
from bandroom.jsonutil import canonical_json
from bandroom.midi.numbers import CENTER_14_BIT, DATA_BYTE_VALUES, DATA_BYTES, EXPRESSION

Point = tuple[int, Any]  # (tick, value): the value held after the events of that tick, a span of ``bandroom.spans``


BANK_FIELDS = ("id", "soundfont", "sha256", "bank_lsb", "name")  # what a bank is described by, in order
BANK_ID = {"id": "bank_id"}  # the name a bank's id has where it stands beside a soundfont's or a sound's own fields

# What the reads always show of a track's channel, held or not: its mix levels and expression, by their controllers'
# order (volume, pan, expression, reverb, chorus, delay).
TRACK_ALWAYS = tuple(curve_name(CONTROLLER, number, drums=False) for number in sorted({*MIX_LEVELS.values(), EXPRESSION}))
# What the reads always show of the song, by the start of each name: the system and the GS reverb, chorus, delay and
# equalizer settings.
SONG_ALWAYS = ("system", "gsReverb ", "gsChorus ", "gsDelay ", "gsEq ")


@dataclass(frozen=True)
class Bank:
    """A soundfont as the synthesizer loads it: its path inside ``soundfonts/``, its content and its bank LSB."""

    soundfont: str
    sha256: str
    bank_lsb: int
    name: str = field(default="", compare=False)  # the soundfont's own name, to show

    @property
    def id(self) -> str:
        return f"{self.soundfont}@{self.sha256}#{self.bank_lsb}"

    def describe(self, fields: tuple[str, ...] = BANK_FIELDS, names: dict[str, str] | None = None) -> dict[str, Any]:
        """The bank as an answer gives it: the ``fields`` chosen, in that order, each under its own name unless
        ``names`` gives it another."""
        return {(names or {}).get(name, name): getattr(self, name) for name in fields}

    def mark(self, name: str, program: int, bank: int, drums: bool) -> str:
        """A sound of this bank as the studio's sound picker knows the one a track plays (``HeldSeries.mark``): by
        this bank's id, the sound's name, its program, whether it is a drum kit and, unless it is one, its bank."""
        return canonical_json([self.id, name, program, drums, None if drums else bank])


@dataclass(frozen=True)
class Held:
    """What the engine held over one studio performance, after the events of each dispatched tick."""

    revision: int  # the song's revision the performance was built from
    performance: str | None  # the identity of the performance the engine ran, as it read its banks; None when none
    banks: tuple[Bank, ...] = ()
    duration: float | None = None  # seconds, as the engine's sequencer counts them
    # (song-wide state, channel states by index) before the song's first event: what the engine starts with
    start: tuple[dict[str, Any], dict[int, dict[str, Any]]] | None = None
    # (tick, song-wide state, channel states by index), in time order; each state is the engine's, field for field
    ticks: list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]] = field(default_factory=list)
    unavailable: dict[str, Any] | None = None  # why there is no held state: code, message, hint


@dataclass(frozen=True)
class HeldSeries:
    """One performance's held values as series (``bandroom.spans``): for each value, spans over the whole song, from
    tick 0 with what the engine first gives for it (what holds before the first dispatched tick is that value), then
    at every tick it changes; and what the engine starts with, before the song's first event."""

    held: Held
    song: dict[str, list[Point]]
    channels: dict[int, dict[str, list[Point]]]
    presets: dict[int, list[Point]]  # the preset the engine assigned on each channel, as the engine gives it
    song_start: dict[str, Any]
    channel_start: dict[int, dict[str, Any]]

    def bank(self, preset: dict[str, Any]) -> Bank | None:
        """The bank a preset the engine assigned came from."""
        return next((bank for bank in self.held.banks if bank.id == preset["bank"]), None)

    def sound(self, preset: dict[str, Any] | None) -> dict[str, Any] | None:
        """A preset the engine assigned, by its own numbers in its soundfont: name, program, bank (MSB), drums, and
        the soundfont it came from with its bank's id (``Bank.id``). From the default soundfont its bank_lsb too;
        another soundfont is held at the bank LSB the studio gives it (``Bank.bank_lsb``), which is not the sound's
        own."""
        if preset is None:
            return None
        out: dict[str, Any] = {"name": preset["name"], "program": preset["program"], "bank": preset["bankMSB"], "drums": preset["isGMGSDrum"]}
        bank = self.bank(preset)
        if bank is not None:  # the bank it came from, by its content: what the sound picker knows a list by
            out.update(bank.describe(("soundfont", "id"), BANK_ID))
        if bank is None or bank.bank_lsb == 0:
            out["bank_lsb"] = preset["bankLSB"]
        return out

    def mark(self, preset: dict[str, Any]) -> str | None:
        """A preset the engine assigned as ``Bank.mark`` gives a sound of its bank: None when it came from no bank the
        performance names, or from the default soundfont's bank at another bank LSB than 0 (a preset there keeps its
        own bank LSB, and a soundfont lists its sounds by program and bank only)."""
        bank = self.bank(preset)
        if bank is None or bank.bank_lsb == 0 and preset["bankLSB"]:
            return None
        return bank.mark(preset["name"], preset["program"], preset["bankMSB"], preset["isGMGSDrum"])

    def sounds(self, channel: int, *, marked: bool = False) -> list[Point]:
        """The sound a channel plays from each tick it changes on, as ``sound`` gives it; ``marked``: with its ``mark``
        too, for the studio's sound picker (the reads give none)."""
        return [(tick, self.sound(preset) if preset is None or not marked else {**self.sound(preset), "mark": self.mark(preset)})
                for tick, preset in self.presets.get(channel, [])]

    def shown(self, channel: int | None = None) -> dict[str, list[Point]]:
        """The values that the reads show, the AI's and the studio's alike, of a track's channel or of the whole song
        (``channel`` None): those always shown (a track's ``TRACK_ALWAYS``, the song's ``SONG_ALWAYS``), and every other
        value the song moves from where the engine starts, set once or changing."""
        always = (lambda name: name.startswith(SONG_ALWAYS)) if channel is None else (lambda name: name in TRACK_ALWAYS)
        return self._selected(channel, lambda name, points, first: always(name) or _moves(points, first))

    def moved(self, channel: int | None = None) -> list[str]:
        """The values the song moves from where the engine starts, at any point: a channel's, or the song-wide ones."""
        return list(self._selected(channel, lambda _, points, first: _moves(points, first)))

    def _selected(self, channel: int | None, keep: Callable[[str, list[Point], Any], bool]) -> dict[str, list[Point]]:
        """The series of a channel, or the song-wide ones (``channel`` None), that ``keep`` takes, given each one's
        name, points and the value the engine starts it with."""
        points, start = (self.song, self.song_start) if channel is None else (self.channels.get(channel, {}), self.channel_start.get(channel, {}))
        return {name: values for name, values in points.items() if keep(name, values, start.get(name))}


def _moves(points: list[Point], first: Any) -> bool:
    """Whether a series holds, at any point, another value than the one the engine starts it with."""
    return any(value != first for _, value in points)


_SERIES: dict[str, HeldSeries] = {}


def series(held: Held, drums: dict[int, bool]) -> HeldSeries:
    """The held values of a performance as series. ``drums``: the channels whose key values are named as drum numbers."""
    key = f"{held.performance}|{sorted(drums.items())}"
    kept = _SERIES.get(key)
    if kept is not None and kept.held.ticks is held.ticks:
        return kept
    song = _over_time([(tick, song) for tick, song, _ in held.ticks], _song_values)
    first_song, first_channels = held.start or ({}, {})
    channels: dict[int, dict[str, list[Point]]] = {}
    presets: dict[int, list[Point]] = {}
    channel_start: dict[int, dict[str, Any]] = {}
    for index in sorted({i for _, _, states in held.ticks for i in states}):
        rows = [(tick, states[index]) for tick, _, states in held.ticks if index in states]
        named = drums.get(index, False)
        channels[index] = _over_time(rows, lambda state, named=named: _channel_values(state, drums=named))
        presets[index] = _over_time(rows, lambda state: {"preset": state.get("preset")})["preset"]
        channel_start[index] = _channel_values(first_channels[index], drums=named) if index in first_channels else {}
    made = HeldSeries(held, song, channels, presets, _song_values(first_song) if first_song else {}, channel_start)
    _SERIES.clear()  # one performance's series at a time: the one the song plays now
    _SERIES[key] = made
    return made


def _over_time(rows: list[tuple[int, dict[str, Any]]], values_of: Any) -> dict[str, list[Point]]:
    out: dict[str, list[Point]] = {}
    last_state: Any = None
    last: dict[str, Any] = {}
    for tick, state in rows:
        if state is last_state:
            continue
        values = values_of(state)
        for name, value in values.items():
            if name not in out:
                out[name] = [(0, value)]  # the series covers the song from its start (``spans.from_start``)
            elif value != last.get(name):
                out[name].append((tick, value))
        last_state, last = state, values
    return out


def _number(value: Any) -> Any:
    return int(value) if isinstance(value, bool) else value


def _channel_values(state: dict[str, Any], *, drums: bool) -> dict[str, Any]:
    controllers = state["midiControllers"]
    out: dict[str, Any] = {
        curve_name(CONTROLLER, number, drums=drums): round(controllers[number] / DATA_BYTE_VALUES, 3) for number in DATA_BYTES if number not in RESERVED
    }
    parameters = state["midiParameters"]
    out[curve_name(BEND, None, drums=drums)] = round((parameters["pitchWheel"] - CENTER_14_BIT) / CENTER_14_BIT * parameters["pitchWheelRange"], 3)
    out[curve_name(PRESSURE, None, drums=drums)] = parameters["pressure"]
    for key, value in enumerate(state.get("polyPressures") or ()):
        out[curve_name(KEY_PRESSURE, key, drums=drums)] = value
    out.update({field: _number(value) for field, value in parameters.items() if field not in ("pitchWheel", "pressure")})
    for key, fields in enumerate(state.get("drumParams") or ()):
        out.update({f"drum {key} {field}": _number(value) for field, value in fields.items()})
    return out


def _song_values(song: dict[str, Any]) -> dict[str, Any]:
    parameters = song["midiParameters"]
    out: dict[str, Any] = {"system": parameters["system"]}
    out.update({f"master {field}": _number(value) for field, value in parameters.items() if field != "system"})
    for block, fields in song["effects"].items():
        if isinstance(fields, dict):
            out.update({f"{block} {field}": tuple(value) if isinstance(value, list) else _number(value) for field, value in fields.items()})
        else:
            out[block] = tuple(tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in part.items())) for part in fields)
    return out
