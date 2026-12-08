"""A default mix for the exported MIDI: channel volume, pan, reverb send and
the piano's sustain pedal.

Bandroom has no mixer. These are fixed starting values chosen per General MIDI
instrument family, so a song does not come out dry, centered and all at one
level. They are ordinary controller events; a DAW can change or delete them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.dsl.parse import Grid, TimeSig, as_grid

VOLUME, PAN, SUSTAIN, REVERB, CHORUS = 7, 10, 64, 91, 93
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
    )


def chord_starts(harmony: str | None, bars: int, time_sig: TimeSig | Grid) -> list[int]:
    """Ticks, relative to the section, where the harmony changes.

    Bars are separated by ``|``. Chords in a bar share it evenly unless every
    one gives its beats (``Dm7:3 G7:1``). A bar without harmony changes once,
    at its start.
    """
    grid = as_grid(time_sig)
    written = [bar.split() for bar in (harmony or "").split("|")]
    out: list[int] = []
    for bar in range(bars):
        start = grid.bar_start(bar + 1)
        meter = grid.meter(bar + 1)
        chords = written[bar] if bar < len(written) else []
        beats = [_beats(chord) for chord in chords]
        if len(chords) < 2:
            out.append(start)
        elif all(b is not None for b in beats):
            at = 0.0
            for b in beats:
                out.append(start + round(at * meter.ticks_per_beat))
                at += b or 0.0
        else:
            out += [start + i * meter.ticks_per_bar // len(chords) for i in range(len(chords))]
    return sorted({tick for tick in out if tick < grid.bar_start(bars + 1)})


def _beats(chord: str) -> float | None:
    _, sep, beats = chord.rpartition(":")
    try:
        return float(beats) if sep else None
    except ValueError:
        return None


def pedal_changes(changes: list[int], end: int) -> list[tuple[int, int]]:
    """(tick, value) sustain events for one stretch of playing.

    The pedal lifts at every chord change and goes down again a moment later,
    and lifts for good at the end.
    """
    events = [(tick, 0) for tick in changes] + [(tick + PEDAL_GAP_TICKS, 127) for tick in changes if tick + PEDAL_GAP_TICKS < end]
    return sorted([*events, (end, 0)])
