"""The mix each track starts with in the exported MIDI: channel volume, pan,
reverb send, chorus send and delay send (CC94, the GS delay), plus the pianos'
automatic sustain pedal.

The starting values come from the General MIDI instrument family, so a song
does not come out dry, centered and all at one level; a track's own mix
settings replace them. They are ordinary controller events; a DAW can change
or delete them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from bandroom.dsl.parse import Grid, chord_bars, chord_intervals

VOLUME, PAN, SUSTAIN, REVERB, CHORUS, DELAY = 7, 10, 64, 91, 93, 94
CENTER = 64
# How long after a chord change the pedal goes back down, so the new chord is
# caught and the old one is not.
PEDAL_GAP_TICKS = 30


@dataclass(frozen=True)
class Mix:
    volume: int
    pan: int
    reverb: int
    pedal: bool = False
    chorus: int | None = None  # no chorus message unless the track sets one
    delay: int | None = None  # no delay message unless the track sets one

    def settings(self) -> dict[str, int]:
        """The levels as a track reports them; a chorus or delay send never set is 0."""
        return {"volume": self.volume, "pan": self.pan, "reverb": self.reverb, "chorus": self.chorus or 0, "delay": self.delay or 0}


DRUMS = Mix(volume=96, pan=CENTER, reverb=25)

# One entry per General MIDI family (program // 8).
_FAMILIES = (
    Mix(100, CENTER, 45),  # piano (the acoustic and electric pianos pedal: see PEDALLED)
    Mix(84, 84, 65),  # chromatic percussion
    Mix(84, 54, 50),  # organ
    Mix(88, 40, 40),  # guitar
    Mix(100, CENTER, 10),  # bass
    Mix(92, 60, 60),  # solo strings
    Mix(86, CENTER, 70),  # ensemble
    Mix(88, 72, 60),  # brass
    Mix(90, 58, 55),  # reed
    Mix(96, CENTER, 55),  # pipe
    Mix(92, CENTER, 45),  # synth lead
    Mix(80, CENTER, 70),  # synth pad
    Mix(80, CENTER, 60),  # synth effects
    Mix(88, 50, 50),  # ethnic
    Mix(90, 76, 45),  # percussive
    Mix(80, CENTER, 40),  # sound effects
)

# Instruments that sit somewhere else than the rest of their family.
_PROGRAMS = {
    40: Mix(92, 50, 60),  # violin
    41: Mix(92, 58, 60),  # viola
    42: Mix(92, 76, 60),  # cello
    43: Mix(94, 84, 55),  # contrabass
    46: Mix(88, 38, 65),  # harp
    47: Mix(96, 72, 65),  # timpani
    52: Mix(84, CENTER, 75),  # choir
    60: Mix(88, 48, 65),  # french horn
}


# Programs that get the automatic sustain pedal: acoustic and electric pianos, not harpsichord or clavinet.
PEDALLED = range(0, 6)


def mix_for(instrument: dict[str, Any]) -> Mix:
    if instrument.get("drums"):
        return DRUMS
    program = instrument["program"]
    base = _PROGRAMS.get(program) or _FAMILIES[program // 8]
    return Mix(base.volume, base.pan, base.reverb, pedal=program in PEDALLED, chorus=base.chorus)


def track_mix(instrument: dict[str, Any], own: dict[str, int] | None) -> Mix:
    """The instrument's default mix with the track's own levels on top."""
    base = mix_for(instrument)
    own = own or {}
    return Mix(
        volume=own.get("volume", base.volume),
        pan=own.get("pan", base.pan),
        reverb=own.get("reverb", base.reverb),
        pedal=base.pedal,
        chorus=own.get("chorus", base.chorus),
        delay=own.get("delay", base.delay),
    )


def chord_starts(text: str | None, bars: int, grid: Grid) -> list[int]:
    """Chart-and-bar lift ticks, rounded to the nearest tick with halves up."""
    written = chord_bars(text)
    out: set[int] = set()
    for bar in range(1, bars + 1):
        start = grid.bar_start(bar)
        time_sig = grid.time_sig(bar)
        intervals = chord_intervals(written[bar - 1] if bar <= len(written) else [], time_sig.numerator)
        for _, beat, _ in intervals:
            out.add(start + math.floor(beat * time_sig.ticks_per_beat + Fraction(1, 2)))
    return sorted(tick for tick in out if tick < grid.bar_start(bars + 1))


def section_lifts(section: dict[str, Any], grid: Grid) -> list[int]:
    """The automatic pedal in source ticks, including saved coverage."""
    saved = section.get("pedal_lifts", {})
    end = grid.bar_start(section["bars"] + 1)
    coverage = saved.get("end_tick", 0)
    return [
        *(tick for tick in saved.get("lift_ticks", []) if tick < end),
        *(tick for tick in chord_starts(section.get("chords"), section["bars"], grid) if tick >= coverage),
    ]


def pedal_changes(changes: list[int], end: int) -> list[tuple[int, int]]:
    """(tick, value) sustain events for one stretch of playing.

    The pedal lifts at every chord change and goes down again a moment later,
    and lifts for good at the end.
    """
    events = [(tick, 0) for tick in changes] + [(tick + PEDAL_GAP_TICKS, 127) for tick in changes if tick + PEDAL_GAP_TICKS < end]
    return sorted([*events, (end, 0)])
