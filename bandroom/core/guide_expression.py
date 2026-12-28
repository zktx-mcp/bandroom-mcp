"""Expression read from the guide: what a write asks to be taken from what the guide plays (``from_guide``), as the values
it is then written with.

It is read once, when it is written: what is kept is the values, each as any other is (``core.expression``), and none
says where it came from. What the guide plays is what the reads show of it: a note's velocity as the melody has it, and
the values the engine holds for the guide's track over the note sung (``core.held``, the read
``get_state(detail='performed')``), so what the notes of a clip, an occurrence, a reset or a message of the song left it
at is what is read. A value held steps where it changes, and is kept so: no line is guessed between two steps.

A source is named as the reads name it: ``velocity``; ``bend``, the key's own while it has one and the channel's else;
``pressure``; ``key_pressure``, of the key the note plays; or a controller. The levels of the track's mix are none: they
are the guide's place in the mix, not its playing. What a source's values are for a control is the writer's to say
(``map``: [value held, value written] pairs, straight between them, the ends held); a bend alone needs no map for
``bend``, being the same pitch. Two sources of one line are added.

Where the engine holds no one value to read (the guide has no channel, its sound cannot be played, no part receives it,
or parts that do hold different values), the write is refused with why: nothing is taken for the value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.core.expression import CLEAR, COLOR, COLORS, CURVES, EACH, LEVELS, NAMING, SOURCE, Range, SungNotes, as_kept, items_of, named, sung_notes
from bandroom.core.held import Held, HeldSeries, Point, owned
from bandroom.core.placed import PlacedNote
from bandroom.core.state import track_names_by_id
from bandroom.core.tool_input import refuse_unknown
from bandroom.core.views import held_series, track_held
from bandroom.dsl.automation import CONTROLLER_NAMES, MIX_CONTROLLERS, RESERVED, curve_name
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_BEND, KEY_PRESSURE, PRESSURE
from bandroom.errors import BandroomError, require
from bandroom.export.smf import Sending, sending
from bandroom.jsonutil import decimal_whole, is_number, whole_range
from bandroom.midi.numbers import CENTS_PER_SEMITONE, DATA_BYTE_MAX
from bandroom.spans import value_at

VELOCITY = "velocity"
ACCENT = "accent"
SOURCES = (VELOCITY, BEND, PRESSURE, KEY_PRESSURE)  # and the controllers, by their names in the reads
_AT_MOST = 2  # sources added into one line
_HINT = ('Nothing was written. For example {"from_guide": {"source": "expression", "map": [[0, -240], [100, 0], [127, 40]]}}, or {"from_guide": "bend"} '
         "for bend. get_state(detail='performed') shows what the guide holds, get_state(detail='melody') its notes' velocities.")


@dataclass(frozen=True)
class _Source:
    """One source of a line: its name in the reads, and what its values are for the control (None: a bend's own cents)."""

    name: str
    map: tuple[tuple[float, float], ...] | None

    def of(self, value: float) -> float:
        """What the control is given for a value of the source."""
        if self.map is None:
            return value * CENTS_PER_SEMITONE
        before = self.map[0]
        for at, given in self.map:
            if value <= at:
                return given if at == before[0] else before[1] + (given - before[1]) * (value - before[0]) / (at - before[0])
            before = (at, given)
        return before[1]


def _asks(value: Any) -> bool:
    return isinstance(value, dict) and SOURCE in value


def _asked(item: dict[str, Any]) -> dict[Any, Any]:
    """The controls of an item to read from the guide, a voice color's line as (``COLORS``, its name)."""
    out: dict[Any, Any] = {name: value for name, value in item.items() if name not in (*NAMING, CLEAR) and _asks(value)}
    if isinstance(item.get(COLORS), dict) and COLORS not in out:
        out.update({(COLORS, color): value for color, value in item[COLORS].items() if _asks(value)})
    return out


def reads_held(p: dict[str, Any]) -> bool:
    """Whether a write asks for values the engine holds for the guide, so they are read before it."""
    sources = [value[SOURCE] for item in items_of(p) for value in _asked(item).values()]
    return any(source != VELOCITY for given in sources for one in (given if isinstance(given, list) else [given])
               for source in [one.get("source") if isinstance(one, dict) else one])


def resolved(state: dict[str, Any], held: Held | None, name: str, p: dict[str, Any]) -> dict[str, Any]:
    """A write of the vocal track ``name``'s expression with everything it takes from the guide as the values it is now,
    one for each note its item names (``EACH``). ``held``: what the engine holds over the song of this very state (None
    when nothing written asks for it: ``reads_held``)."""
    given = items_of(p)
    if not any(_asked(item) for item in given):
        return p
    items, sings, decided = [], None, sending(state)
    for i, item in enumerate(given):
        asked = _asked(item)
        if asked and "not_sung" not in item:  # what is kept for a note not sung takes no value: the write refuses it
            where = f"notes[{i}]"
            sings = sings or sung_notes(state, decided, name, p.get("melody"))
            guide = _Guide(state, decided, held, sings)
            numbers, _ = named(item, sings, where=where)
            item = dict(item)
            for control, value in asked.items():
                at = f"{where}.{'.'.join(control) if isinstance(control, tuple) else control}"
                within, sources = _range(control, where=at), _sources(control, value, where=at)
                lines = {EACH: [guide.line(sources, number, within, control, where=at) for number in numbers]}
                item.update({COLORS: {**item[COLORS], control[1]: lines}} if isinstance(control, tuple) else {control: lines})
        items.append(item)
    return {**p, "notes": items}


def _range(control: Any, *, where: str) -> Range:
    if isinstance(control, tuple):
        return COLOR
    require(control in CURVES or control == ACCENT, "BAD_EXPRESSION", f"{control} cannot be read from the guide", where=where,
            hint=f"Nothing was written. {SOURCE} gives {', '.join(CURVES)}, a line of colors, and accent.")
    return CURVES[control] if control in CURVES else LEVELS[ACCENT]


def _sources(control: Any, value: dict[str, Any], *, where: str) -> list[_Source]:
    refuse_unknown(value, (SOURCE,), "BAD_EXPRESSION", "fields", where=where, takes=f" beside {SOURCE}")
    given = value[SOURCE] if isinstance(value[SOURCE], list) else [value[SOURCE]]
    require(1 <= len(given) <= _AT_MOST, "BAD_EXPRESSION", f"{SOURCE} takes one source, or two that are added", where=where, hint=_HINT)
    out = []
    for one in given:
        if one == BEND and control == BEND:
            out.append(_Source(BEND, None))
            continue
        require(isinstance(one, dict) and "map" in one and "source" in one, "BAD_EXPRESSION", "A source is given with what its values are for the control (source, map)", where=where, hint=_HINT)
        refuse_unknown(one, ("source", "map"), "BAD_EXPRESSION", "source fields", where=where, takes="; it takes source and map")
        name = _source_name(one["source"], where=where)
        require(control != ACCENT or name == VELOCITY, "BAD_EXPRESSION", "An accent is one level for the note: it is read from its velocity", where=where, hint=_HINT)
        out.append(_Source(name, _map(one["map"], where=where)))
    return out


def _source_name(source: Any, *, where: str) -> str:
    """A source by its name in the reads (a controller also by its number: "cc 11" is "expression")."""
    if source in SOURCES:
        return source
    number = CONTROLLER_NAMES.get(source) if isinstance(source, str) else None
    if number is None and isinstance(source, str) and source.startswith("cc "):
        number = decimal_whole(source[3:])
    require(number is not None and number <= DATA_BYTE_MAX and number not in RESERVED, "BAD_EXPRESSION", f"The guide holds nothing by the name {source!r}", where=where,
            hint=f"Nothing was written. A source is {', '.join(SOURCES)}, or a controller as the reads name it (expression, breath, cc 3).")
    require(number not in MIX_CONTROLLERS.values(), "BAD_EXPRESSION", f"{curve_name(CONTROLLER, number, drums=False)} is a level of the guide's mix, not of its playing", where=where,
            hint="Nothing was written. The mix of the vocal track is its own (set_track).")
    return curve_name(CONTROLLER, number, drums=False)


def _map(given: Any, *, where: str) -> tuple[tuple[float, float], ...]:
    require(isinstance(given, list) and len(given) >= 2 and all(isinstance(pair, list) and len(pair) == 2 and all(is_number(n) for n in pair) for pair in given)
            and all(a[0] < b[0] for a, b in zip(given, given[1:])), "BAD_EXPRESSION",
            "'map' must be two pairs or more, [value held, value written], each held value higher than the one before", where=where, hint=_HINT)
    return tuple((held, written) for held, written in given)


@dataclass(frozen=True)
class _Guide:
    """The guide as a write reads it: the state it plays in, what the engine holds for it, and the notes sung on it."""

    state: dict[str, Any]
    decided: Sending
    held: Held | None
    sings: SungNotes

    def line(self, sources: list[_Source], number: int, within: Range, control: Any, *, where: str) -> Any:
        """What the sources give a control over a note: one value, or steps, as a write gives them."""
        note = self.sings.notes[number]
        parts = [(source, self._values(source.name, number, note, where=where)) for source in sources]
        steps: list[tuple[int, int]] = []
        for tick in sorted({at for _, values in parts for at, _ in values}):
            value = round(sum(source.of(value_at(values, tick)) for source, values in parts))
            require(within[0] <= value <= within[1], "BAD_EXPRESSION", f"What the guide holds in note {number} gives {value}, and {where} must be {whole_range(*within)}", where=where,
                    hint="Nothing was written. The map says what each value held is for the control.")
            if not steps or steps[-1][1] != value:
                steps.append((tick - note.start, value))
        if control == ACCENT:
            return steps[0][1]
        points = [[0, steps[0][1]]]
        for (_, before), (tick, value) in zip(steps, steps[1:]):
            if points[-1][0] < tick - 1:
                points.append([tick - 1, before])
            points.append([tick, value])
        if points[-1][0] < note.end - note.start:
            points.append([note.end - note.start, steps[-1][1]])
        return as_kept(points)

    def _values(self, name: str, number: int, note: PlacedNote, *, where: str) -> list[Point]:
        """A source's values over a note, from its start and wherever they change before its end."""
        if name == VELOCITY:
            return [(note.start, note.note.velocity)]
        played, channel = self._played(where=where)
        over = [(note.start, note.end)]
        receivers = owned(track_held(played, channel)[0], over)
        series = {part: [owned(points, over) for points in self._series(played, part, name, note.pitch)] for _, there in receivers for part in there}
        out: list[Point] = []
        for tick in sorted({tick for points in (receivers, *(points for of_part in series.values() for points in of_part)) for tick, _ in points}):
            now = {next((value for points in series[part] if (value := value_at(points, tick)) is not None), None) for part in value_at(receivers, tick)}
            why = "no part of the synthesizer receives it" if not now else "the parts that receive it hold different values" if len(now) > 1 else \
                "the engine holds no such value" if None in now else None
            if why is not None:
                raise self._unread(f"{name} cannot be read from the guide in note {number}: {why}", where=where)
            out.append((tick, now.pop()))
        return out

    @staticmethod
    def _series(played: HeldSeries, part: int, name: str, key: int) -> list[list[Point]]:
        """Where a part's values for a source are, the first that holds one at a tick first: a key's own bend before the
        channel's. A drum part's keys are named by their numbers."""
        keyed = {BEND: KEY_BEND, KEY_PRESSURE: KEY_PRESSURE}.get(name)
        names = [curve_name(keyed, key, drums=drums) for drums in (False, True)] if keyed else []
        held = played.parts.get(part, {})
        return [held[one] for one in (*names, *([name] if name != KEY_PRESSURE else [])) if one in held]

    def _played(self, *, where: str) -> tuple[HeldSeries, int]:
        """What the engine holds over the song and the guide's channel, or why nothing it holds is the guide's."""
        guide = track_names_by_id(self.state)[self.sings.guide]
        held = self.held
        if held is None or held.unavailable is not None:
            because = f": {held.unavailable['message']}" if held is not None else ""
            raise self._unread(f"What the engine holds for {guide} could not be read{because}", where=where)
        if lacking := held.lacking_of(self.sings.guide):
            raise self._unread(f"{guide} plays nothing the engine holds: {lacking[0]['message']}", where=where)
        channel = self.decided.tracks[guide].channel
        if channel is None:
            raise self._unread(f"{guide} has no channel, so the engine holds nothing for it", where=where)
        played = held_series(held)
        assert played is not None  # there is a held state
        return played, channel

    @staticmethod
    def _unread(message: str, *, where: str) -> BandroomError:
        return BandroomError("BAD_EXPRESSION", message, where=where, hint="Nothing was written. Points written from what the guide's clip says (get_state(detail='clip')) need nothing of the engine.")
