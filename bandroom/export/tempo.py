"""The song's tempo over time, and its one mapping between ticks and seconds.

A song starts at its song tempo. A section's ``bpm`` sets the tempo at its start, and its ``tempo_map`` marks set it at a
bar, a beat and optionally a tick after the beat. A mark with ``ramp`` is reached gradually from the mark before it in
its section (a ritardando or accelerando), or from the section's start at the tempo that arrives there; any other mark
jumps. A section that sets no tempo goes on at the one it is reached with: nothing returns by itself. The same holds of
the key.

A mark can also be a cut ramp (``from``, ``to``, ``ticks``): the part of a ramp that a copied range of bars holds,
worked out on the ramp's own line from where it started, as a clip's cut moves are (``dsl.clip_fields.CUT_FIELDS``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.core.keys import transpose_key
from bandroom.core.layout import POSITION_FIELDS, Layout, Section, address_tick, played_events
from bandroom.dsl.parse import PPQ, TimeSig, parse_time_sig
from bandroom.jsonutil import is_number
from bandroom.spans import from_start, kept_part, span_at, steps_between

# A gradual change is written as a small step this often, in ticks (480 per quarter note).
RAMP_STEP = 120
# A MIDI file's set-tempo event holds microseconds per quarter note in three bytes.
MAX_MICROSECONDS = 0xFFFFFF
# What a time signature event says of the metronome click, by the names it is written with, and what it says where
# nothing is written: MIDI clocks in a click, and notated 32nd notes in a MIDI quarter note.
METRONOME = {"clocks_per_click": 24, "notated_32nds_per_quarter": 8}


def microseconds_per_quarter(bpm: float) -> int:
    """The tempo as a MIDI file's set-tempo event holds it."""
    return round(60_000_000 / bpm)


def fits_midi(bpm: object) -> bool:
    """A tempo in quarter notes per minute that a set-tempo event can hold: from about 3.58 (the most microseconds
    per quarter note) to 60,000,000 (one microsecond)."""
    return is_number(bpm, 60_000_000 / MAX_MICROSECONDS, 60_000_000)


def section_marks(section: Section, field: str, list_field: str) -> list[tuple[int, dict[str, Any]]]:
    """A section's marks of its tempo or key, each with its tick from the section's start, in the order they take
    effect: every one its grid has a place for, past the bars that play too, opened by the section's own value where no
    mark is at its start."""
    marks = [(tick, mark) for mark in section.data.get(list_field, []) if (tick := address_tick(section.grid, mark["bar"], mark)) is not None]
    marks.sort(key=lambda row: (row[0], not row[1].get("ramp", False)))  # an arrival comes before a jump at the same place
    if field in section.data and not (marks and marks[0][0] == 0):
        marks.insert(0, (0, {field: section.data[field]}))
    return marks


def _mark_tempos(mark: dict[str, Any]) -> tuple[float, list[tuple[int, float]]]:
    """The tempo at a mark, and those a cut ramp goes on through after it, in ticks from the mark (``kept_part``)."""
    return (mark["bpm"], []) if "bpm" in mark else kept_part(*mark["from"], *mark["to"], mark["ticks"], RAMP_STEP)


def section_tempo(section: Section, incoming: float) -> list[tuple[int, float, bool]]:
    """The tempos a section sets, as (tick from its start, bpm, arrives), in order: its marks, and the steps of its
    ramps, counted from each ramp's start. ``incoming``: the tempo it is reached with."""
    events: list[tuple[int, float, bool]] = []
    at, bpm = 0, incoming
    marks = section_marks(section, "bpm", "tempo_map")
    for n, (tick, mark) in enumerate(marks):
        ramp, (value, onward) = mark.get("ramp", False), _mark_tempos(mark)
        if ramp:
            events.extend((step, stepped, True) for step, stepped in steps_between(at, bpm, tick, value, RAMP_STEP))
        events.append((tick, value, ramp))
        at, bpm = tick, value
        if "from" in mark:
            until = marks[n + 1][0] if n + 1 < len(marks) else None
            for step, stepped in onward:
                if until is None or tick + step < until:
                    events.append((tick + step, stepped, True))
                    bpm = stepped
            at = tick + mark["ticks"] if until is None else min(tick + mark["ticks"], until)
    return events


def tempo_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, float]]:
    """The tempos the song sets, as (tick, bpm), in performed order, opened by the song's own where its first section
    sets none at its start."""
    out: list[tuple[int, float]] = []
    song = state["song"]["bpm"]
    for section in layout.sections:
        out.extend(played_events(section_tempo(section, out[-1][1] if out else song), section))
    return from_start(out, song)  # type: ignore[return-value]


def tempo_before(state: dict[str, Any], layout: Layout, name: str) -> float:
    """The tempo the section ``name`` is reached with; the song's own for one out of the order."""
    bpm = state["song"]["bpm"]
    if name in layout.by_name:
        for section in layout.sections:
            if section.name == name:
                break
            events = played_events(section_tempo(section, bpm), section)
            bpm = events[-1][1] if events else bpm
    return bpm


