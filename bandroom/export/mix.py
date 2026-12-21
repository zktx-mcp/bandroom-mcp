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

from bandroom.dsl.automation import MIX_CONTROLLERS
from bandroom.dsl.parse import Grid, chord_bars, chord_ticks, shifted
from bandroom.core.gm import family
from bandroom.core.layout import among
from bandroom.core.state import body_drums
from bandroom.midi.numbers import CENTER_7_BIT, DATA_BYTE_MAX

# A track's mix levels by name, in order, each with the controller that carries it: the controllers the one
# declaration marks as mix levels (``dsl.automation.CONTROLLERS``).
MIX_LEVELS = MIX_CONTROLLERS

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
        return {name: getattr(self, name) or 0 for name in MIX_LEVELS}

    def levels(self) -> dict[int, int]:
        """The levels the track starts with, by controller (``MIX_LEVELS``); a chorus or delay send never set sends none."""
        return {number: level for name, number in MIX_LEVELS.items() if (level := getattr(self, name)) is not None}


DRUMS = Mix(volume=96, pan=CENTER_7_BIT, reverb=25)

# One entry per General MIDI family (program // 8).
_FAMILIES = (
    Mix(100, CENTER_7_BIT, 45),  # piano (the acoustic and electric pianos pedal: see PEDALLED)
    Mix(84, 84, 65),  # chromatic percussion
    Mix(84, 54, 50),  # organ
    Mix(88, 40, 40),  # guitar
    Mix(100, CENTER_7_BIT, 10),  # bass
    Mix(92, 60, 60),  # solo strings
    Mix(86, CENTER_7_BIT, 70),  # ensemble
    Mix(88, 72, 60),  # brass
    Mix(90, 58, 55),  # reed
    Mix(96, CENTER_7_BIT, 55),  # pipe
    Mix(92, CENTER_7_BIT, 45),  # synth lead
    Mix(80, CENTER_7_BIT, 70),  # synth pad
    Mix(80, CENTER_7_BIT, 60),  # synth effects
    Mix(88, 50, 50),  # ethnic
    Mix(90, 76, 45),  # percussive
    Mix(80, CENTER_7_BIT, 40),  # sound effects
)

# Instruments that sit somewhere else than the rest of their family.
_PROGRAMS = {
    40: Mix(92, 50, 60),  # violin
    41: Mix(92, 58, 60),  # viola
    42: Mix(92, 76, 60),  # cello
    43: Mix(94, 84, 55),  # contrabass
    46: Mix(88, 38, 65),  # harp
    47: Mix(96, 72, 65),  # timpani
    52: Mix(84, CENTER_7_BIT, 75),  # choir
    60: Mix(88, 48, 65),  # french horn
}


# Programs that get the automatic sustain pedal: acoustic and electric pianos, not harpsichord or clavinet.
PEDALLED = range(0, 6)


def mix_for(instrument: dict[str, Any]) -> Mix:
    if body_drums(instrument):
        return DRUMS
    program = instrument["program"]
    base = _PROGRAMS.get(program) or _FAMILIES[family(program)]
    return Mix(base.volume, base.pan, base.reverb, pedal=program in PEDALLED, chorus=base.chorus)


def track_mix(instrument: dict[str, Any], own: dict[str, int] | None) -> Mix:
    """The instrument's default mix with the track's own levels on top."""
    base = mix_for(instrument)
    own = own or {}
    return Mix(**{name: own.get(name, getattr(base, name)) for name in MIX_LEVELS}, pedal=base.pedal)


def chord_starts(text: str | None, bars: int, grid: Grid) -> list[int]:
    """Chart-and-bar lift ticks, rounded to the nearest tick with halves up."""
    written = chord_bars(text)
    out: set[int] = set()
    for bar in range(1, bars + 1):
        start = grid.bar_start(bar)
        time_sig = grid.time_sig(bar)
        for _, first, _ in chord_ticks(written[shifted(bar, 1, 0)] if among(len(written), bar) else [], time_sig):
            out.add(shifted(math.floor(first + Fraction(1, 2)), 0, start))
    return sorted(tick for tick in out if tick < grid.bar_end(bars))


def section_lifts(section: dict[str, Any], grid: Grid) -> list[int]:
    """The automatic pedal in source ticks, including saved coverage."""
    saved = section.get("pedal_lifts", {})
    end = grid.bar_end(section["bars"])
    coverage = saved.get("end_tick", 0)
    return [
        *(tick for tick in saved.get("lift_ticks", []) if tick < end),
        *(tick for tick in chord_starts(section.get("chords"), section["bars"], grid) if tick >= coverage),
    ]


def pedal_changes(changes: list[int], end: int) -> list[tuple[int, int]]:
    """(tick, value) sustain events for one stretch of playing.

    The pedal lifts at every chord change and goes down again a moment later,
    and lifts for good at the end. A return belongs to its own lift: it goes down only before the next lift and the
    end, so a lift is never overridden by the return of an earlier one (``changes`` may hold a tick more than once and
    in any order: bars, chords, saved lifts and repeated passes).
    """
    lifts = sorted(set(changes))
    events: list[tuple[int, int]] = []
    for tick, after in zip(lifts, [*lifts[1:], end]):
        events.append((tick, 0))
        if tick + PEDAL_GAP_TICKS < min(after, end):
            events.append((tick + PEDAL_GAP_TICKS, DATA_BYTE_MAX))
    return [*events, (end, 0)]
