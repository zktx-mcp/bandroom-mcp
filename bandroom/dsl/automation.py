"""Automation in a notes clip: controller changes, pitch bend and channel pressure over time, one curve each.

A clip gives a few points; the export fills in between them::

    "controllers": [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 110]], "shape": "linear"}],
    "bend": {"points": [["1:1:0", -1.0], ["1:1:120", 0]]},
    "pressure": {"points": [["1:3:0", 0], ["1:4:0", 90]]}

Positions are ``bar:beat:tick`` from the start of the section, like notes.
Controller and pressure values are 0-127; bend values are semitones.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.dsl.parse import Grid, TimeSig, parse_position
from bandroom.errors import BandroomError

# Names a clip may use instead of controller numbers.
CONTROLLER_NAMES = {
    "modulation": 1,
    "breath": 2,
    "portamento_time": 5,
    "volume": 7,
    "pan": 10,
    "expression": 11,
    "sustain": 64,
    "portamento": 65,
    "sostenuto": 66,
    "soft": 67,
    "legato": 68,
    "resonance": 71,
    "release": 72,
    "attack": 73,
    "brightness": 74,
    "decay": 75,
    "vibrato_rate": 76,
    "vibrato_depth": 77,
    "vibrato_delay": 78,
    "reverb": 91,
    "chorus": 93,
}
# Controllers a clip may not write: bank select, data entry and parameter numbers (the export sets the bend range with them), channel-mode messages.
RESERVED = {0, 32, 6, 38, 96, 97, 98, 99, 100, 101, *range(120, 128)}
SHAPES = ("linear", "step", "smooth")
MAX_BEND_SEMITONES = 24
DEFAULT_BEND_RANGE = 2

# What a controller returns to at the start of each section (see the export). Others return to 0.
CONTROLLER_DEFAULTS = {11: 127, 71: 64, 72: 64, 73: 64, 74: 64, 75: 64, 76: 64, 77: 64, 78: 64}

# How far apart the filled-in values are, in ticks (480 per quarter note).
CONTROLLER_STEP = 20
BEND_STEP = 10


@dataclass(frozen=True)
class Curve:
    kind: str  # "controller", "bend" or "pressure"
    number: int | None  # the controller number for kind "controller"
    points: tuple[tuple[int, float], ...]  # (tick from the section start, value), in time order
    shape: str


def controller_number(value: Any, *, where: str) -> int:
    if isinstance(value, str) and value in CONTROLLER_NAMES:
        return CONTROLLER_NAMES[value]
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 127:
        if value in RESERVED:
            raise BandroomError(
                "COMPILE_ERROR",
                f"Controller {value} cannot be written in a clip (bank select, parameter numbers and channel-mode messages are reserved)",
                where=where,
                hint="Use the track settings for the instrument and bend range instead.",
            )
        return value
    raise BandroomError(
        "COMPILE_ERROR",
        f"Unknown controller {value!r}",
        where=where,
        hint=f"Use a controller number 0-127 or one of: {', '.join(CONTROLLER_NAMES)}.",
    )


def parse_curves(clip: dict[str, Any], grid: TimeSig | Grid, section_ticks: int, *, where: str) -> list[Curve]:
    """Validate and return the clip's automation. Raises COMPILE_ERROR pointing at the wrong part."""
    out: list[Curve] = []
    controllers = clip.get("controllers", [])
    if not isinstance(controllers, list):
        raise BandroomError("COMPILE_ERROR", "'controllers' must be a list of curves", where=f"{where}.controllers")
    seen: set[int] = set()
    for i, item in enumerate(controllers):
        at = f"{where}.controllers[{i}]"
        if not isinstance(item, dict):
            raise BandroomError("COMPILE_ERROR", "Each controller curve must be an object", where=at, hint='For example {"controller": "expression", "points": [["1:1:0", 60]]}.')
        _no_unknown(item, {"controller", "points", "shape"}, where=at)
        number = controller_number(item.get("controller"), where=f"{at}.controller")
        if number in seen:
            raise BandroomError("COMPILE_ERROR", f"Controller {number} has two curves in this clip", where=at, hint="Put all its points in one curve.")
        seen.add(number)
        out.append(Curve("controller", number, _points(item, grid, section_ticks, 0, 127, True, where=at), _shape(item, where=at)))
    for kind, low, high, whole in (("bend", -MAX_BEND_SEMITONES, MAX_BEND_SEMITONES, False), ("pressure", 0, 127, True)):
        item = clip.get(kind)
        if item is None:
            continue
        at = f"{where}.{kind}"
        if not isinstance(item, dict):
            raise BandroomError("COMPILE_ERROR", f"'{kind}' must be an object with 'points'", where=at)
        _no_unknown(item, {"points", "shape"}, where=at)
        out.append(Curve(kind, None, _points(item, grid, section_ticks, low, high, whole, where=at), _shape(item, where=at)))
    return out


