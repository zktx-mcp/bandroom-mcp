"""The song's tempo over time.

A song starts at its song tempo. Tempo changes sit at a bar, a beat and
optionally a tick after the beat. A
change marked ``ramp`` is reached gradually from the change before it (a
ritardando or accelerando); otherwise the tempo jumps there.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.keys import transpose_key
from bandroom.core.layout import Layout, Occurrence, lane_changes, played_events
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


def _written_marks(state: dict[str, Any], occurrence: Occurrence, field: str, list_field: str) -> list[tuple[int, Any, bool]]:
    """An occurrence's marks on its written form, the entry first: every mark the written form has a place for,
    whether its bar plays or not. A mark with no place makes nothing."""
    song, section = state["song"], state["structure"]["sections"][occurrence.section]
    marks = []
    for change in occurrence.settings.get(list_field, []):
        ramp = bool(change.get("ramp"))
        if (tick := occurrence.written_tick(change, ramp=ramp)) is not None:
            marks.append((tick, change[field], ramp))
    marks.sort(key=lambda point: (point[0], not point[2]))  # an arrival comes before a jump at the same place
    if not marks or marks[0][0] != 0:
        marks.insert(0, (0, section.get(field, song[field]), False))
    return marks


def tempo_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, float]]:
    """Tempo entries and changes in performed order, with ramps sampled in BPM. Each occurrence's tempo is worked out on
    its written form, steps counted from each ramp's anchor, and its changes decided there (``lane_changes``), then
    played: a ramp's steps and its arrival go on from what came before, a jump starts there."""
    if not layout.occurrences:
        return [(0, state["song"]["bpm"])]
    out = []
    for occurrence in layout.occurrences:
        marks = _written_marks(state, occurrence, "bpm", "tempo_map")
        anchor, bpm, _ = marks[0]
        events = [(anchor, bpm, False)]
        for tick, target, ramp in marks[1:]:
            if ramp:
                events.extend(
                    (step, bpm + (target - bpm) * (step - anchor) / (tick - anchor), True)
                    for step in range(anchor + RAMP_STEP, tick, RAMP_STEP)
                )
            events.append((tick, target, ramp))
            anchor, bpm = tick, target
        out.extend(played_events(lane_changes(events), occurrence, layout.end))
    return out


def key_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    """Key entries and changes in performed order. A key change starts where it is written, so the song's end plays
    none."""
    if not layout.occurrences:
        return [(0, state["song"]["key"])]
    out = []
    for occurrence in layout.occurrences:
        marks = _written_marks(state, occurrence, "key", "key_changes")
        events = [(tick, transpose_key(key, occurrence.transpose), False) for tick, key, _ in marks]
        out.extend(played_events(lane_changes(events), occurrence, layout.end))
    return out


def signature_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, TimeSig]]:
    if not layout.bars:
        return [(0, parse_time_sig(state["song"]["time_sig"]))]
    starts = {o.start_tick for o in layout.occurrences}
    return [(bar.start, bar.time_sig) for i, bar in enumerate(layout.bars)
            if bar.start in starts or bar.time_sig != layout.bars[i - 1].time_sig]
