"""Parsers for the small notations every clip kind shares.

All arithmetic is in integer ticks (PPQ 480) so results are identical on every
platform.

- position ``bar:beat:tick``: 1-based bar and beat, 0-based tick, relative to
  the start of the section. The beat unit is the time signature denominator.
- duration ``1n 2n 4n 8n 16n 32n`` with ``.`` for dotted and ``t`` for triplet
  (``8t`` = a third of a quarter note), or a plain tick count.
- pitch: scientific pitch with C4 = 60 (``C4``, ``F#3``, ``Bb5``) or a MIDI
  number 0-127.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from functools import cached_property
from itertools import accumulate
from fractions import Fraction

from bandroom.errors import BandroomError, NotPlayedError
from bandroom.jsonutil import whole_range

PPQ = 480

_LENGTH_RE = re.compile(r"(1|2|4|8|16|32)n(\.?)|(2|4|8|16|32)t")
_PITCH_RE = re.compile(r"([A-Ga-g])(#|b)?(-1|[0-9])")
_POSITION_RE = re.compile(r"(\d+):(\d+):(-?\d+)")
# A MIDI time signature: a numerator of 1-255 over a power of two; up to 128, where a beat is still a whole number of ticks.
_TIME_SIG_RE = re.compile(r"(\d{1,3})/(1|2|4|8|16|32|64|128)")
_STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass(frozen=True)
class TimeSig:
    numerator: int
    denominator: int

    @property
    def ticks_per_beat(self) -> int:
        return PPQ * 4 // self.denominator

    @property
    def ticks_per_bar(self) -> int:
        return self.numerator * self.ticks_per_beat

    def __str__(self) -> str:
        return f"{self.numerator}/{self.denominator}"


@dataclass(frozen=True)
class Grid:
    """The bars of a stretch of music (a section), each with its own time signature.

    Positions inside a clip are counted on this grid. Bars past the last one
    listed continue in the last one's time signature.
    """

    time_sigs: tuple[TimeSig, ...]

    def time_sig(self, bar: int) -> TimeSig:
        """The time signature of bar ``bar`` (1-based)."""
        return self.time_sigs[min(bar, len(self.time_sigs)) - 1]

    @cached_property
    def _starts(self) -> list[int]:
        """Where each listed bar starts, and where the bars after them start: the sums, made once."""
        return list(accumulate((m.ticks_per_bar for m in self.time_sigs), initial=0))

    def bar_start(self, bar: int) -> int:
        """The tick where bar ``bar`` (1-based) starts."""
        listed = min(bar - 1, len(self.time_sigs))
        return self._starts[listed] + (bar - 1 - listed) * self.time_sigs[-1].ticks_per_bar

    def bars_in(self, ticks: int) -> int:
        """How many whole bars fit in ``ticks``."""
        last = self._starts[-1]
        if ticks >= last:
            return len(self.time_sigs) + (ticks - last) // self.time_sigs[-1].ticks_per_bar
        return max(0, bisect_right(self._starts, ticks) - 1)

    def __str__(self) -> str:
        names = sorted({str(m) for m in self.time_sigs})
        return names[0] if len(names) == 1 else ", ".join(names)


def parse_time_sig(text: str, *, where: str | None = None) -> TimeSig:
    m = _TIME_SIG_RE.fullmatch(str(text))
    if not m or not 1 <= int(m.group(1)) <= 255:
        raise BandroomError(
            "BAD_TIME_SIG",
            f"Invalid time signature {text!r}",
            where=where,
            hint="Use numerator/denominator, for example 4/4, 3/4 or 6/8: a numerator of 1-255 over 1, 2, 4, 8, 16, 32, 64 or 128.",
        )
    return TimeSig(int(m.group(1)), int(m.group(2)))


def parse_duration(value: str | int, *, where: str | None = None) -> int:
    """Return a duration in ticks."""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, int):
        if value <= 0:
            raise BandroomError("BAD_DURATION", f"Duration must be positive, got {value}", where=where)
        return value
    text = str(value)
    m = _LENGTH_RE.fullmatch(text)
    if not m:
        raise BandroomError(
            "BAD_DURATION",
            f"Invalid duration {text!r}",
            where=where,
            hint="Use 1n 2n 4n 8n 16n 32n, add '.' for dotted (4n.), use 8t for triplets, or give ticks as a number, not text (480 per quarter note).",
        )
    if m.group(1):
        base = PPQ * 4 // int(m.group(1))
        return base + base // 2 if m.group(2) else base
    return PPQ * 4 // int(m.group(3)) * 2 // 3


_PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(number: int) -> str:
    """The name of a MIDI note number (60 = C4)."""
    return f"{_PITCH_NAMES[number % 12]}{number // 12 - 1}"


def chord_bars(text: str | None) -> list[list[str]]:
    """Chords as written, bar by bar: '|' separates bars, and a bar line before the first bar or after the last is allowed, as on a chord chart."""
    text = (text or "").strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [bar.split() for bar in text.split("|")] if text.strip() else []


def chord_text(bars: list[list[str]]) -> str:
    """Chords bar by bar as recorded, read back by ``chord_bars`` as these same bars: bars separated by ' | ', with a bar
    line before an empty first bar, so it is not read as the bar line a chart may start with."""
    text = " | ".join(" ".join(bar) for bar in bars)
    return f"|{text}" if bars and not bars[0] and len(bars) > 1 else text


def chord_lengths(chords: list[str], beats_in_bar: int) -> list[Fraction] | None:
    """How many beats each chord of one bar lasts: a bar with one chord (or none) is one stretch; chords that all give
    their beats ("Dm7:3 G7:1") last that long, which must fill the bar; chords that give none share the bar evenly.
    None when the beats are given for some chords only, or do not fill the bar."""
    if len(chords) < 2:
        return [Fraction(beats_in_bar)]
    given = [chord_beats(chord) for chord in chords]
    if all(b is None for b in given):
        return [Fraction(beats_in_bar, len(chords))] * len(chords)
    lengths = [b for b in given if b is not None and b > 0]
    return lengths if len(lengths) == len(chords) and sum(lengths) == beats_in_bar else None


def chord_offsets(chords: list[str], beats_in_bar: int) -> list[Fraction | None]:
    """The beat, counted from 0, where each chord of one bar starts, as ``chord_lengths`` reads the bar; None for a chord
    that starts past the beats the bar has now (it had more when the chords were written): kept but not played."""
    given = [chord_beats(chord) for chord in chords]
    if len(chords) < 2 or all(b is None for b in given):
        return [Fraction(beats_in_bar * i, max(len(chords), 1)) for i in range(len(chords))]
    out: list[Fraction | None] = []
    at = Fraction(0)
    for beats in given:
        out.append(at if at < beats_in_bar else None)
        at += beats or 0
    return out


def chord_places(chords: list[str]) -> list[Fraction]:
    """Where each chord of one bar starts as written: the beat, counted from 0, when the chords give their beats
    ("Dm7:3 G7:1"); otherwise the share of the bar before it, whatever its beats (they share the bar evenly: the second
    of "Dm G" starts at 1/2, as the third of "F Am G C" does)."""
    if len(chords) < 2 or any(chord_beats(chord) is None for chord in chords):
        return [Fraction(i, len(chords)) for i in range(len(chords))]
    out: list[Fraction] = []
    at = Fraction(0)
    for chord in chords:
        out.append(at)
        at += chord_beats(chord) or 0
    return out


_BEATS_RE = re.compile(r"\d+(?:\.\d+)?")


def chord_beats(chord: str) -> Fraction | None:
    """The beats a chord is given after a colon, whole or decimal ("Dm7:3", "G7:1.5"), exactly; or None. Anything else
    after a colon belongs to the chord's name ("C:maj7", "C:7/3")."""
    _, sep, beats = chord.rpartition(":")
    return Fraction(beats) if sep and _BEATS_RE.fullmatch(beats) else None


