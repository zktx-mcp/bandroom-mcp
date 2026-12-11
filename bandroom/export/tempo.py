"""The song's tempo over time.

A song starts at its song tempo. Tempo changes sit at a bar, a beat and
optionally a tick after the beat. A
change marked ``ramp`` is reached gradually from the change before it (a
ritardando or accelerando); otherwise the tempo jumps there.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.keys import transpose_key
from bandroom.core.layout import Layout
from bandroom.dsl.parse import TimeSig, parse_time_sig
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


def _occurrence_points(state: dict[str, Any], layout: Layout, field: str, list_field: str):
    song = state["song"]
    if not layout.occurrences:
        yield [(0, song[field], False)]
        return
    for occurrence in layout.occurrences:
        section = state["structure"]["sections"][occurrence.section]
        marks = []
        for change in occurrence.settings.get(list_field, []):
            ramp = bool(change.get("ramp"))
            if (tick := occurrence.placed_tick(change, ramp=ramp)) is not None:
                marks.append((tick, change[field], ramp))
        marks.sort(key=lambda point: (point[0], not point[2]))
        if not marks or marks[0][0] != occurrence.start_tick:
            marks.insert(0, (occurrence.start_tick, section.get(field, song[field]), False))
        if field == "key":
            marks = [(tick, transpose_key(value, occurrence.transpose), ramp) for tick, value, ramp in marks]
        yield marks


def tempo_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, float]]:
    """Tempo entries and changes in performed order, with ramps sampled in BPM."""
    out = []
    for marks in _occurrence_points(state, layout, "bpm", "tempo_map"):
        tick, bpm, _ = marks[0]
        out.append((tick, bpm))
        for tick, bpm, ramp in marks[1:]:
            before_tick, before_bpm = previous = out[-1]
            if ramp:
                for step in range(before_tick + RAMP_STEP, tick, RAMP_STEP):
                    value = before_bpm + (bpm - before_bpm) * (step - before_tick) / (tick - before_tick)
                    if value != out[-1][1]:
                        out.append((step, value))
            if (tick, bpm) != previous and (bpm != out[-1][1] or ramp):
                out.append((tick, bpm))
            elif tick > out[-1][0]:
                # A repeated value is still the anchor of the next ramp.
                out.append((tick, bpm))
    starts = {o.start_tick for o in layout.occurrences}
    return [point for i, point in enumerate(out) if not i or point[0] in starts or point[1] != out[i - 1][1]]


def key_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    out = []
    for marks in _occurrence_points(state, layout, "key", "key_changes"):
        for i, (tick, key, _) in enumerate(marks):
            if not i or out[-1][1] != key:
                out.append((tick, key))
    return out


def signature_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, TimeSig]]:
    if not layout.bars:
        return [(0, parse_time_sig(state["song"]["time_sig"]))]
    starts = {o.start_tick for o in layout.occurrences}
    return [(bar.start, bar.time_sig) for i, bar in enumerate(layout.bars)
            if bar.start in starts or bar.time_sig != layout.bars[i - 1].time_sig]
