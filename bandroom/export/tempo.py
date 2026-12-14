"""The song's tempo over time, and its one mapping between ticks and seconds.

A song starts at its song tempo. Tempo changes sit at a bar, a beat and
optionally a tick after the beat. A
change marked ``ramp`` is reached gradually from the change before it (a
ritardando or accelerando); otherwise the tempo jumps there.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bandroom.core.keys import transpose_key
from bandroom.core.layout import Layout, Occurrence, address_order, lane_changes, played_events
from bandroom.dsl.parse import PPQ, TimeSig, parse_time_sig
from bandroom.jsonutil import is_number
from bandroom.spans import from_start, span_at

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
    marks.sort(key=lambda point: address_order((point[0],), point[2]))  # an arrival comes before a jump at the same place
    if not marks or marks[0][0] != 0:
        marks.insert(0, (0, section.get(field, song[field]), False))
    return marks


def _lane_points(state: dict[str, Any], layout: Layout, field: str, list_field: str,
                 events_of: Callable[[Occurrence, list[tuple[int, Any, bool]]], list[tuple[int, Any, bool]]]) -> list[tuple[int, Any]]:
    """A song lane set per occurrence (tempo, key) in performed order: each occurrence's marks on its written form
    (``_written_marks``) made into its events (``events_of``), its changes decided there (``lane_changes``), then
    played. A song with no occurrences holds its song value from the start."""
    if not layout.occurrences:
        return [(0, state["song"][field])]
    out = []
    for occurrence in layout.occurrences:
        events = events_of(occurrence, _written_marks(state, occurrence, field, list_field))
        out.extend(played_events(lane_changes(events), occurrence, layout.end))
    return out


def tempo_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, float]]:
    """Tempo entries and changes in performed order, with ramps sampled in BPM. Each occurrence's tempo is worked out on
    its written form, steps counted from each ramp's anchor, and its changes decided there (``lane_changes``), then
    played: a ramp's steps and its arrival go on from what came before, a jump starts there."""
    def events_of(occurrence: Occurrence, marks: list[tuple[int, Any, bool]]) -> list[tuple[int, Any, bool]]:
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
        return events

    return _lane_points(state, layout, "bpm", "tempo_map", events_of)


def _seconds_at(change: tuple[int, float, int, float], tick: float) -> float:
    """Where ``tick`` falls in seconds, in the time a tempo change (tick, seconds, microseconds per quarter note, BPM)
    holds from its tick on."""
    start, seconds, micros, _ = change
    return seconds + (tick - start) * micros / 1_000_000 / PPQ


@dataclass(frozen=True)
class TimeMap:
    """The song's time: where each tempo starts, in ticks and in seconds, and the tempo from there on, as the MIDI
    carries it (whole microseconds per quarter note). It is the one place Bandroom turns ticks into seconds and back:
    the views, the studio, the engine run and any later input that keeps time with the song read it, and nothing else
    adds up the tempo."""

    # (tick, seconds, microseconds per quarter note, BPM), one per tick where a tempo starts, in order
    changes: tuple[tuple[int, float, int, float], ...]
    end: int

    def _at(self, value: float, column: int) -> tuple[int, float, int, float]:
        return span_at(self.changes, value, column) or self.changes[0]

    def seconds(self, tick: float) -> float:
        return _seconds_at(self._at(tick, 0), tick)

    def tick(self, seconds: float) -> float:
        start, at, micros, _ = self._at(seconds, 1)
        return start + (seconds - at) * 1_000_000 * PPQ / micros

    def bpm(self, tick: float) -> float:
        """The tempo in effect at a tick, as written (a ramp's step as sampled)."""
        return self._at(tick, 0)[3]

    @property
    def length(self) -> float:
        """How long the song lasts, in seconds."""
        return self.seconds(self.end)

    def breakpoints(self) -> list[tuple[int, float, float]]:
        """(tick, seconds, BPM from there on) at every tempo change and at the end: between two of them seconds follow
        ticks in a straight line, so a reader that only interpolates keeps the song's time."""
        rows = [(tick, seconds, bpm) for tick, seconds, _, bpm in self.changes if tick < self.end]
        return [*rows, (self.end, self.length, self.bpm(self.end))]


def time_map(state: dict[str, Any], layout: Layout) -> TimeMap:
    """The song's time map, from its tempo changes (``tempo_points``) as the MIDI carries them."""
    changes: list[tuple[int, float, int, float]] = []
    for tick, bpm in tempo_points(state, layout):
        micros = microseconds_per_quarter(bpm)
        if changes and changes[-1][0] == tick:
            changes.pop()  # of changes on one tick, the last one plays on
        seconds = _seconds_at(changes[-1], tick) if changes else 0.0
        changes.append((tick, seconds, micros, bpm))
    return TimeMap(tuple(changes), layout.end)


def key_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    """Key entries and changes in performed order. A key change starts where it is written, so the song's end plays
    none."""
    return _lane_points(state, layout, "key", "key_changes",
                        lambda occurrence, marks: [(tick, transpose_key(key, occurrence.transpose), False) for tick, key, _ in marks])


def key_spans(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    """The key over the whole song, as a series (``bandroom.spans``) for the reads: the key changes in performed order
    (``key_points``), from tick 0 with the song's key where none is written there."""
    return from_start(key_points(state, layout), state["song"]["key"])


def signature_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, TimeSig]]:
    if not layout.bars:
        return [(0, parse_time_sig(state["song"]["time_sig"]))]
    starts = {o.start_tick for o in layout.occurrences}
    return [(bar.start, bar.time_sig) for i, bar in enumerate(layout.bars)
            if bar.start in starts or bar.time_sig != layout.bars[i - 1].time_sig]