def tempo_between(section: Section, incoming: float, start: int, end: int) -> tuple[float | None, list[tuple[int, dict[str, Any]]]]:
    """The tempo a copy of a section's ticks ``start`` up to ``end`` writes: its ``bpm`` (None for none), and its marks,
    each with its tick from ``start`` and without its address. The marks written there are among them, and of a ramp an
    edge cuts, the part inside as a cut ramp: one going on past ``end`` in place of the tempo it starts from. ``incoming``:
    the tempo the section is reached with, where a ramp with no mark before it starts from. A tempo that only holds at
    ``start`` was set before it and is not among them."""
    out: list[tuple[int, dict[str, Any]]] = []
    marks = section_marks(section, "bpm", "tempo_map")
    opened = "bpm" in section.data and bool(marks) and marks[0][1] == {"bpm": section.data["bpm"]}
    at, bpm = 0, incoming
    for n, (tick, mark) in enumerate(marks):
        ramp, (value, onward) = mark.get("ramp", False), _mark_tempos(mark)
        written = {key: held for key, held in mark.items() if key not in POSITION_FIELDS}
        begins, until = max(at, start), min(tick, end)
        reached = False  # whether a cut ramp holds the arrival at the mark
        if ramp and begins < until and (at < start or tick > end and value != bpm):
            cut = {"from": [at - begins, bpm], "to": [tick - begins, value], "ticks": until - begins}
            if at >= start and out and out[-1][0] == at - start:
                cut |= {"ramp": True} if out.pop()[1].get("ramp") else {}
            out.append((begins - start, cut))
            reached = tick <= end
        if tick == end and ramp and at >= start:
            out.append((tick - start, {"bpm": value, "ramp": True}))
        elif start <= tick < end and "from" not in mark:
            out += [] if reached else [(tick - start, written)]
        at, bpm = tick, value
        if "from" not in mark:
            continue
        after = marks[n + 1][0] if n + 1 < len(marks) else None
        kept = tick + mark["ticks"] if after is None else min(tick + mark["ticks"], after)
        if start <= tick < end:
            written["ticks"] = min(mark["ticks"], end - tick)
            out.append((tick - start, {key: held for key, held in written.items() if not (reached and key == "ramp")}))
        elif tick < start < kept:
            gone = start - tick
            out.append((0, {"from": [mark["from"][0] - gone, mark["from"][1]], "to": [mark["to"][0] - gone, mark["to"][1]], "ticks": min(kept, end) - start}))
        bpm = next((stepped for step, stepped in reversed(onward) if after is None or tick + step < after), bpm)
        at = kept
    if opened and start == 0 and out and out[0] == (0, {"bpm": section.data["bpm"]}):
        return out.pop(0)[1]["bpm"], out
    return None, out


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
    """The keys the song sounds in, as (tick, key), in performed order: each key a section writes, as its transposition
    sounds it, and at a section that writes none at its start the key it goes on in, only where the transposition makes
    it sound another. A key starts where it is written, so a section's end plays none."""
    out: list[tuple[int, str]] = []
    written = state["song"]["key"]
    for section in layout.sections:
        marks = played_events([(tick, mark["key"], False) for tick, mark in section_marks(section, "key", "key_changes")], section)
        if not marks or marks[0][0] != section.start_tick:
            sounds = transpose_key(written, section.transpose)
            if not out or sounds != out[-1][1]:
                out.append((section.start_tick, sounds))
        out.extend((tick, transpose_key(key, section.transpose)) for tick, key in marks)
        written = marks[-1][1] if marks else written
    return out or [(0, written)]


def key_spans(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    """The key over the whole song, as a series (``bandroom.spans``) for the reads: the key changes in performed order
    (``key_points``), from tick 0 with the song's key where none is written there."""
    return from_start(key_points(state, layout), state["song"]["key"])


def signature_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, TimeSig, dict[str, int]]]:
    """The time signatures the song sets, as (tick, signature, what its event says of the metronome click), in performed
    order: each change a section writes, and at a section's start only where it differs from what is in effect there.
    What a change leaves out of the click is its section's, and what a section leaves out is the song's."""
    song = {**METRONOME, **state["song"].get("metronome", {})}
    out: list[tuple[int, TimeSig, dict[str, int]]] = []
    for section in layout.sections:
        changes = {change["bar"]: change for change in section.data.get("time_sig_changes", [])}
        own = {**song, **section.data.get("metronome", {})}
        click = own
        for bar in section.rows:
            change = changes.get(bar.section_bar)
            if change is not None:
                click = {**own, **change.get("metronome", {})}
            if change is not None or not out or out[-1][1:] != (bar.time_sig, click):
                out.append((bar.start, bar.time_sig, click))
    return out or [(0, parse_time_sig(state["song"]["time_sig"]), song)]
