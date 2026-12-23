"""What the engine held, and what the reads take from it: each value the synthesizer holds, over the song.

The held state's types are here, apart from the run that makes them (``bandroom.engine``), so the reads that use them
do no input or output. They are in the engine run's engine-neutral terms (``bandroom/engine/held.mjs``): nothing here
reads an engine's own objects.

Two records come from the engine, kept apart (``Held``): each selection a part makes, as the receiver records it at
the message that made it; and what the engine holds before the song's first message and after each group of messages
it was sent, the song's last group (its End of Track, at the song's end) included. This module names the values and
lists the ticks where each one changes. A value is there from the group after which the engine holds it: None before
that (from tick 0 when the engine does not start with it) and None again from the group after which it no longer holds
it. The engine's parts are its receivers: which parts receive a track's channel is the engine's too (each part's
receive channel, ``receivers``), and can change over the song or be none. A part's controllers are named as clips name
them (``curve_name``) and given on the 0-127 scale with the low byte as a fraction; its pitch wheel is given as a bend
in semitones; both are rounded to three decimal places before the changes are found, so two values that round alike
are one value here and a change between them is not listed (a wheel step is under 0.001 semitone at a bend range under
8.192 semitones). Its other parameters and its drum keys' settings keep the engine's own names and values. Controllers
that choose what a later message changes (bank select, data entry, parameter numbers) and channel mode messages hold
no value of their own and are left out (``RESERVED``). A part's sound is what its last recorded selection gave: the
preset it chose, with the soundfont it came from; that it found none, with the numbers it was asked for; or nothing
before the engine records a selection for the part (``HeldSeries.sound``). A selection is what a new attack on the part
starts with, not what a sounding voice uses.

The engine is run without making samples: what is read is what the receiver decided and holds, never which notes
sound, which voices play, which preset a sounding voice uses or whether anything is heard (``LIMIT``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bandroom.dsl.automation import RESERVED, curve_name
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_PRESSURE, PRESSURE
from bandroom.export.mix import MIX_LEVELS
from bandroom.jsonutil import canonical_json
from bandroom.midi.numbers import EXPRESSION
from bandroom.spans import value_at

if TYPE_CHECKING:
    from bandroom.export.smf import InstrumentUse

Point = tuple[int, Any]  # (tick, value): the value held after the messages of that tick, a span of ``bandroom.spans``

# A soundfont's role in a performance: the default soundfont, or another one an instrument use names.
DEFAULT = "default"
ALTERNATE = "alternate"

BANK_FIELDS = ("id", "soundfont", "sha256", "role", "name")  # what a bank is described by, in order
BANK_ID = {"id": "bank_id"}  # the name a bank's id has where it stands beside a soundfont's or a sound's own fields

# What the reads always show of a part, held or not: its mix levels and expression, by their controllers' order
# (volume, pan, expression, reverb, chorus, delay).
TRACK_ALWAYS = tuple(curve_name(CONTROLLER, number, drums=False) for number in sorted({*MIX_LEVELS.values(), EXPRESSION}))
# What the reads always show of the song, by the start of each name: the system and the GS reverb, chorus, delay and
# equalizer settings.
SONG_ALWAYS = ("system", "gsReverb ", "gsChorus ", "gsDelay ", "gsEq ")
# The name a part's bend range is shown by.
BEND_RANGE = "bend range"

# What the held values are, and are not, said to be: the reads carry this with them.
LIMIT = ("What the synthesizer decided and holds after each group of messages, read without making sound: which notes "
         "sound, which voices play, which preset a sounding voice uses (a voice keeps the one it started with through a "
         "later selection, also when a later note takes it over) and whether anything is heard are not observed.")


@dataclass(frozen=True)
class Bank:
    """A soundfont as a performance loads it: its path inside ``Resources/``, its content and its role there."""

    soundfont: str
    sha256: str
    role: str  # DEFAULT or ALTERNATE
    name: str = field(default="", compare=False)  # the soundfont's own name, to show

    @property
    def id(self) -> str:
        """The bank as the synthesizer holds it and a use binds it: by its path and content (``bank_id``)."""
        return bank_id(self.soundfont, self.sha256)

    def describe(self, fields: tuple[str, ...] = BANK_FIELDS, names: dict[str, str] | None = None) -> dict[str, Any]:
        """The bank as an answer gives it: the ``fields`` chosen, in that order, each under its own name unless
        ``names`` gives it another."""
        return {(names or {}).get(name, name): getattr(self, name) for name in fields}


def bank_id(soundfont: str, sha256: str) -> str:
    """A soundfont's bank as a synthesizer holds it, the one place a bank's id is made: "<path>@<SHA-256>". The same
    content under the same path is one bank wherever it is loaded."""
    return f"{soundfont}@{sha256}"


def sound_mark(soundfont: str, sha256: str, name: str, program: int, bank: int, drums: bool) -> str:
    """The picker's file locator for a selected preset. Here drums means the file's drum bank. A kit the
    synthesizer recognizes in another bank still needs that bank number."""
    return canonical_json([soundfont, sha256, name, program, drums, None if drums else bank])


@dataclass(frozen=True)
class Selection:
    """A selection a part made, as the receiver recorded it where it made it: the schedule message whose delivery made
    it (``index``; -1 for one made before the song's first message) and that message's tick (-1 then), the part, what
    made it select (``cause``, the engine's word for it, such as "program" or "reset"), and the preset it chose by its
    numbers and its bank's id (``sound``: name, program, bank, bank_lsb, drums, drum_kit, bank_id), None when it chose
    none. A preset's ``drums`` is where its soundfont files it (the drum bank: how it is found in the file, what a
    copy or the sound picker looks it up by); ``drum_kit`` is whether the engine takes it as a drum kit, which the
    reads give as its drum status. Its grounds, as recorded: the numbers it was asked for (``request``: program, bank,
    bank_lsb, drums), the ``system`` it selected in, the bank id its source names (``binding``, None for none), and
    the first ``test`` of the search that selected the preset, its ``term`` and ``ground`` (each None when none did)."""

    index: int
    tick: int
    part: int
    cause: str
    sound: dict[str, Any] | None
    request: dict[str, Any]
    system: str
    binding: str | None
    test: str | None
    term: str | None
    ground: str | None


@dataclass(frozen=True)
class Held:
    """What the engine recorded and held over one studio performance."""

    revision: int  # the song's revision the performance was built from
    performance: str | None  # the identity of the performance the engine ran, as it read its banks; None when none
    banks: tuple[Bank, ...] = ()
    # (song-wide state, part states by index) before the song's first message: what the engine starts with
    start: tuple[dict[str, Any], dict[int, dict[str, Any]]] | None = None
    # (tick, song-wide state, part states by index) after each group, in time order, the song's end last; each state in
    # the engine run's terms
    groups: list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]] = field(default_factory=list)
    selections: tuple[Selection, ...] = ()  # every selection a part made, in the order made
    # the instrument use each schedule message makes, by its place in the schedule (None for one that makes none), as
    # the performance this was read for names it
    uses: tuple[InstrumentUse | None, ...] = ()
    unavailable: dict[str, Any] | None = None  # why there is no held state: code, message, hint
    # why the performance itself cannot be played, found while this read loaded its soundfonts (one is missing, cannot
    # be read or changed): the same reason as ``unavailable``, which refuses the playback of the answer it is read
    # for. None when the soundfonts were as the performance names them, and when only the run could not be made or
    # finish (no Node, the engine failed or ran out of time): that leaves the performance playable.
    refused: dict[str, Any] | None = None
    # the tracks whose sound cannot be played, as the performance tells them (``Performance.lacking``: track, track_id,
    # soundfont, code, message): they send the synthesizer nothing, so nothing held is theirs
    lacking: tuple[dict[str, Any], ...] = ()

    def lacking_of(self, track_id: int) -> list[dict[str, Any]]:
        """Why the track ``track_id`` cannot be played (one entry per sound of it that cannot be); empty when it can."""
        return [entry for entry in self.lacking if entry["track_id"] == track_id]


@dataclass(frozen=True)
class HeldSeries:
    """One performance's held values as series (``bandroom.spans``): for each value, spans over the whole song, from
    tick 0 with what the engine holds after the song's first group (None where it holds none), then at every tick it
    changes; what the engine starts with, before the song's first message; and the song's end, where its last group is."""

    held: Held
    song: dict[str, list[Point]]
    parts: dict[int, dict[str, list[Point]]]
    selections: dict[int, list[Point]]  # each part's last selection (``Selection``) at each tick, None before one
    reception: dict[int, list[Point]]  # the channel each part receives (-1 for none)
    song_start: dict[str, Any]
    part_start: dict[int, dict[str, Any]]
    end: int  # the tick of the song's last group: its end

    def bank(self, bank_id: str | None) -> Bank | None:
        """The bank of the performance with this id."""
        return next((bank for bank in self.held.banks if bank.id == bank_id), None)

    def sound(self, selection: Selection | None, *, marked: bool = False) -> dict[str, Any]:
        """Both reads give the selected preset or a null sound with its reason. Only a recorded miss can
        identify the unsuccessful request. Only a preset of a listed bank can carry the picker's mark.
        The kit role and the file's drum bank are independent. Neither identifies a sounding voice."""
        if selection is None:
            return {"sound": None, "sound_reason": {"code": "not_recorded"}}
        chosen = selection.sound
        if chosen is None:
            asked = selection.request
            requested = {key: asked[key] for key in ("program", "bank", "bank_lsb")}
            requested["drum_bank"] = asked["drums"]
            return {"sound": None, "sound_reason": {"code": "no_preset", "requested": requested}}
        out: dict[str, Any] = {key: chosen[key] for key in ("name", "program", "bank", "bank_lsb")}
        out["drums"] = chosen["drum_kit"]
        out["drum_bank"] = chosen["drums"]
        bank = self.bank(chosen.get("bank_id"))
        if bank is not None:  # the bank it came from, by its content: what the sound picker knows a list by
            out.update(bank.describe(("soundfont", "id"), BANK_ID))
            if marked:
                out["mark"] = sound_mark(bank.soundfont, bank.sha256, chosen["name"], chosen["program"], chosen["bank"], chosen["drums"])
        return {"sound": out}

    def sounds(self, part: int, *, marked: bool = False) -> list[Point]:
        """The selection result from tick 0 and wherever it changes, including changes to the reason alone."""
        out: list[Point] = []
        for tick, selection in self.selections.get(part, [(0, None)]):
            _put(out, tick, self.sound(selection, marked=marked))
        return out

    def sound_fields(self, part: int, within: list[Stretch]) -> dict[str, list[Point]]:
        """The same results as individual fields for the performed read. A new preset ends a prior reason."""
        return {name: owned(points, within) for name, points in _over_time({}, self.sounds(part)).items()}

    def receivers(self, channel: int) -> list[Point]:
        """The parts that receive ``channel``, from tick 0 and at every tick they change, as a tuple of part indexes
        (empty: no part receives it there)."""
        changes = sorted({tick for points in self.reception.values() for tick, _ in points})
        out: list[Point] = []
        for tick in changes:
            parts = tuple(part for part, points in sorted(self.reception.items()) if value_at(points, tick) == channel)
            if not out or out[-1][1] != parts:
                out.append((tick, parts))
        return out or [(0, ())]

    def shown(self, part: int | None = None, *, within: list[Stretch] | None = None) -> dict[str, list[Point]]:
        """The values that the reads show, the AI's and the studio's alike, of a part or of the whole song (``part``
        None): those always shown (a part's ``TRACK_ALWAYS``, the song's ``SONG_ALWAYS``), and every other value the
        song moves from where the engine starts, set once or changing. ``within``: a part's values as a track's, only
        in the stretches it receives the track's channel (``owned``), and a value is shown when it moves there."""
        always = (lambda name: name.startswith(SONG_ALWAYS)) if part is None else (lambda name: name in TRACK_ALWAYS)
        return self._selected(part, lambda name, points, first: always(name) or _moves(points, first), within)

    def moved(self, part: int | None = None) -> list[str]:
        """The values the song moves from where the engine starts, at any point: a part's, or the song-wide ones."""
        return list(self._selected(part, lambda _, points, first: _moves(points, first)))

    def _selected(self, part: int | None, keep: Callable[[str, list[Point], Any], bool], within: list[Stretch] | None = None) -> dict[str, list[Point]]:
        """The series of a part, or the song-wide ones (``part`` None), that ``keep`` takes, given each one's name,
        points (``within`` those stretches only) and the value the engine starts it with (None when it starts without
        it)."""
        points, start = (self.song, self.song_start) if part is None else (self.parts.get(part, {}), self.part_start.get(part, {}))
        out: dict[str, list[Point]] = {}
        for name, values in points.items():
            values = values if within is None else owned(values, within)
            if keep(name, values, start.get(name)):
                out[name] = values
        return out


Stretch = tuple[int, int]  # [start, end) ticks: where a part receives a track's channel (``bandroom.core.views.track_held``)


def owned(points: list[Point], stretches: list[Stretch]) -> list[Point]:
    """A part's series as a track's: within each stretch where the part receives the track's channel, the value held
    at the stretch's start (it is the track's from there, even when it is the value held before) and each change inside
    it; nothing outside them, where the part's values are its own and not the track's. Both reads take this one
    projection."""
    out: list[Point] = []
    for start, end in stretches:
        out.append((start, value_at(points, start)))
        out.extend(point for point in points if start < point[0] < end)
    return out


def _moves(points: list[Point], first: Any) -> bool:
    """Whether a series holds, at any point, another value than the one the engine starts it with."""
    return any(value != first for _, value in points)


_SERIES: dict[str, HeldSeries] = {}


def series(held: Held) -> HeldSeries:
    """The held values of a performance as series."""
    key = str(held.performance)
    kept = _SERIES.get(key)
    if kept is not None and kept.held.groups is held.groups and kept.held.uses == held.uses:
        return kept
    first_song, first_parts = held.start or ({}, {})
    song_start = _song_values(first_song) if first_song else {}
    song = _over_time(song_start, _rows([(tick, song) for tick, song, _ in held.groups], _song_values))
    parts: dict[int, dict[str, list[Point]]] = {}
    selections: dict[int, list[Point]] = {}
    reception: dict[int, list[Point]] = {}
    part_start: dict[int, dict[str, Any]] = {}
    for index in sorted({*first_parts, *(i for _, _, states in held.groups for i in states)}):
        states = [(tick, states[index]) for tick, _, states in held.groups if index in states]
        first = first_parts.get(index)
        part_start[index] = _part_values(first) if first is not None else {}
        parts[index] = _over_time(part_start[index], _rows(states, _part_values))
        receives = {_RECEIVES: first["receives"]} if first is not None else {}
        reception[index] = _over_time(receives, _rows(states, lambda state: {_RECEIVES: state["receives"]})).get(_RECEIVES, [(0, None)])
        made: list[Point] = [(0, None)]
        for selection in held.selections:  # the last one made on each tick; one made before the first message at 0
            if selection.part == index:
                _put(made, max(selection.tick, 0), selection)
        selections[index] = made
    end = held.groups[-1][0] if held.groups else 0
    made_series = HeldSeries(held, song, parts, selections, reception, song_start, part_start, end)
    _SERIES.clear()  # one performance's series at a time: the one the song plays now
    _SERIES[key] = made_series
    return made_series


_RECEIVES = "receives"  # a part's receive channel: its reception (``HeldSeries.receivers``), not a value it shows


def _rows(states: list[tuple[int, Any]], values_of: Callable[[Any], dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Each group's values, from its state (a state the group left as it was is the row before's object: read once)."""
    out: list[tuple[int, dict[str, Any]]] = []
    last: Any = None
    for tick, state in states:
        out.append((tick, out[-1][1] if out and state is last else values_of(state)))
        last = state
    return out


def _over_time(start: dict[str, Any], rows: list[tuple[int, dict[str, Any]]]) -> dict[str, list[Point]]:
    """Each value as a series: from tick 0 with what the engine starts with (None for a value it starts without),
    then at the tick of each group after which it holds another value; None from the group after which it no longer
    holds it. A value a group gives on tick 0 is the one held at tick 0."""
    out: dict[str, list[Point]] = {name: [(0, value)] for name, value in start.items()}
    last = start
    for tick, values in rows:
        if values is last:
            continue
        for name, value in values.items():
            if name not in out:
                out[name] = [(0, None)]
            if value != last.get(name, _ABSENT):
                _put(out[name], tick, value)
        for name in last.keys() - values.keys():  # a value the part no longer holds (a drum key's, once it is not a drum part)
            _put(out[name], tick, None)
        last = values
    return out


_ABSENT = object()


def _put(points: list[Point], tick: int, value: Any) -> None:
    """A series' value from ``tick`` on: it replaces a value given on the same tick, and is no change where it is the
    value already held."""
    if points and points[-1][0] == tick:
        points.pop()
    if not points or points[-1][1] != value:
        points.append((tick, value))


def _number(value: Any) -> Any:
    return int(value) if isinstance(value, bool) else value


def _part_values(state: dict[str, Any]) -> dict[str, Any]:
    """A part's held values, its key values named as drum numbers while it is a drum part."""
    drums = state["rhythmic"]
    out: dict[str, Any] = {
        curve_name(CONTROLLER, number, drums=drums): round(value, 3) for number, value in enumerate(state["controllers"]) if number not in RESERVED
    }
    out[curve_name(BEND, None, drums=drums)] = round(state["bend"], 3)
    out[BEND_RANGE] = state["bend_range"]
    out[curve_name(PRESSURE, None, drums=drums)] = state["pressure"]
    for key, value in enumerate(state["key_pressures"]):
        out[curve_name(KEY_PRESSURE, key, drums=drums)] = value
    out.update({name: _number(value) for name, value in state["parameters"].items()})
    for key, fields in enumerate(state.get("drum_keys") or ()):
        out.update({f"drum {key} {name}": _number(value) for name, value in fields.items()})
    return out


def _song_values(song: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"system": song["system"]}
    out.update({f"master {name}": _number(value) for name, value in song["master"].items()})
    for block, fields in song["effects"].items():
        if isinstance(fields, dict):
            out.update({f"{block} {name}": tuple(value) if isinstance(value, list) else _number(value) for name, value in fields.items()})
        else:
            out[block] = tuple(tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in part.items())) for part in fields)
    return out