def _no_unknown(item: dict[str, Any], allowed: set[str], *, where: str) -> None:
    unknown = set(item) - allowed
    if unknown:
        raise BandroomError("COMPILE_ERROR", f"Unknown fields: {sorted(unknown)}", where=where, hint=f"A curve takes: {', '.join(sorted(allowed))}.")


def _shape(item: dict[str, Any], *, where: str) -> str:
    shape = item.get("shape", "linear")
    if shape not in SHAPES:
        raise BandroomError("COMPILE_ERROR", f"Unknown shape {shape!r}", where=f"{where}.shape", hint=f"Use one of: {', '.join(SHAPES)}.")
    return shape


def _points(item: dict[str, Any], grid: TimeSig | Grid, section_ticks: int, low: float, high: float, whole: bool, *, where: str) -> tuple[tuple[int, float], ...]:
    points = item.get("points")
    if not isinstance(points, list) or not points:
        raise BandroomError("COMPILE_ERROR", "A curve needs a non-empty 'points' list", where=f"{where}.points", hint='Give [position, value] pairs, like [["1:1:0", 60], ["2:1:0", 110]].')
    out: list[tuple[int, float]] = []
    for i, point in enumerate(points):
        at = f"{where}.points[{i}]"
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise BandroomError("COMPILE_ERROR", "Each point must be [position, value]", where=at, hint='For example ["2:1:0", 90].')
        tick = parse_position(point[0], grid, where=at)
        value = point[1]
        ok = isinstance(value, int) if whole else isinstance(value, (int, float))
        if not ok or isinstance(value, bool) or not low <= value <= high:
            kind = "a whole number" if whole else "a number"
            hint = "Round to a whole number." if whole else "Bends are in semitones; decimals are fine."
            raise BandroomError("COMPILE_ERROR", f"The value must be {kind} from {low} to {high}, got {value!r}", where=at, hint=hint)
        if tick >= section_ticks:
            raise BandroomError("COMPILE_ERROR", f"The point at {point[0]} is past the end of the section", where=at, hint="Keep points inside the section; the last value holds until the section ends.")
        if out and tick <= out[-1][0]:
            raise BandroomError("COMPILE_ERROR", f"The point at {point[0]} is not after the one before it", where=at, hint="List points in time order, one per position.")
        out.append((tick, value))
    return tuple(out)


def sample(curve: Curve, step: int) -> list[tuple[int, float]]:
    """The curve as (tick, value) pairs: each point, and values every ``step`` ticks between points.

    Values are not rounded here; the export rounds to what MIDI can carry and
    drops repeats.
    """
    out: list[tuple[int, float]] = [curve.points[0]]
    for (t0, v0), (t1, v1) in zip(curve.points, curve.points[1:]):
        if curve.shape != "step" and v0 != v1:
            for tick in range(t0 + step, t1, step):
                x = (tick - t0) / (t1 - t0)
                if curve.shape == "smooth":
                    x = x * x * (3 - 2 * x)
                out.append((tick, v0 + (v1 - v0) * x))
        out.append((t1, v1))
    return out
