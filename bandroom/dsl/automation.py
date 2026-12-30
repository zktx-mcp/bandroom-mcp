"""Automation in a notes clip: what changes over time while notes sound, one curve each.

A clip gives a few points; the export fills in between them::

    "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 110, "smooth"], ["3:1:0", 90]], "shape": "linear"}],
    "bend": [{"points": [["1:1:0", -1.0], ["1:1:120", 0]]}],
    "key_bend": [{"pitch": "E4", "points": [["1:1:0", 0], ["1:2:0", 2]]}],
    "pressure": [{"points": [["1:3:0", 0], ["1:4:0", 90]]}],
    "key_pressure": [{"pitch": "C4", "points": [["1:1:0", 0], ["1:2:0", 70]]}],
    "parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 64], ["2:1:0", 90]]}]

A curve goes to its track's channel, or to the ``port`` and ``channel`` it names. A clip has one curve of one thing for
each port and channel it writes.

Positions are ``bar:beat:tick`` from the start of the section, like notes.
Controller and pressure values are 0-127; bend values are semitones, of the
whole channel (``bend``) or of one key (``key_bend``, which only the engine
plays: MIDI has no message for it); a parameter's value runs up to 127 and 127/128 (``MAX_IN_128THS``): its whole
part is the data entry MSB, a fraction adds the LSB in 128ths. One fraction in a parameter's curve sends the LSB with
every value of it, filled-in ones too, and so does ``"fine": true``. A point may name the shape of the move to the next point;
otherwise (left out, or null) the curve's ``shape`` applies. A fourth item, a whole number, is the point's order among
what the track sends at its tick (``TICK_ORDER``).

An object among the points is a cut move (``clip_fields.CUT_FIELDS``): the part of a move between two points that a copied
range of bars holds, evaluated on the move's own line from where it started (``Move``).
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from math import copysign
from typing import Any, NamedTuple

from bandroom.dsl.compile_notes import Place
from bandroom.dsl.clip_fields import (
    BEND, BENDS, CONTROLLER, CURVES, CUT_FIELDS, FINE, FOLLOWS, KEY_BEND, KEY_PRESSURE, KEYED, PARAMETER, PRESSURE, ROUTE_FIELDS, Route, clip_curves, point_position, written_route,
)
from bandroom.dsl.parse import TICK_ORDER, Grid, parse_pitch, parse_route, parse_tick_order, pitch_name, section_tick
from bandroom.core.tool_input import refuse_unknown
from bandroom.errors import BandroomError, NotPlayedError
from bandroom.jsonutil import is_number, is_whole, whole_range
from bandroom.spans import kept_part, steps_between
from bandroom.midi.numbers import (
    BREATH, CENTS_PER_SEMITONE, CENTER_14_BIT, CHORUS, DATA_BYTE_MAX, DATA_BYTE_MIN, DELAY, EXPRESSION, LEGATO, MAX_IN_128THS, MODE_RANGE, MODULATION, NULL_PARAMETER, PAN, PORTAMENTO,
    PORTAMENTO_TIME, REVERB, SELECTING, SOFT, SOSTENUTO, SOUND_CONTROLLERS, SUSTAIN, VOLUME, data_entry_in_128ths, join_14_bit, rounded_within,
    split_14_bit,
)

# The controllers Bandroom names, in order: (name, number, whether it is one of a track's mix levels). The one
# declaration of them: a clip may use the names instead of numbers, both directions are read from here
# (``CONTROLLER_NAMES``, ``curve_name``), and so are a track's mix levels and their order (``MIX_CONTROLLERS``, which
# ``export.mix.MIX_LEVELS`` reads).
CONTROLLERS: tuple[tuple[str, int, bool], ...] = (
    ("modulation", MODULATION, False),
    ("breath", BREATH, False),
    ("portamento_time", PORTAMENTO_TIME, False),
    ("volume", VOLUME, True),
    ("pan", PAN, True),
    ("expression", EXPRESSION, False),
    ("sustain", SUSTAIN, False),
    ("portamento", PORTAMENTO, False),
    ("sostenuto", SOSTENUTO, False),
    ("soft", SOFT, False),
    ("legato", LEGATO, False),
    *zip(("resonance", "release", "attack", "brightness", "decay", "vibrato_rate", "vibrato_depth", "vibrato_delay"), SOUND_CONTROLLERS, (False,) * 8, strict=True),
    ("reverb", REVERB, True),
    ("chorus", CHORUS, True),
    ("delay", DELAY, True),
)
CONTROLLER_NAMES = {name: number for name, number, _ in CONTROLLERS}
MIX_CONTROLLERS = {name: number for name, number, mix in CONTROLLERS if mix}
_NAME_OF_CONTROLLER = {number: name for name, number in CONTROLLER_NAMES.items()}
# Controllers a clip may not write: bank select, data entry and parameter numbers, channel mode messages. The export writes
# them from the instrument, the track's tuning and bend range, the clip's parameters and the track's mode messages; a
# track's ``channel_messages`` send a single one of the first two.
RESERVED = {*SELECTING, *MODE_RANGE}
# The shapes a move from a point to the next may take, by name, with how far the move has gone at each fraction of
# the way, filled in between the points (``sample``): a straight line, a hold until the next point (not filled in), or
# one that starts and ends gently (smoothstep).
_MOVES: dict[str, Callable[[float], float] | None] = {"linear": lambda x: x, "step": None, "smooth": lambda x: x * x * (3 - 2 * x)}
SHAPES = tuple(_MOVES)
# The widest bend range a MIDI file can set (RPN 0: data entry MSB in semitones, 0-127, LSB in cents, 0-99).
MAX_BEND_RANGE = DATA_BYTE_MAX + (CENTS_PER_SEMITONE - 1) / CENTS_PER_SEMITONE
DEFAULT_BEND_RANGE = 2


def bend_range_of(track: dict[str, Any]) -> int | float:
    """How far a track's full bend reaches, in semitones: its own bend range, else the default."""
    return track.get("bend_range", DEFAULT_BEND_RANGE)