def parse_pitch(value: str | int, *, where: str | None = None) -> int:
    """Return a MIDI note number (C4 = 60)."""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, int):
        number = value
    else:
        m = _PITCH_RE.fullmatch(str(value))
        if not m:
            raise BandroomError(
                "BAD_PITCH",
                f"Invalid pitch {value!r}",
                where=where,
                hint="Use a note name with octave where C4 = 60 (C4, F#3, Bb5) or a MIDI number 0-127.",
            )
        letter, accidental, octave = m.group(1).upper(), m.group(2), int(m.group(3))
        number = (octave + 1) * 12 + _STEP[letter] + (1 if accidental == "#" else -1 if accidental == "b" else 0)
    if not 0 <= number <= 127:
        raise BandroomError("BAD_PITCH", f"A pitch must be {whole_range(0, 127)} (C-1 to G9), got {value!r}", where=where)
    return number


def parse_position(value: str, grid: Grid, *, where: str | None = None) -> int:
    """Return a tick offset from the start of the section.

    The tick part may be negative, to place something a little before a beat
    without doing the arithmetic: ``2:1:-6`` is six ticks before bar 2. It may
    not reach back past the beat before, or before the start of the section.
    """
    m = _POSITION_RE.fullmatch(str(value))
    if not m:
        raise BandroomError(
            "BAD_POSITION",
            f"Invalid position {value!r}",
            where=where,
            hint="Use bar:beat:tick counted from 1, for example 1:1:0 or 5:3:240.",
        )
    bar, beat, tick = (int(g) for g in m.groups())
    time_sig = grid.time_sig(max(bar, 1))
    per_beat = time_sig.ticks_per_beat
    total = _ticks(bar, beat, tick, grid)
    if bar < 1 or not 1 <= beat <= time_sig.numerator or not -per_beat < tick < per_beat or total < 0:
        # a beat or tick the bar does not have now, or a place before the section on its beats now, may be one it had
        # when the position was written: that is kept
        kept = bar >= 1 and beat >= 1
        raise (NotPlayedError if kept else BandroomError)(
            "BAD_POSITION",
            f"Position {value!r} is out of range for {time_sig}" + (f" (bar {bar} is in {time_sig})" if len(grid.time_sigs) > 1 else ""),
            where=where,
            hint=(
                f"Bars start at 1, beats run 1-{time_sig.numerator}, ticks run 0-{per_beat - 1}. "
                f"A negative tick down to -{per_beat - 1} means that many ticks before the beat, but not before the section starts."
            ),
        )
    return total


def position_ticks(value: str, grid: Grid) -> int:
    """Where a position written in a clip falls on ``grid``, counted as ``parse_position`` counts it but unchecked: a
    place the section does not have now (past its end, or a beat its bar has lost) still gets a tick, to keep it in
    time order among the others."""
    m = _POSITION_RE.fullmatch(str(value))
    assert m, "positions in a clip are checked when written"
    return _ticks(*(int(g) for g in m.groups()), grid)


def _ticks(bar: int, beat: int, tick: int, grid: Grid) -> int:
    return grid.bar_start(max(bar, 1)) + (beat - 1) * grid.time_sig(max(bar, 1)).ticks_per_beat + tick


def format_position(ticks: int, grid: Grid) -> str:
    bar = grid.bars_in(ticks) + 1
    beat, tick = divmod(ticks - grid.bar_start(bar), grid.time_sig(bar).ticks_per_beat)
    return f"{bar}:{beat + 1}:{tick}"
