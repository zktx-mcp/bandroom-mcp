"""Values over the song as spans, the one form every series a read hands out takes.

A series is a list of spans ``(start tick, value, ...)`` in time order. Each span holds from its start until the next
one starts, the last until the song's end. Whoever makes a series decides what holds over the whole song: its first
span starts at tick 0, and where nothing holds its value is None (``from_start``). So a reader decides no value of its
own. It only finds the span a tick falls in (``span_at``), or the spans that start inside a stretch (``starts_in``). An
empty series has nothing to read.

The studio's page locates its playhead in the spans it is handed in the same way, in its own language: it cannot call
this module, and it decides nothing either.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterator, Sequence
from typing import Any

Span = tuple[Any, ...]  # (start tick, value, ...): what holds from that tick until the next span starts


def from_start(points: list[Span], before: Any) -> list[Span]:
    """``points`` as a series over the whole song: ``before`` (None where nothing holds) from tick 0 to the first
    point, unless the first point is at tick 0."""
    if points and points[0][0] == 0:
        return list(points)
    return [(0, before), *points]


def last_at(starts: Sequence[float], point: float) -> int | None:
    """Where ``point`` falls among ``starts`` (in order): the index of the last start at or before it; None when every
    start is after it. The one lookup of this: ``span_at`` reads it, and so does a reader that holds its starts
    already (a grid's bar starts, a lane's ticks)."""
    i = bisect_right(starts, point)
    return i - 1 if i else None


def span_at(spans: list[Span], tick: float, column: int = 0) -> Span | None:
    """The span ``tick`` falls in; None when the series has none there (an empty series, or a tick before its first
    span). Rows that start at more than one measure (a tempo change's tick and its seconds) are looked up by the
    ``column`` given, in its order."""
    i = last_at([span[column] for span in spans], tick)
    return None if i is None else spans[i]


def value_at(spans: list[Span], tick: int) -> Any:
    """The value of the span ``tick`` falls in (``span_at``)."""
    span = span_at(spans, tick)
    return None if span is None else span[1]


def starts_in(spans: list[Span], start: int, end: int) -> list[Span]:
    """The spans that start after ``start`` and before ``end``: where the value changes inside that stretch."""
    return [span for span in spans if start < span[0] < end]


def steps_between(t0: int, v0: float, t1: int, v1: float, step: int, shape: Callable[[float], float] | None = None) -> Iterator[tuple[int, float]]:
    """The values every ``step`` ticks after ``t0`` and before ``t1`` on the way from ``v0`` to ``v1``, unrounded, one
    at a time as the caller takes them: the one filling-in of a gradual move between two points (a curve's, a tempo
    ramp's). Whether the two points are filled in between at all is the caller's.

    Each reader keeps the arithmetic it has always had, which can differ in the last bit: given a ``shape`` (the
    fraction of the move made at a fraction of the way, as a curve's shape bends it), the fraction of the way is
    worked out first and shaped; without one, the move is multiplied by the ticks gone before it is divided (a tempo
    ramp's straight line)."""
    ticks = (t0 + n * step for n in range(1, -((t0 - t1) // step)))
    if shape is None:
        return ((tick, v0 + (v1 - v0) * (tick - t0) / (t1 - t0)) for tick in ticks)
    return ((tick, v0 + (v1 - v0) * shape((tick - t0) / (t1 - t0))) for tick in ticks)


def kept_part(t0: int, v0: float, t1: int, v1: float, kept: int, step: int, shape: Callable[[float], float] | None = None) -> tuple[float, list[tuple[int, float]]]:
    """What the kept part of a cut move gives, a curve's or a tempo ramp's: the value where the part starts, and those
    after it. Ticks count from the part's start: the whole move goes from ``v0`` at ``t0`` (0 or before) to ``v1`` at
    ``t1``, and the part lasts ``kept`` ticks. The values are the ones the whole move is filled in with
    (``steps_between``, which says what ``step`` and ``shape`` do), so where the part starts it has the last of them up to
    there; and its target, where the part lasts until it."""
    opening = v0
    steps: list[tuple[int, float]] = []
    for tick, value in steps_between(t0, v0, t1, v1, step, shape):
        if tick >= kept:
            break
        if tick > 0:
            steps.append((tick, value))
        else:
            opening = value
    return opening, [*steps, *([(t1, v1)] if kept == t1 else [])]
