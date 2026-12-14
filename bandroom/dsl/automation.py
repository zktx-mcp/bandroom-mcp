"""Automation in a notes clip: what changes over time while notes sound, one curve each.

A clip gives a few points; the export fills in between them::

    "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 110, "smooth"], ["3:1:0", 90]], "shape": "linear"}],
    "bend": {"points": [["1:1:0", -1.0], ["1:1:120", 0]]},
    "pressure": {"points": [["1:3:0", 0], ["1:4:0", 90]]},
    "key_pressure": [{"pitch": "C4", "points": [["1:1:0", 0], ["1:2:0", 70]]}],
    "parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 64], ["2:1:0", 90]]}]

Positions are ``bar:beat:tick`` from the start of the section, like notes.
Controller and pressure values are 0-127; bend values are semitones; a
parameter's value is its data entry MSB 0-127, and a fraction adds the data
entry LSB in 128ths. A point may name the shape of the move to the next point;
otherwise the curve's ``shape`` applies.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from typing import Any, NamedTuple

from bandroom.dsl.compile_notes import Place
from bandroom.dsl.clip_fields import CURVE_KEYS, SINGLE_CURVES
from bandroom.dsl.parse import Grid, parse_pitch, pitch_name, section_tick
from bandroom.core.tool_input import refuse_unknown
from bandroom.errors import BandroomError, NotPlayedError
from bandroom.jsonutil import is_number, is_whole, whole_range
from bandroom.midi.numbers import (
    BALANCE, BREATH, CENTS_PER_SEMITONE, CENTER_7_BIT, CENTER_14_BIT, CHORUS, DATA_BYTE_MAX, DELAY, EXPRESSION, LEGATO, MODE_RANGE, MODULATION, NULL_PARAMETER, PAN, PORTAMENTO,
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
# them from the instrument, the track's tuning and bend range, the clip's parameters and the track's mode messages.
RESERVED = {*SELECTING, *MODE_RANGE}
SHAPES = ("linear", "step", "smooth")
# The widest bend range a MIDI file can set (RPN 0: data entry MSB in semitones, 0-127, LSB in cents, 0-99).
MAX_BEND_RANGE = DATA_BYTE_MAX + (CENTS_PER_SEMITONE - 1) / CENTS_PER_SEMITONE
DEFAULT_BEND_RANGE = 2


def bend_range_of(track: dict[str, Any]) -> int | float:
    """How far a track's full bend reaches, in semitones: its own bend range, else the default."""
    return track.get("bend_range", DEFAULT_BEND_RANGE)

def curve_name(kind: str, number: int | None, *, drums: bool) -> str:
    """The one name of a curve, the same in tool results and in the studio: "expression", "cc 3", "bend", "pressure",
    "key_pressure C5" (a drum number on a drum track), "nrpn 1:32"."""
    if kind == "controller":
        return _NAME_OF_CONTROLLER.get(number, f"cc {number}")
    if kind == "key_pressure":
        return f"key_pressure {number if drums else pitch_name(number)}"
    if kind == "parameter":
        msb, lsb = split_14_bit(number)
        return f"nrpn {msb}:{lsb}"
    return kind


# Where a controller rests when nothing sets it: balance in the centre, expression full, and the sound controllers
# (resonance to vibrato delay) in the middle, where they change nothing. One not listed rests at 0. Each section starts
# with its controllers back here (see the export); volume, pan and the reverb, chorus and delay sends go back to the track's mix instead.
CONTROLLER_RESTS = {BALANCE: CENTER_7_BIT, EXPRESSION: DATA_BYTE_MAX, **{number: CENTER_7_BIT for number in SOUND_CONTROLLERS}}


def controller_rest(number: int) -> int:
    return CONTROLLER_RESTS.get(number, 0)


# How far apart the filled-in values are, in ticks (480 per quarter note).
CONTROLLER_STEP = 20
BEND_STEP = 10


# The kinds of curve, in the order a clip's curves are listed.
CURVE_KINDS = ("controller", "bend", "pressure", "key_pressure", "parameter")


@dataclass(frozen=True)
class Curve:
    kind: str  # "controller", "bend", "pressure", "key_pressure" or "parameter"
    number: int | None  # the controller number, the pitch for key pressure, the NRPN number (MSB * 128 + LSB) for a parameter
    points: tuple[tuple[int, float], ...]  # (tick from the section start, value), in time order
    shapes: tuple[str, ...]  # the shape of the move from each point to the next
    place: Place | None = None

    @property
    def fine(self) -> bool:
        """A parameter curve with a fraction somewhere: it sends the data entry LSB as well."""
        return self.kind == "parameter" and any(value != int(value) for _, value in self.points)


