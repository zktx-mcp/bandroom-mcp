"""Parsers for the small notations every clip kind shares.

All arithmetic is in integer ticks (PPQ 480) so results are identical on every
platform.

- position ``bar:beat:tick``: 1-based bar and beat, 0-based tick, relative to
  the start of the section. The beat unit is the time signature denominator.
- length ``1n 2n 4n 8n 16n 32n`` with ``.`` for dotted and ``t`` for triplet
  (``8t`` = a third of a quarter note), or a plain tick count.
- pitch: scientific pitch with C4 = 60 (``C4``, ``F#3``, ``Bb5``) or a MIDI
  number 0-127.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from bandroom.errors import BandroomError

PPQ = 480

_LENGTH_RE = re.compile(r"^(1|2|4|8|16|32)n(\.?)$|^(2|4|8|16|32)t$")
_PITCH_RE = re.compile(r"^([A-Ga-g])(#|b)?(-1|[0-9])$")
_POSITION_RE = re.compile(r"^(\d+):(\d+):(-?\d+)$")
_TIME_SIG_RE = re.compile(r"^(\d{1,2})/(1|2|4|8|16|32)$")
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


def parse_time_sig(text: str, *, where: str | None = None) -> TimeSig:
    m = _TIME_SIG_RE.match(str(text))
    if not m or not 1 <= int(m.group(1)) <= 32:
        raise BandroomError(
            "BAD_TIME_SIG",
            f"Invalid time signature {text!r}",
            where=where,
            hint="Use numerator/denominator, for example 4/4, 3/4 or 6/8.",
        )
    return TimeSig(int(m.group(1)), int(m.group(2)))


def parse_length(value: str | int, *, where: str | None = None) -> int:
    """Return a length in ticks."""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, int):
        if value <= 0:
            raise BandroomError("BAD_LENGTH", f"Length must be positive, got {value}", where=where)
        return value
    text = str(value)
    m = _LENGTH_RE.match(text)
    if not m:
        raise BandroomError(
            "BAD_LENGTH",
            f"Invalid length {text!r}",
            where=where,
            hint="Use 1n 2n 4n 8n 16n 32n, add '.' for dotted (4n.), use 8t for triplets, or give ticks as a number, not text (480 per quarter note).",
        )
    if m.group(1):
        base = PPQ * 4 // int(m.group(1))
        return base + base // 2 if m.group(2) else base
    return PPQ * 4 // int(m.group(3)) * 2 // 3


def parse_pitch(value: str | int, *, where: str | None = None) -> int:
    """Return a MIDI note number (C4 = 60)."""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, int):
        number = value
    else:
        m = _PITCH_RE.match(str(value))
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
        raise BandroomError("BAD_PITCH", f"Pitch {value!r} is outside MIDI range 0-127", where=where)
    return number


def parse_position(value: str, time_sig: TimeSig, *, where: str | None = None) -> int:
    """Return a tick offset from the start of the section.

    The tick part may be negative, to place something a little before a beat
    without doing the arithmetic: ``2:1:-6`` is six ticks before bar 2. It may
    not reach back past the beat before, or before the start of the section.
    """
    m = _POSITION_RE.match(str(value))
    if not m:
        raise BandroomError(
            "BAD_POSITION",
            f"Invalid position {value!r}",
            where=where,
            hint="Use bar:beat:tick counted from 1, for example 1:1:0 or 5:3:240.",
        )
    bar, beat, tick = (int(g) for g in m.groups())
    per_beat = time_sig.ticks_per_beat
    total = (bar - 1) * time_sig.ticks_per_bar + (beat - 1) * per_beat + tick
    if bar < 1 or not 1 <= beat <= time_sig.numerator or not -per_beat < tick < per_beat or total < 0:
        raise BandroomError(
            "BAD_POSITION",
            f"Position {value!r} is out of range for {time_sig}",
            where=where,
            hint=(
                f"Bars start at 1, beats run 1-{time_sig.numerator}, ticks run 0-{per_beat - 1}. "
                f"A negative tick down to -{per_beat - 1} means that many ticks before the beat, but not before the section starts."
            ),
        )
    return total


def format_position(ticks: int, time_sig: TimeSig) -> str:
    bar, rest = divmod(ticks, time_sig.ticks_per_bar)
    beat, tick = divmod(rest, time_sig.ticks_per_beat)
    return f"{bar + 1}:{beat + 1}:{tick}"
