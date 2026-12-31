"""Parsers for the small notations every clip kind shares.

Positions count 480 ticks per quarter, retaining exact fractions from other file divisions.

- position ``bar:beat:tick``: 1-based bar and beat, 0-based tick, relative to
  the start of the section. The beat unit is the time signature denominator.
- duration ``1n 2n 4n 8n 16n 32n`` with ``.`` for dotted and ``t`` for triplet
  (``8t`` = a third of a quarter note), or a plain tick count.
- pitch: scientific pitch with C4 = 60 (``C4``, ``F#3``, ``Bb5``) or a MIDI
  number 0-127.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, ClassVar, TypeVar
from functools import cached_property
from itertools import accumulate
from fractions import Fraction
from math import ceil

from bandroom.dsl.clip_fields import ROUTE_FIELDS, Route, written_route
from bandroom.errors import BandroomError, NotPlayedError, require_whole
from bandroom.jsonutil import is_whole, whole_range, within
from bandroom.midi.numbers import BYTE_MAX, CHANNELS, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTES, PORTS
from bandroom.spans import last_at

PPQ = 480

_LENGTH_RE = re.compile(r"(1|2|4|8|16|32)n(\.?)|(2|4|8|16|32)t")
_PITCH_RE = re.compile(r"([A-Ga-g])(#|b)?(-1|[0-9])")
_POSITION_RE = re.compile(r"(\d+):(\d+):(-?\d+(?:/[1-9]\d*)?)")
_STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def ratio(top, bottom):
    """Exact tick arithmetic. Keep ordinary scores on integer arithmetic."""
    result = Fraction(top, bottom)
    return result.numerator if result.denominator == 1 else result


def tick_number(value):
    """Read a fractional tick. Leave other values to the usual field validation."""
    if isinstance(value, str) and re.fullmatch(r"-?\d+/[1-9]\d*", value):
        return Fraction(value)
    return value


def note_ticks(division: int) -> int:
    """How many ticks a 1/``division`` note lasts (a quarter note, 4, is ``PPQ``)."""
    return ratio(PPQ * 4, division) if PPQ * 4 % division else PPQ * 4 // division


@dataclass(frozen=True)
class TimeSig:
    # SMF FF 58 carries one byte for the numerator and one for the exponent of the denominator.
    MAX_NUMERATOR: ClassVar[int] = BYTE_MAX
    DENOMINATORS: ClassVar[tuple[int, ...]] = tuple(1 << n for n in range(BYTE_MAX + 1))

    numerator: int
    denominator: int
    length: int | Fraction | None = field(default=None, compare=False)  # partial bar, same written meter

    @property
    def ticks_per_beat(self) -> int:
        return note_ticks(self.denominator)

    @property
    def ticks_per_bar(self) -> int:
        return self.length if self.length is not None else self.numerator * self.ticks_per_beat

    def offset(self, beat: int = 1, tick: int = 0) -> int:
        """Where beat ``beat`` (1-based) and ``tick`` ticks after it fall in a bar of this signature, in ticks from
        the bar's start."""
        return shifted(beat, 1, 0) * self.ticks_per_beat + tick

    @property
    def beats(self) -> tuple[int, int]:
        """The first and last beat a bar of this signature has (1-based)."""
        return 1, self.numerator if self.length is None else max(1, -(-self.length // self.ticks_per_beat))

    @property
    def ticks(self) -> tuple[int, int]:
        """The first and last tick a beat of this signature has, counted after the beat."""
        return 0, ceil(self.ticks_per_beat) - 1

    def outside(self, beat: int, tick: int) -> str | None:
        """Which of ``beat`` and ``tick`` a bar of this signature does not have ("beat" before "tick"), or None when it
        has both: the one decision whether a beat and tick exist in a bar."""
        if not within(beat, *self.beats):
            return "beat"
        tick = tick_number(tick)
        return None if 0 <= tick < self.ticks_per_beat and self.offset(beat, tick) < self.ticks_per_bar else "tick"

    def holds(self, beat: int, tick: int) -> bool:
        """Whether a bar of this signature has beat ``beat`` (1-based) and ``tick`` ticks after it."""
        return self.outside(beat, tick) is None

    def __str__(self) -> str:
        return f"{self.numerator}/{self.denominator}"


_TIME_SIG_RE = re.compile(r"(\d{1,3})/([1-9]\d{0,76})")

T = TypeVar("T", int, Fraction)


def shifted(place: T, origin: int | T, to: int | T) -> T:
    """``place`` in a stretch counted from ``origin``, counted from ``to`` instead: the one translation between the
    origins the same music is counted from. Ticks (from the section, the bar or the song: 0 where a stretch starts),
    beats (1 in a written position, 0 in a bar's arithmetic) and bars (song bars, a section's own bars, a row's index:
    1 or 0 where it starts) alike; an exclusive end is the caller's."""
    return to + place - origin  # type: ignore[return-value]


@dataclass(frozen=True)
class Grid:
    """The bars of a stretch of music (a section), each with its own time signature.

    Positions inside a clip are counted on this grid. Bars past the last one
    listed continue in the last one's time signature.
    """

    time_sigs: tuple[TimeSig, ...]

    def time_sig(self, bar: int) -> TimeSig:
        """The time signature of bar ``bar`` (1-based)."""
        meter = self.time_sigs[shifted(min(bar, len(self.time_sigs)), 1, 0)]
        return TimeSig(meter.numerator, meter.denominator) if bar > len(self.time_sigs) and meter.length is not None else meter

    @cached_property
    def _starts(self) -> list[int]:
        """Where each listed bar starts, and where the bars after them start: the sums, made once."""
        return list(accumulate((m.ticks_per_bar for m in self.time_sigs), initial=0))

    def bar_start(self, bar: int) -> int:
        """The tick where bar ``bar`` (1-based) starts."""
        row = shifted(bar, 1, 0)
        listed = min(row, len(self.time_sigs))
        return self._starts[listed] + (row - listed) * self.time_sig(listed + 1).ticks_per_bar

    def bar_end(self, bar: int) -> int:
        """The tick where bar ``bar`` (1-based) ends: where the next one starts."""
        return self.bar_start(bar + 1)

    def tick(self, bar: int, beat: int = 1, tick: int = 0) -> int:
        """Where an address (bar, beat, tick after the beat) falls on the grid, in ticks from its start: the one
        place an address becomes a tick. Callers check the address first when they need it to be one the bar has."""
        return shifted(self.time_sig(bar).offset(beat, tick), 0, self.bar_start(bar))

    def bars_in(self, ticks: int) -> int:
        """How many whole bars fit in ``ticks``."""
        last = self._starts[-1]
        if ticks >= last:
            return len(self.time_sigs) + (ticks - last) // self.time_sig(len(self.time_sigs) + 1).ticks_per_bar
        found = last_at(self._starts, ticks)
        return 0 if found is None else found

    def __str__(self) -> str:
        names = sorted({str(m) for m in self.time_sigs})
        return names[0] if len(names) == 1 else ", ".join(names)


def parse_time_sig(text: str, *, where: str | None = None) -> TimeSig:
    m = _TIME_SIG_RE.fullmatch(str(text))
    if not m or not within(int(m.group(1)), 1, TimeSig.MAX_NUMERATOR) or int(m.group(2)) not in TimeSig.DENOMINATORS:
        raise BandroomError(
            "BAD_TIME_SIG",
            f"Invalid time signature {text!r}",
            where=where,
            hint=(f"Use numerator/denominator, for example 4/4, 3/4 or 6/8: a numerator of 1-{TimeSig.MAX_NUMERATOR} over "
                  f"a power of two up to 2^{BYTE_MAX}."),
        )
    return TimeSig(int(m.group(1)), int(m.group(2)))


def _as_written(value: Any) -> Any:
    """A value as the notation reads it: true and false are words, never the whole numbers 1 and 0 (``is_whole``)."""
    return str(value) if isinstance(value, bool) else value


TICK_ORDER = 0  # the order at its tick of what gives none


def parse_tick_order(value: Any, *, code: str, where: str) -> int:
    """The order of something among what a track sends at one tick (``tick_order``): a whole number, below 0 before what
    gives none and above it after; ``TICK_ORDER`` when left out (None)."""
    if value is None:
        return TICK_ORDER
    if not is_whole(value):
        raise BandroomError(code, f"tick_order must be a whole number, got {value!r}", where=where,
                            hint="It orders what one track sends at the same tick: lower goes first, and what gives none has 0.")
    return value


# The ports and channels something may name, each with its lowest and highest number.
ROUTE_NUMBERS = dict(zip(ROUTE_FIELDS, ((1, PORTS), (1, CHANNELS)), strict=True))


def parse_route(item: dict[str, Any], *, code: str, where: str) -> Route:
    """The port and channel something names (``clip_fields.Route``), checked: each a whole number counted from 1, or left
    out to follow its track's."""
    for field, (low, high) in ROUTE_NUMBERS.items():
        if field in item:
            require_whole(item[field], low, high, code, field, where=f"{where}.{field}" if where else field,
                          hint=f"Ports and channels are counted from 1. With no {field} it goes where its track goes (the song's own system exclusive to port 1).")
    return written_route(item)


def parse_duration(value: str | int, *, where: str | None = None) -> int:
    """Return a duration in ticks."""
    value = tick_number(_as_written(value))
    if is_whole(value) or isinstance(value, Fraction):
        if value < 0:
            raise BandroomError("BAD_DURATION", f"Duration must not be below 0, got {value}", where=where)
        return value
    text = str(value)
    m = _LENGTH_RE.fullmatch(text)
    if not m:
        raise BandroomError(
            "BAD_DURATION",
            f"Invalid duration {text!r}",
            where=where,
            hint=f"Use 1n 2n 4n 8n 16n 32n, add '.' for dotted (4n.), use 8t for triplets, or give whole ticks as a number or fractional ticks as a ratio like 3/2 ({PPQ} per quarter note).",
        )
    if m.group(1):
        base = note_ticks(int(m.group(1)))
        return base + base // 2 if m.group(2) else base
    return note_ticks(int(m.group(3))) * 2 // 3


_PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(number: int) -> str:
    """The name of a MIDI note number (60 = C4)."""
    return f"{_PITCH_NAMES[number % 12]}{number // 12 - 1}"


def chord_bars(text: str | None) -> list[list[str]]:
    """Chords as written, bar by bar: '|' separates bars, and a bar line before the first bar or after the last is allowed, as on a chord chart."""
    text = (text or "").strip()
    if text in ("", "|"):
        return []
    return [bar.split() for bar in text.removeprefix("|").removesuffix("|").split("|")]


def chord_text(bars: list[list[str]]) -> str:
    """Write the chart, using enclosing barlines where needed to preserve empty bars."""
    if not bars:
        return ""
    text = " | ".join(" ".join(bar) for bar in bars)
    if not bars[0]:
        text = f"|{text}"
    if not bars[-1]:
        text = f"{text}|"
    return text


def _given_beats(chords: list[str]) -> list[Fraction | None] | None:
    """The beats each chord of a bar gives ("Dm7:3 G7:1"), when the bar's chords are timed by them: two chords or more,
    any of them giving its beats. None when the bar is one stretch (one chord or none) or its chords share it evenly."""
    if len(chords) < 2:
        return None
    given = [chord_beats(chord) for chord in chords]
    return None if all(b is None for b in given) else given


def _chord_lengths(chords: list[str], beats_in_bar: int) -> list[Fraction] | None:
    """How many beats each chord of one bar lasts: a bar with one chord (or none) is one stretch; chords that all give
    their beats ("Dm7:3 G7:1") last that long, which must fill the bar; chords that give none share the bar evenly.
    None when the beats are given for some chords only, or do not fill the bar."""
    given = _given_beats(chords)
    if given is None:
        return [Fraction(beats_in_bar, max(1, len(chords)))] * max(1, len(chords))
    lengths = [b for b in given if b is not None and b > 0]
    return lengths if len(lengths) == len(chords) and sum(lengths) == beats_in_bar else None


def chord_name(token: str) -> str:
    return token.rpartition(":")[0] if chord_beats(token) is not None else token


def chord_intervals(chords: list[str], beats: int) -> list[tuple[str, Fraction, Fraction]] | None:
    """Exact chord names and half-open beat intervals, or None for invalid timing."""
    lengths = _chord_lengths(chords, beats)
    if lengths is None:
        return None
    starts = list(accumulate(lengths, initial=Fraction(0)))
    return list(zip(map(chord_name, chords or ["N.C."]), starts, starts[1:]))


def chords_timed(chords: list[str]) -> bool:
    """Whether a bar's chords are timed by the beats each is given ("Dm7:3 G7:1"), rather than one chord or chords
    sharing the bar evenly."""
    return _given_beats(chords) is not None


def chord_ticks(chords: list[str], time_sig: TimeSig) -> list[tuple[str, Fraction, Fraction]]:
    """Each chord of a bar of ``time_sig`` with the exact ticks it lasts from the bar's start, half-open
    (``chord_intervals`` on the bar's beats); none when the chords do not fit the bar."""
    unit = time_sig.ticks_per_beat
    return [(name, first * unit, last * unit) for name, first, last in chord_intervals(chords, time_sig.numerator) or []]


def chord_marks(chords: list[str], beats: int) -> list[tuple[str, Fraction | None]]:
    """What makes each chord of a bar of ``beats`` beats the same chord from one state of the song to another: its
    name and the beat it starts on (``chord_intervals``); no start when the chords do not fit the bar."""
    intervals = chord_intervals(chords, beats)
    if intervals is None:
        return [(chord_name(chord), None) for chord in chords]
    return [(name, start) for name, start, _ in intervals][:len(chords)]


_BEATS_RE = re.compile(r"\d+(?:\.\d+)?")


def chord_beats(chord: str) -> Fraction | None:
    """The beats a chord is given after a colon, whole or decimal ("Dm7:3", "G7:1.5"), exactly; or None. Anything else
    after a colon belongs to the chord's name ("C:maj7", "C:7/3")."""
    _, sep, beats = chord.rpartition(":")
    return Fraction(beats) if sep and _BEATS_RE.fullmatch(beats) else None


def parse_pitch(value: str | int, *, where: str | None = None) -> int:
    """Return a MIDI note number (C4 = 60)."""
    value = _as_written(value)
    if is_whole(value):
        number = value
    else:
        m = _PITCH_RE.fullmatch(str(value))
        if not m:
            raise BandroomError(
                "BAD_PITCH",
                f"Invalid pitch {value!r}",
                where=where,
                hint=f"Use a note name with octave where C4 = 60 (C4, F#3, Bb5) or a MIDI number {DATA_BYTE_MIN}-{DATA_BYTE_MAX}.",
            )
        letter, accidental, octave = m.group(1).upper(), m.group(2), int(m.group(3))
        number = (octave + 1) * 12 + _STEP[letter] + (1 if accidental == "#" else -1 if accidental == "b" else 0)
    if number not in DATA_BYTES:
        raise BandroomError("BAD_PITCH", f"A pitch must be {whole_range(DATA_BYTE_MIN, DATA_BYTE_MAX)} (C-1 to G9), got {value!r}", where=where)
    return number


def position_numbers(value: str) -> tuple[int, int, int] | None:
    """The bar, beat and tick a "bar:beat:tick" position writes (the tick may be negative); None when it is not one."""
    m = _POSITION_RE.fullmatch(str(value))
    return (int(m[1]), int(m[2]), Fraction(m[3]) if "/" in m[3] else int(m[3])) if m else None


def parse_position(value: str, grid: Grid, *, where: str | None = None) -> int:
    """Return a tick offset from the start of the section.

    The tick part may be negative, to place something a little before a beat
    without doing the arithmetic: ``2:1:-6`` is six ticks before bar 2. It may
    not reach back past the beat before, or before the start of the section.
    """
    numbers = position_numbers(value)
    if numbers is None:
        raise BandroomError(
            "BAD_POSITION",
            f"Invalid position {value!r}",
            where=where,
            hint="Use bar:beat:tick counted from 1, for example 1:1:0 or 5:3:240.",
        )
    bar, beat, tick = numbers
    time_sig = grid.time_sig(max(bar, 1))
    first_beat, last_beat = time_sig.beats
    _, last_tick = time_sig.ticks
    total = _ticks(bar, beat, tick, grid)
    # a negative tick, back to the beat before, is the clip's own way to write a place just before a beat
    if bar < 1 or not within(beat, first_beat, last_beat) or abs(tick) >= time_sig.ticks_per_beat or total < 0 or total >= grid.bar_end(bar):
        # a beat or tick the bar does not have now, or a place before the section on its beats now, may be one it had
        # when the position was written: that is kept
        kept = bar >= 1 and beat >= 1
        raise (NotPlayedError if kept else BandroomError)(
            "BAD_POSITION",
            f"Position {value!r} is out of range for {time_sig}" + (f" (bar {bar} is in {time_sig})" if len(grid.time_sigs) > 1 else ""),
            where=where,
            hint=(
                f"Bars start at 1, beats run {first_beat}-{last_beat}, ticks run 0-{last_tick}. "
                f"A negative tick down to -{last_tick} means that many ticks before the beat, but not before the section starts."
            ),
        )
    return total


def section_tick(value: str, grid: Grid, section_ticks: int, *, where: str | None = None) -> tuple[int, bool]:
    """Where a position written in a clip falls on its section's grid (``parse_position``), and whether that is inside
    the section (``section_ticks`` long). A place the grid does not have raises ``NotPlayedError``: it is kept."""
    tick = parse_position(value, grid, where=where)
    return tick, tick < section_ticks


def position_ticks(value: str, grid: Grid) -> int:
    """Where a position written in a clip falls on ``grid``, counted as ``parse_position`` counts it but unchecked: a
    place the section does not have now (past its end, or a beat its bar has lost) still gets a tick, to keep it in
    time order among the others."""
    numbers = position_numbers(value)
    assert numbers is not None, "positions in a clip are checked when written"
    return _ticks(*numbers, grid)


def _ticks(bar: int, beat: int, tick: int, grid: Grid) -> int:
    return grid.tick(max(bar, 1), beat, tick)  # a clip position of bar 0 or below counts from the first bar


def position_at(ticks: int, grid: Grid) -> tuple[int, int, int]:
    bar = shifted(grid.bars_in(ticks), 0, 1)
    beat, tick = divmod(shifted(ticks, grid.bar_start(bar), 0), grid.time_sig(bar).ticks_per_beat)
    return bar, shifted(beat, 0, 1), tick.numerator if isinstance(tick, Fraction) and tick.denominator == 1 else tick


def format_position(ticks: int, grid: Grid) -> str:
    return ":".join(map(str, position_at(ticks, grid)))