def controller_number(value: Any, *, where: str) -> int:
    if isinstance(value, str) and value in CONTROLLER_NAMES:
        return CONTROLLER_NAMES[value]
    if is_whole(value, 0, DATA_BYTE_MAX):
        if value in RESERVED:
            raise BandroomError(
                "COMPILE_ERROR",
                f"Controller {value} cannot be written in a clip (bank select, data entry, parameter numbers and channel mode messages are reserved)",
                where=where,
                hint="Bank select comes with the instrument; tuning and bend range are track settings; NRPN values go in the clip's "
                "'parameters'; channel mode messages are the track's 'mode_messages' (get_guide('automation')).",
            )
        return value
    raise BandroomError(
        "COMPILE_ERROR",
        f"Unknown controller {value!r}",
        where=where,
        hint=f"Use a controller number, {whole_range(0, DATA_BYTE_MAX)}, or one of: {', '.join(CONTROLLER_NAMES)}.",
    )


def parse_curves(clip: dict[str, Any], grid: Grid, section_ticks: int, *, where: str) -> tuple[list[Curve], list[tuple[Place, NotPlayedError]]]:
    """Validate the clip's automation and give its curves on the section's grid, and the points kept but not played:
    each by its place in the clip with the error a write of it gives. A curve holds every point the grid has a place
    for, kept ones too (past the section's end, the grid goes on): what plays of it is decided where it is played.
    Raises COMPILE_ERROR pointing at the wrong part."""
    out: list[Curve] = []
    kept: list[tuple[Place, NotPlayedError]] = []
    for field, key in CURVE_KEYS.items():
        kind, low, high, values, example, _ = _LISTED_CURVES[field]
        curves = clip.get(field, [])
        if not isinstance(curves, list):
            raise BandroomError("COMPILE_ERROR", f"'{field}' must be a list of curves", where=f"{where}.{field}", hint=f"For example [{example}].")
        seen: set[int] = set()
        for i, item in enumerate(curves):
            at = f"{where}.{field}[{i}]"
            if not isinstance(item, dict):
                raise BandroomError("COMPILE_ERROR", "Each curve must be an object", where=at, hint=f"For example {example}.")
            _no_unknown(item, {key, "points", "shape"}, where=at)
            number = curve_number(field, item, where=f"{at}.{key}")
            if number in seen:
                raise BandroomError("COMPILE_ERROR", f"{key} {item.get(key)!r} has two curves in this clip", where=at, hint="Put all its points in one curve.")
            seen.add(number)
            points, shapes = _points(item, grid, section_ticks, low, high, values, where=at, kept=kept, place=Place(field, i))
            if points:
                out.append(Curve(kind, number, points, shapes, Place(field, i)))
    for kind in SINGLE_CURVES:
        low, high, values = _SINGLE_CURVES[kind]
        item = clip.get(kind)
        if item is None:
            continue
        at = f"{where}.{kind}"
        if not isinstance(item, dict):
            raise BandroomError("COMPILE_ERROR", f"'{kind}' must be an object with 'points'", where=at)
        _no_unknown(item, {"points", "shape"}, where=at)
        points, shapes = _points(item, grid, section_ticks, low, high, values, where=at, kept=kept, place=Place(kind, None))
        if points:
            out.append(Curve(kind, None, points, shapes))
    return sorted(out, key=lambda curve: CURVE_KINDS.index(curve.kind)), kept




def curve_number(field: str, curve: dict[str, Any], *, where: str) -> int | None:
    """What a curve of a clip's ``field`` moves, as a number: the controller, the pitch, the NRPN (MSB * 128 + LSB); None
    for ``bend`` and ``pressure``, of which a clip has one curve each."""
    if field not in CURVE_KEYS:
        return None
    return _LISTED_CURVES[field].number_of(curve.get(CURVE_KEYS[field]), where=where)


