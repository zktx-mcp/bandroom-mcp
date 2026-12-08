"""The song's tempo over time.

A song starts at its project tempo. Tempo changes sit at a bar, a beat and
optionally a tick after the beat. A
change marked ``ramp`` is reached gradually from the change before it (a
ritardando or accelerando); otherwise the tempo jumps there.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.state import bar_table, tick_at

# A gradual change is written as a small step this often, in ticks (480 per quarter note).
RAMP_STEP = 120


def tempo_points(state: dict[str, Any]) -> list[tuple[int, float]]:
    """(tick, bpm) wherever the tempo changes, in time order, starting at tick 0. Gradual changes are already stepped."""
    project = state["project"]
    bars = bar_table(state)
    changes = (state.get("skeleton") or {}).get("tempo_map") or []
    out: list[tuple[int, float]] = [(0, project["bpm"])]
    for change in changes:
        tick = tick_at(bars, change["bar"], change.get("beat", 1), change.get("tick", 0))
        before_tick, before_bpm = out[-1]
        if change.get("ramp") and tick > before_tick:
            for step in range(before_tick + RAMP_STEP, tick, RAMP_STEP):
                out.append((step, before_bpm + (change["bpm"] - before_bpm) * (step - before_tick) / (tick - before_tick)))
        if tick == 0:
            out[0] = (0, change["bpm"])  # a change on the first beat replaces the starting tempo
        else:
            out.append((tick, change["bpm"]))
    return out
