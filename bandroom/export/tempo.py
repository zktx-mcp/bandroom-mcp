"""The song's tempo over time.

A song starts at its song tempo. Tempo changes sit at a bar, a beat and
optionally a tick after the beat. A
change marked ``ramp`` is reached gradually from the change before it (a
ritardando or accelerando); otherwise the tempo jumps there.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.layout import Layout
from bandroom.jsonutil import is_number

# A gradual change is written as a small step this often, in ticks (480 per quarter note).
RAMP_STEP = 120
# A MIDI file's set-tempo event holds microseconds per quarter note in three bytes.
MAX_MICROSECONDS = 0xFFFFFF


def microseconds_per_quarter(bpm: float) -> int:
    """The tempo as a MIDI file's set-tempo event holds it."""
    return round(60_000_000 / bpm)


def fits_midi(bpm: object) -> bool:
    """A tempo in quarter notes per minute that a set-tempo event can hold: from about 3.58 (the most microseconds
    per quarter note) to 60,000,000 (one microsecond)."""
    return is_number(bpm, 60_000_000 / MAX_MICROSECONDS, 60_000_000)


def tempo_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, float]]:
    """(tick, bpm) wherever the tempo changes, in time order, starting at tick 0. Gradual changes are already stepped.
    A change whose position the song does not have now is kept but not played."""
    song = state["song"]
    changes = (state.get("structure") or {}).get("tempo_map") or []
    out: list[tuple[int, float]] = [(0, song["bpm"])]
    for change in changes:
        tick = layout.played_tick(change, at_end=bool(change.get("ramp")))
        if tick is None:
            continue
        before_tick, before_bpm = out[-1]
        if change.get("ramp") and tick > before_tick:
            for step in range(before_tick + RAMP_STEP, tick, RAMP_STEP):
                out.append((step, before_bpm + (change["bpm"] - before_bpm) * (step - before_tick) / (tick - before_tick)))
        if tick == 0:
            out[0] = (0, change["bpm"])  # a change on the first beat replaces the starting tempo
        else:
            out.append((tick, change["bpm"]))
    return out