def curve_name(kind: str, number: int | None, *, drums: bool) -> str:
    """The one name of a curve, the same in tool results and in the studio: "expression", "cc 3", "bend", "pressure",
    "key_pressure C5" or "key_bend C5" (a drum number on a drum track), "nrpn 1:32"."""
    if kind == CONTROLLER:
        return _NAME_OF_CONTROLLER.get(number, f"cc {number}")
    if kind in KEYED:
        return f"{kind} {number if drums else pitch_name(number)}"
    if kind == PARAMETER:
        msb, lsb = split_14_bit(number)
        return f"nrpn {msb}:{lsb}"
    return kind


def named_route(route: Route) -> str:
    named = " ".join(f"{field} {value}" for field, value in zip(ROUTE_FIELDS, route, strict=True) if value is not None)
    return f" ({named})" if named else ""


# How far apart the filled-in values are, in ticks (480 per quarter note).
CONTROLLER_STEP = 20
BEND_STEP = 10


# The kinds of curve (``clip_fields``), in the order a clip's compiled curves are listed and sent; the order a clip's
# fields are read in is ``CURVES``'.
CURVE_KINDS = (CONTROLLER, BEND, KEY_BEND, PRESSURE, KEY_PRESSURE, PARAMETER)


class Move(NamedTuple):
    """A cut move (``clip_fields.CUT_FIELDS``): where the move started and the value there, and where it was going and
    the value there, in ticks from the point that holds it; and how many ticks from there on are kept."""

    start: int  # 0 or before the point
    start_value: float
    target: int  # after the point
    target_value: float
    ticks: int  # up to ``target``


class Point(NamedTuple):
    """A point of a compiled curve: its tick from the section's start, its value (of a cut move: the move's own there),
    the shape of the move from it on, its index in the curve's written 'points' list, so a point stays the one written,
    its order among what the track sends at its tick, and the cut move it holds (None for a point as written)."""

    tick: int
    value: float
    shape: str
    index: int
    tick_order: int = TICK_ORDER
    cut: Move | None = None


@dataclass(frozen=True)
class Curve:
    kind: str  # one of ``CURVE_KINDS``
    number: int | None  # the controller number, the pitch for key pressure and key bend, the NRPN number (MSB * 128 + LSB) for a parameter
    points: tuple[Point, ...]  # in the order they take effect: by tick, then ``tick_order``, then as written
    place: Place | None = None  # its place in the clip it was compiled from
    fine: bool = False  # a parameter curve that says it is (``clip_fields.FINE``) or has a fraction somewhere: it sends the data entry LSB as well
    route: Route = FOLLOWS  # the port and channel it names

    @property
    def step(self) -> int:
        """How far apart its filled-in values are, in ticks."""
        return BEND_STEP if self.kind in BENDS else CONTROLLER_STEP