def _nrpn_number(value: Any, *, where: str) -> int:
    """An NRPN as [MSB, LSB] (CC99, CC98), each 0-127: MSB * 128 + LSB."""
    ok = isinstance(value, list) and len(value) == 2 and all(is_whole(v, 0, DATA_BYTE_MAX) for v in value)
    if not ok or tuple(value) == NULL_PARAMETER:
        raise BandroomError(
            "COMPILE_ERROR",
            f"An NRPN is [MSB, LSB], each {whole_range(0, DATA_BYTE_MAX)}, and not {list(NULL_PARAMETER)} (which selects none), got {value!r}",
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
DATA_ENTRY = (False, "NRPN values are the data entry MSB; a fraction adds the LSB in 128ths (64.5 is MSB 64, LSB 64).")


class _Listed(NamedTuple):
    """How a clip's list of curves is read: the kind of its curves, the range and kind of their values, an example
    curve, and what turns its key into the number a curve moves."""

    kind: str
    low: float
    high: float
    values: tuple[bool, str]
    example: str
    number_of: Callable[..., int]


# Each list of curves a clip carries (``CURVE_KEYS``), and each curve it carries one of (``SINGLE_CURVES``) with the
# range and kind of its values.
_LISTED_CURVES = {
    "controllers": _Listed("controller", 0, DATA_BYTE_MAX, WHOLE, '{"controller": "expression", "points": [["1:1:0", 60]]}', controller_number),
    "key_pressure": _Listed("key_pressure", 0, DATA_BYTE_MAX, WHOLE, '{"pitch": "C4", "points": [["1:1:0", 0], ["1:2:0", 80]]}', parse_pitch),
    "parameters": _Listed("parameter", 0, DATA_BYTE_MAX, DATA_ENTRY, '{"nrpn": [1, 32], "points": [["1:1:0", 64]]}', _nrpn_number),
}
_SINGLE_CURVES = {"bend": (-MAX_BEND_RANGE, MAX_BEND_RANGE, SEMITONES), "pressure": (0, DATA_BYTE_MAX, WHOLE)}


def _points(
    item: dict[str, Any], grid: Grid, section_ticks: int, low: float, high: float, values: tuple[bool, str], *, where: str, kept: list[tuple[Place, NotPlayedError]], place: Place
) -> tuple[tuple[tuple[int, float], ...], tuple[str, ...]]:
    """The curve's points that the section's grid has a place for, and the shape of the move from each one to the next.
    The points past the section's end (``section_ticks``) and those the grid has no place for are added to ``kept``, by
    their place in the clip (the curve's ``place`` and the point's index); only the first are in the curve."""
    default = _shape(curve_shape(item), where=f"{where}.shape")
    points = item.get("points")
    if not isinstance(points, list) or not points:
        raise BandroomError("COMPILE_ERROR", "A curve needs a non-empty 'points' list", where=f"{where}.points", hint='Give [position, value] pairs, like [["1:1:0", 60], ["2:1:0", 110]].')
    out: list[tuple[int, float, str]] = []
    for i, point in enumerate(points):
        at = f"{where}.points[{i}]"
        if not isinstance(point, (list, tuple)) or len(point) not in (2, 3):
            raise BandroomError("COMPILE_ERROR", "Each point must be [position, value] or [position, value, shape]", where=at, hint='For example ["2:1:0", 90] or ["2:1:0", 90, "smooth"].')
        shape = _shape(point[2], where=f"{at}[2]") if len(point) == 3 else default
        value = point[1]
        whole, hint = values
        if not (is_whole if whole else is_number)(value, low, high):
            takes = whole_range(low, high) if whole else f"a number from {low} to {high}"
            raise BandroomError("COMPILE_ERROR", f"The value must be {takes}, got {value!r}", where=at, hint=hint)
        try:
            tick, inside = section_tick(point[0], grid, section_ticks, where=at)
        except NotPlayedError as exc:
            kept.append((place._replace(point=i), exc))
            continue
        if not inside:
            kept.append((place._replace(point=i), NotPlayedError(
                "COMPILE_ERROR", f"The point at {point[0]} is past the end of the section", where=at,
                hint="Keep points inside the section; the last value holds until the section ends.",
            )))
        out.append((tick, value, shape))
    out.sort(key=lambda point: point[0])
    return tuple((tick, value) for tick, value, _ in out), tuple(shape for _, _, shape in out)


def sample(curve: Curve, step: int) -> list[tuple[int, float]]:
    """The curve as (tick, value) pairs: each point, and values every ``step`` ticks between points.

    Values are not rounded here: ``midi_value`` gives what MIDI carries.
    """
    out: list[tuple[int, float]] = [curve.points[0]]
    for ((t0, v0), (t1, v1)), shape in zip(zip(curve.points, curve.points[1:]), curve.shapes):
        if shape != "step" and v0 != v1:
            for tick in range(t0 + step, t1, step):
                x = (tick - t0) / (t1 - t0)
                if shape == "smooth":
                    x = x * x * (3 - 2 * x)
                out.append((tick, v0 + (v1 - v0) * x))
        out.append((t1, v1))
    return out


def midi_value(curve: Curve, value: float, bend_range: float) -> Any:
    """A curve's value as MIDI carries it: bend in its 14 bits, a fine NRPN value as data entry MSB and LSB, an NRPN
    value as the MSB alone (LSB None), the rest as whole numbers."""
    if curve.kind == "bend":
        return rounded_within(value / bend_range * CENTER_14_BIT, -CENTER_14_BIT, CENTER_14_BIT - 1) if value else 0
    if curve.fine:
        return data_entry_in_128ths(value)
    if curve.kind == "parameter":
        return round(value), None
    return round(value)