def controller_number(value: Any, *, where: str) -> int:
    if isinstance(value, str) and value in CONTROLLER_NAMES:
        return CONTROLLER_NAMES[value]
    if is_whole(value, DATA_BYTE_MIN, DATA_BYTE_MAX):
        return value
    raise BandroomError(
        "COMPILE_ERROR",
        f"Unknown controller {value!r}",
        where=where,
        hint=f"Use a controller number, {whole_range(DATA_BYTE_MIN, DATA_BYTE_MAX)}, or one of: {', '.join(CONTROLLER_NAMES)}.",
    )


def _curve_controller(value: Any, *, where: str) -> int:
    """A controller a clip may write. A target can also name one reserved for a track's messages."""
    number = controller_number(value, where=where)
    if number in RESERVED:
        raise BandroomError(
            "COMPILE_ERROR",
            f"Controller {number} cannot be written in a clip (bank select, data entry, parameter numbers and channel mode messages are reserved)",
            where=where,
            hint="Bank select comes with the instrument; tuning and bend range are track settings; NRPN values go in the clip's "
            "'parameters'; channel mode messages are the track's 'mode_messages' (get_guide('automation')).",
        )
    return number


def parse_curves(clip: dict[str, Any], grid: Grid, section_ticks: int, *, where: str) -> tuple[list[Curve], list[tuple[Place, NotPlayedError]]]:
    """Validate the clip's automation and give its curves on the section's grid, and the points kept but not played:
    each by its place in the clip with the error a write of it gives. A curve holds every point the grid has a place
    for, kept ones too (past the section's end, the grid goes on): what plays of it is decided where it is played.
    Raises COMPILE_ERROR pointing at the wrong part."""
    out: list[Curve] = []
    kept: list[tuple[Place, NotPlayedError]] = []
    for field, form in CURVES.items():
        low, high, values = _VALUES[field]
        if not isinstance(clip.get(field, []), list):
            raise BandroomError("COMPILE_ERROR", f"'{field}' must be a list of curves", where=f"{where}.{field}", hint=f"For example [{form.example}].")
        seen: set[tuple[Any, ...]] = set()
        for i, item in clip_curves(clip, field):
            place = Place(field, i)
            at = f"{where}.{place.path}"
            if not isinstance(item, dict):
                raise BandroomError("COMPILE_ERROR", "Each curve must be an object", where=at, hint=f"For example {form.example}.")
            _no_unknown(item, {"points", "shape", *ROUTE_FIELDS, *([form.key] if form.key is not None else []), *([FINE] if form.kind == PARAMETER else [])}, where=at)
            if not isinstance(item.get(FINE, False), bool):
                raise BandroomError("COMPILE_ERROR", f"'{FINE}' must be true or false, got {item[FINE]!r}", where=f"{at}.{FINE}",
                                    hint="true sends the data entry LSB (CC38) with every value of the curve; a fraction in any of its values does too.")
            route = parse_route(item, code="COMPILE_ERROR", where=at)
            identity = curve_identity(field, item, where=f"{at}.{form.key}")
            if identity in seen:
                what = field if form.key is None else f"{form.key} {item.get(form.key)!r}"
                raise BandroomError("COMPILE_ERROR", f"{what} has two curves for one channel in this clip", where=at,
                                    hint="Put all its points in one curve, or name the other channel each goes to (port, channel).")
            seen.add(identity)
            number = identity[1]
            step = BEND_STEP if form.kind in BENDS else CONTROLLER_STEP
            points = _points(item, grid, section_ticks, low, high, values, step, where=at, kept=kept, place=place)
            if points:
                fine = form.kind == PARAMETER and (item.get(FINE, False) or any(
                    value != int(value) for point in points for value in ((point.value,) if point.cut is None else (point.cut.start_value, point.cut.target_value))))
                out.append(Curve(form.kind, number, points, place, fine, route))
    return sorted(out, key=lambda curve: CURVE_KINDS.index(curve.kind)), kept


def curve_number(field: str, curve: dict[str, Any], *, where: str) -> int | None:
    """What a curve of a clip's ``field`` moves, as a number: the controller, the pitch, the NRPN (MSB * 128 + LSB); None
    for ``bend`` and ``pressure``, which move their whole channel."""
    key = CURVES[field].key
    return None if key is None else _NUMBER_OF[key](curve.get(key), where=where)


def curve_identity(field: str, curve: dict[str, Any], *, where: str) -> tuple[str, int | None, Route]:
    """Which curve of a clip a written one is, whatever its place in its list: its field, what it moves (``curve_number``)
    and the port and channel it names. One that names none is the track's own wherever the track goes, so it is told from
    one that names the track's channel itself."""
    return field, curve_number(field, curve, where=where), written_route(curve)


def _nrpn_number(value: Any, *, where: str) -> int:
    """An NRPN as [MSB, LSB] (CC99, CC98), each 0-127: MSB * 128 + LSB."""
    ok = isinstance(value, list) and len(value) == 2 and all(is_whole(v, DATA_BYTE_MIN, DATA_BYTE_MAX) for v in value)
    if not ok or tuple(value) == NULL_PARAMETER:
        raise BandroomError(
            "COMPILE_ERROR",
            f"An NRPN is [MSB, LSB], each {whole_range(DATA_BYTE_MIN, DATA_BYTE_MAX)}, and not {list(NULL_PARAMETER)} (which selects none), got {value!r}",
            where=where,
            hint="For example [1, 32] for the GS filter cutoff, or [26, 38] for the level of drum note 38.",
        )
    return join_14_bit(*value)


def _no_unknown(item: dict[str, Any], allowed: set[str], *, where: str) -> None:
    refuse_unknown(item, allowed, "COMPILE_ERROR", "fields", where=where, hint=f"A curve takes: {', '.join(sorted(allowed))}.")


DEFAULT_SHAPE = "linear"  # how a curve moves from a point to the next when it gives no shape


def curve_shape(curve: dict[str, Any]) -> Any:
    """The shape a written curve gives its points that give none of their own."""
    return curve.get("shape", DEFAULT_SHAPE)


def _shape(shape: Any, *, where: str) -> str:
    if shape not in SHAPES:
        raise BandroomError("COMPILE_ERROR", f"Unknown shape {shape!r}", where=where, hint=f"Use one of: {', '.join(SHAPES)}.")
    return shape


# Whether a curve's values are whole numbers, and the hint for a value that does not fit.
WHOLE = (True, "Use a whole number in the range.")
SEMITONES = (False, "Bends are in semitones within the bend range; decimals are fine.")
DATA_ENTRY = (False, f"NRPN values run 0 to {MAX_IN_128THS}: the whole part is the data entry MSB, a fraction adds the LSB in 128ths (64.5 is MSB 64, LSB 64).")


# The values of each automation field's curves (``CURVES``): their range, and whether they are whole numbers with the
# hint for one that does not fit.
_VALUES: dict[str, tuple[float, float, tuple[bool, str]]] = {
    "controllers": (DATA_BYTE_MIN, DATA_BYTE_MAX, WHOLE),
    "key_pressure": (DATA_BYTE_MIN, DATA_BYTE_MAX, WHOLE),
    "parameters": (DATA_BYTE_MIN, MAX_IN_128THS, DATA_ENTRY),  # the MSB, and the LSB in 128ths (``midi_value``)
    "bend": (-MAX_BEND_RANGE, MAX_BEND_RANGE, SEMITONES),
    "key_bend": (-MAX_BEND_RANGE, MAX_BEND_RANGE, SEMITONES),
    "pressure": (DATA_BYTE_MIN, DATA_BYTE_MAX, WHOLE),
}
# What turns a curve's key (``CurveField.key``) into the number the curve moves.
_NUMBER_OF: dict[str, Callable[..., int]] = {"controller": _curve_controller, "pitch": parse_pitch, "nrpn": _nrpn_number}


def _points(
    item: dict[str, Any], grid: Grid, section_ticks: int, low: float, high: float, values: tuple[bool, str], step: int, *, where: str, kept: list[tuple[Place, NotPlayedError]], place: Place
) -> tuple[Point, ...]:
    """The curve's points that the section's grid has a place for, in the order they take effect. The points past
    the section's end (``section_ticks``) and those the grid has no place for are added to ``kept``, by their place in
    the clip (the curve's ``place`` and the point's index); only the first are in the curve."""
    default = _shape(curve_shape(item), where=f"{where}.shape")
    points = item.get("points")
    if not isinstance(points, list) or not points:
        raise BandroomError("COMPILE_ERROR", "A curve needs a non-empty 'points' list", where=f"{where}.points", hint='Give [position, value] pairs, like [["1:1:0", 60], ["2:1:0", 110]].')

    def checked(value: Any, at: str) -> float:
        whole, hint = values
        if not (is_whole if whole else is_number)(value, low, high):
            takes = whole_range(low, high) if whole else f"a number from {low} to {high}"
            raise BandroomError("COMPILE_ERROR", f"The value must be {takes}, got {value!r}", where=at, hint=hint)
        return value

    out: list[Point] = []
    for i, point in enumerate(points):
        at = f"{where}.points[{i}]"
        if isinstance(point, dict):
            cut, given, given_order = _cut(point, checked, where=at), point.get("shape"), point.get("tick_order")
        elif isinstance(point, (list, tuple)) and 2 <= len(point) <= 4:
            cut, (given, given_order) = None, (*point[2:], None, None)[:2]
        else:
            raise BandroomError("COMPILE_ERROR", "Each point must be [position, value], [position, value, shape] or [position, value, shape, tick_order]", where=at,
                                hint='For example ["2:1:0", 90], ["2:1:0", 90, "smooth"] or ["2:1:0", 90, null, 1].')
        shape = default if given is None else _shape(given, where=f"{at}.shape" if cut else f"{at}[2]")
        if cut is not None and _MOVES[shape] is None:
            raise BandroomError("COMPILE_ERROR", f"A cut move moves, so its shape is not {shape!r}", where=f"{at}.shape", hint="Give a point [position, value] to hold a value.")
        order = parse_tick_order(given_order, code="COMPILE_ERROR", where=f"{at}.tick_order" if cut else f"{at}[3]")
        value = checked(point[1], at) if cut is None else kept_part(*cut, step, _MOVES[shape])[0]
        try:
            tick, inside = section_tick(point_position(point), grid, section_ticks, where=at)
        except NotPlayedError as exc:
            kept.append((place._replace(point=i), exc))
            continue
        if not inside:
            kept.append((place._replace(point=i), NotPlayedError(
                "COMPILE_ERROR", f"The point at {point_position(point)} is past the end of the section", where=at,
                hint="Keep points inside the section; the last value holds until something else is written.",
            )))
        out.append(Point(tick, value, shape, i, order, cut))
    return tuple(sorted(out, key=lambda point: (point.tick, point.tick_order)))


def _cut(given: dict[str, Any], checked: Callable[[Any, str], float], *, where: str) -> Move:
    """A cut move as written, checked."""
    _no_unknown(given, set(CUT_FIELDS), where=where)
    hint = ('For example {"position": "1:1:0", "from": [-480, 40], "to": [1440, 100], "ticks": 960}: of a move that started at 40 a quarter note before '
            "and reaches 100 three quarter notes after, the two quarter notes from 1:1:0 on.")
    ends = []
    for field, least, most in (("from", None, 0), ("to", 1, None)):
        end = given.get(field)
        if not (isinstance(end, list) and len(end) == 2 and is_whole(end[0], least, most)):
            raise BandroomError("COMPILE_ERROR", f"'{field}' must be [ticks from the position, value], the ticks a whole number {'of 0 or less' if field == 'from' else 'above 0'}",
                                where=f"{where}.{field}", hint=hint)
        ends += [end[0], checked(end[1], f"{where}.{field}")]
    if "position" not in given or not is_whole(given.get("ticks"), 1, ends[2]):
        raise BandroomError("COMPILE_ERROR", "A cut move needs 'position', and 'ticks': a whole number from 1 up to where it was going", where=where, hint=hint)
    return Move(*ends, given["ticks"])


def cut_moves(curve: Curve, start: int, end: int) -> tuple[Point | None, dict[int, Point]]:
    """The moves of a curve that the edges of a stretch of its ticks (``start`` up to ``end``) cut, each as the point that
    holds its part inside (``Point.cut``): the one under way at ``start``, at tick 0 of the stretch, and the ones that
    start inside and go on to ``end`` or past it, by the index of the written point they start from. A curve holding a value there has
    none: the value was reached before the stretch, or stays as the point inside it."""
    entering: Point | None = None
    leaving: dict[int, Point] = {}
    for point, after in zip(curve.points, (*curve.points[1:], None)):
        if point.cut is not None:
            whole = (point.tick + point.cut.start, point.cut.start_value, point.tick + point.cut.target, point.cut.target_value)
            until = point.tick + point.cut.ticks if after is None else min(point.tick + point.cut.ticks, after.tick)
        elif after is not None and _MOVES[point.shape] is not None and point.value != after.value:
            whole, until = (point.tick, point.value, after.tick, after.value), after.tick
        else:
            continue
        at = max(point.tick, start)
        if not (at < until and at < end) or point.tick >= start and until < end:
            continue
        part = point._replace(tick=at - start, cut=Move(whole[0] - at, whole[1], whole[2] - at, whole[3], min(until, end) - at))
        if point.tick < start:
            entering = part._replace(tick_order=TICK_ORDER)
        else:
            leaving[point.index] = part
    return entering, leaving


def written_cut(point: Point, position: str, shape: str) -> dict[str, Any]:
    """A cut move as a clip writes it, at ``position``, on a curve that moves by ``shape`` where a point gives none."""
    cut = point.cut
    assert cut is not None
    return {"position": position, "from": [cut.start, cut.start_value], "to": [cut.target, cut.target_value], "ticks": cut.ticks,
            **({"shape": point.shape} if point.shape != shape else {}), **({"tick_order": point.tick_order} if point.tick_order != TICK_ORDER else {})}


# Where a sampled value comes from: a point of the curve, or a step filled in between two of them.
POINT = "point"
FILL = "fill"


class Sample(NamedTuple):
    """A value of a curve: its tick, the value, not rounded (``midi_value`` gives what MIDI carries), what made it
    (``POINT``, or ``FILL`` between two points), the written point it is or moves from (``Point.index``), its order at
    its tick, and whether the curve moves to it from an earlier tick: a filled step, and a point a move arrives at. A
    point that begins there, as after a hold, is none."""

    tick: int
    value: float
    by: str
    point: int
    tick_order: int = TICK_ORDER
    arrives: bool = True


def _arrives(before: Point, point: Point) -> bool:
    """Whether the curve is at a point's value by moving to it from the point before: over some ticks, and not holding
    (a cut move, where all of it is kept and it was going there)."""
    if before.cut is not None:
        return before.cut.ticks == before.cut.target and (before.tick + before.cut.target, before.cut.target_value) == (point.tick, point.value)
    return before.tick < point.tick and _MOVES[before.shape] is not None


def sample(curve: Curve) -> list[Sample]:
    """The curve's values in order: each point, and between two points every ``Curve.step`` ticks after the first,
    strictly between them. A cut move gives what it kept, up to the next point, and holds its last value from there on."""
    out: list[Sample] = []
    for before, point, after in zip((None, *curve.points), curve.points, (*curve.points[1:], None)):
        out.append(Sample(point.tick, point.value, POINT, point.index, point.tick_order, before is not None and _arrives(before, point)))
        if point.cut is not None:
            last = point.cut.ticks == point.cut.target
            for tick, value in kept_part(*point.cut, curve.step, _MOVES[point.shape])[1]:
                if after is None or point.tick + tick < after.tick:
                    out.append(Sample(point.tick + tick, value, POINT if last and tick == point.cut.target else FILL, point.index))
        elif after is not None and (move := _MOVES[point.shape]) is not None and point.value != after.value:
            out.extend(Sample(tick, value, FILL, point.index) for tick, value in steps_between(point.tick, point.value, after.tick, after.value, curve.step, move))
    return out


def bend_value(semitones: float, bend_range: float) -> int:
    """A bend as MIDI carries it, in 14 bits over the bend range: one wider than the range is the whole of it."""
    if not semitones:
        return 0
    reach = semitones / bend_range if abs(semitones) <= bend_range else copysign(1, semitones)
    return rounded_within(reach * CENTER_14_BIT, -CENTER_14_BIT, CENTER_14_BIT - 1)


def midi_value(curve: Curve, value: float, bend_range: float) -> Any:
    """A curve's value as MIDI carries it: bend in its 14 bits (``bend_value``), a fine NRPN value as data entry MSB and
    LSB, an NRPN value as the MSB alone (LSB None), the rest as whole numbers."""
    if curve.kind in BENDS:
        return bend_value(value, bend_range)
    if curve.fine:
        return data_entry_in_128ths(value)
    if curve.kind == PARAMETER:
        return round(value), None
    return round(value)
