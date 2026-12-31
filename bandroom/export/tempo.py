"""The song's tempo over time, and its one mapping between ticks and seconds.

A song starts at its song tempo. A section's ``bpm`` sets the tempo at its start, and its ``tempo_map`` marks set it at a
bar, a beat and optionally a tick after the beat. A mark with ``ramp`` is reached gradually from the mark before it in
its section (a ritardando or accelerando), or from the section's start at the tempo that arrives there; any other mark
jumps. A section that sets no tempo goes on at the one it is reached with: nothing returns by itself. The same holds of
the key.

A mark can also be a cut ramp (``from``, ``to``, ``ticks``): the part of a ramp that a copied range of bars holds,
worked out on the ramp's own line from where it started, as a clip's cut moves are (``dsl.clip_fields.CUT_FIELDS``). It
never stands in for a mark written where it arrives (``tempo_between``). Of a ramp whose arrival alone a range holds,
beside the jump there, the copy has the arrival with none of the ramp (``ramp`` with ``ticks`` 0): a tempo sent before the
jump, reached from nothing before it (``ramps``).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from bandroom.core.keys import transpose_key
from bandroom.core.layout import POSITION_FIELDS, Layout, Section, address_tick, closing_meter, played_events
from bandroom.dsl.parse import PPQ, TimeSig, parse_time_sig, tick_number
from bandroom.export.automation import META, file_key, file_number, order_key, played_entries
from bandroom.jsonutil import is_number
from bandroom.midi.numbers import KEY_SIGNATURE_META, TEMPO_META
from bandroom.midi.read import map_value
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


def ramps(mark: dict[str, Any]) -> bool:
    """Whether a mark is reached gradually from what is before it: a ramp's arrival, unless it keeps none of the ramp."""
    return bool(mark.get("ramp")) and mark.get("ticks") != 0


def arrival(mark: dict[str, Any]) -> dict[str, Any]:
    """A ramp's arrival at a mark, without the cut ramp that goes on from there."""
    return {"bpm": _mark_tempos(mark)[0], "ramp": True}


def arrival_alone(mark: dict[str, Any]) -> dict[str, Any]:
    """A ramp's arrival with none of the ramp: the same tempo, still before a jump at its place."""
    return {**arrival(mark), "ticks": 0}


def _cut_line(mark, tick=0):
    """Read a retained ramp after recording, including an exact fractional cut at an imported boundary."""
    (start, left), (stop, right) = mark["from"], mark["to"]
    return tick + tick_number(start), left, tick + tick_number(stop), right


def _mark_tempos(mark: dict[str, Any]) -> tuple[float, list[tuple[int, float]]]:
    """The tempo at a mark, and those a cut ramp goes on through after it, in ticks from the mark (``kept_part``)."""
    return (mark["bpm"], []) if "bpm" in mark else kept_part(*_cut_line(mark), tick_number(mark["ticks"]), RAMP_STEP)


def _goes_through(tick: int, mark: dict[str, Any], onward: list[tuple[int, float]], after: tuple[int, dict[str, Any]] | None) -> list[tuple[int, float]]:
    """The tempos a cut ramp at ``tick`` goes on through (``onward``: ``_mark_tempos``) until the mark ``after`` it, by
    their ticks in the section. The tempo it arrives at is sent before a mark at the same place too, as an event of its
    own, unless that mark is a ramp's arrival, which is where it arrives."""
    return [(tick + step, bpm) for step, bpm in onward
            if after is None or tick + step < after[0] or step == tick_number(mark["to"][0]) and tick + step == after[0] and not ramps(after[1])]


# The source of a tempo or key: a section mark (list, section id, index), the section's own value, an implicit
# opening, a raw file event (list, index, file track, owner id, entry), or None for the song's own.
Written = tuple[Any, ...] | None


def _written(section: Section, field: str, list_field: str, mark: dict[str, Any]) -> Written:
    """Where a mark ``section_marks`` gives is written."""
    return (list_field, section.id, section.data[list_field].index(mark)) if "bar" in mark else ("section", section.id, field)


def _tempo_path(marks: list[tuple[int, dict[str, Any]]], incoming: float) -> Iterator[tuple[int, float, int, dict[str, Any], float, int, list[tuple[int, float]]]]:
    """For each mark, the tick and tempo it comes from, its tick, the mark and its value, then the end and steps
    of any cut ramp it holds. The next mark starts from where that ramp leaves off."""
    at, bpm = 0, incoming
    for n, (tick, mark) in enumerate(marks):
        value, onward = _mark_tempos(mark)
        until, steps = tick, []
        if "from" in mark:
            after = marks[n + 1] if n + 1 < len(marks) else None
            until = tick + tick_number(mark["ticks"])
            if after is not None:
                until = min(until, after[0])
            steps = _goes_through(tick, mark, onward, after)
        yield at, bpm, tick, mark, value, until, steps
        at, bpm = until, steps[-1][1] if steps else value


def tempo_moves(section: Section, incoming: float, start: int, end: int) -> bool:
    """Whether a nonconstant ramp runs in this stretch, regardless of where a copy would cut it."""
    for at, bpm, tick, mark, value, until, _ in _tempo_path(section_marks(section, "bpm", "tempo_map"), incoming):
        if ramps(mark) and bpm != value and max(start, at) < min(end, tick):
            return True
        if "from" in mark and mark["from"][1] != mark["to"][1] and max(start, tick) < min(end, until):
            return True
    return False


def section_tempo(section: Section, incoming: float) -> list[tuple[int, tuple[float, Written], bool]]:
    """The tempos a section sets, as (tick from its start, (bpm, where it is written), arrives), in order: its marks, and
    the steps of its ramps, counted from each ramp's start, each written by the mark its ramp arrives at, or by the cut
    ramp it is of. ``incoming``: the tempo it is reached with."""
    events: list[tuple[int, tuple[float, Written], bool]] = []
    for at, bpm, tick, mark, value, _, steps in _tempo_path(section_marks(section, "bpm", "tempo_map"), incoming):
        ramp = ramps(mark)
        written = _written(section, "bpm", "tempo_map", mark)
        if ramp:
            events.extend((step, (stepped, written), True) for step, stepped in steps_between(at, bpm, tick, value, RAMP_STEP))
        events.append((tick, (value, written), ramp))
        events.extend((step, (stepped, written), True) for step, stepped in steps)
    return events


def _file_marks(state, layout, kind):
    """Declarations retained in file_events are also musical instructions. A preview still has numbered parts."""
    tracks = state.get("tracks", {})
    parts = tracks if isinstance(tracks, list) else tracks.values()
    found = {}
    for owner in (state["song"], *parts):
        for index, at, entry in played_entries(layout, owner.get("file_events"), closing=True):
            if entry.get("meta") != kind or (value := map_value(kind, entry["data"])) is None:
                continue
            number = 0 if owner is state["song"] else file_number(owner)
            origin = ("file_events", index, number, owner.get("id", 0), entry)
            found.setdefault(entry["section"], []).append((at, 60_000_000 / value if kind == TEMPO_META else value, origin))
    return found


# Tie order of marks in the conductor, shared with the writer.
KEY_PLACE, TEMPO_PLACE = 5, 6


def _ordered_marks(state, layout, rows, raw, rank):
    """Compare declarations at one tick by physical track, tick_order and placement in the originating part."""
    if not raw:
        return rows

    def key(row):
        tick, _, source = row
        if source and source[0] == "file_events":
            _, index, number, owner, entry = source
            place = (index,)
        else:
            entry, owner, place = {}, 0, (rank, 0)
            if source and source[0] in ("tempo_map", "key_changes"):
                field, section, index = source
                entry = layout.by_id[section].data[field][index]
            elif (source and source[0] == "implicit") or (source is None and state["song"].get("midi_file") is not None):
                return (tick, -1), owner, place  # implicit clock or key before any message
            number = entry.get("file_track", 0)
        return file_key(number, order_key(tick, META, place, order=entry.get("tick_order", 0))), owner, place

    return sorted([*rows, *raw], key=key)


def tempo_events(state: dict[str, Any], layout: Layout, *, before: str | None = None) -> list[tuple[int, float, Written]]:
    """The tempos the song sets, as (tick, bpm, where it is written), in performed order, opened by the song's own where
    its first section sets none at its start."""
    out: list[tuple[int, float, Written]] = []
    song = state["song"]["bpm"]
    raw = _file_marks(state, layout, TEMPO_META)
    for section in layout.sections:
        if section.name == before:
            break
        independent = "pattern" in section.data
        incoming = song if independent or not out else out[-1][1]
        events = played_events(section_tempo(section, incoming), section)
        rows = [(tick, bpm, written) for tick, (bpm, written) in events]
        if (independent or not out) and (not events or events[0][0] != section.start_tick):
            rows.insert(0, (section.start_tick, incoming, ("implicit", section.id) if independent else None))
        out.extend(_ordered_marks(state, layout, rows, raw.get(section.id), TEMPO_PLACE))
    return out if out and out[0][0] == 0 else [(0, song, None), *out]


def tempo_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, float]]:
    """The tempos the song sets, as (tick, bpm) (``tempo_events``)."""
    return [(tick, float(bpm) if isinstance(bpm, Fraction) else bpm) for tick, bpm, _ in tempo_events(state, layout)]


def tempo_before(state: dict[str, Any], layout: Layout, name: str) -> float:
    """The tempo the section ``name`` is reached with; the song's own for one out of the order."""
    if name not in layout.by_name or "pattern" in layout.by_name[name].data:
        return state["song"]["bpm"]
    return tempo_events(state, layout, before=name)[-1][1]


def tempo_between(section: Section, incoming: float, start: int, end: int, *, among: list[dict[str, Any]] | None = None,
                  opens: bool = True, goes_on: bool = False) -> tuple[float | None, list[tuple[int, dict[str, Any]]]]:
    """The tempo a copy of a section's ticks ``start`` up to ``end`` writes: its ``bpm`` (None for none), and its marks,
    each with its tick from ``start`` and without its address. ``incoming``: the tempo the section is reached with, where
    a ramp with no mark before it starts from. A tempo that only holds at ``start`` was set before it and is not among them.

    Every mark written there is a mark of its own in the copy, and what an edge cuts of a ramp is a cut ramp beside them,
    never in place of the arrival: only the mark a cut ramp starts from is one mark with it. A ramp's arrival is of the
    stretch that moves to it, everything else at a place of the stretch that starts there. So at ``end`` the stretch has an
    arrival where the copy goes on past it (``goes_on``), the section ends there, or the whole ramp is inside; at
    ``start`` it has one unless the stretch before is copied too, which gave it (not ``opens``). Such a stretch opens with
    the first tempo that is its own: a ramp under way goes on from its next step.

    ``among``: the written marks the copy is of (None: all). A ramp is of the mark it arrives at, so one toward a mark left
    out is left out with it, and one to a mark that is copied keeps its movement: as a cut ramp where the mark it starts
    from is left out."""
    out: list[tuple[int, dict[str, Any]]] = []
    marks = section_marks(section, "bpm", "tempo_map")
    opened = "bpm" in section.data and bool(marks) and marks[0][1] == {"bpm": section.data["bpm"]}
    ends = goes_on or end == section.grid.bar_end(section.data["bars"])

    def cut(line: tuple[int, float, int, float], first: int, last: int, *, under_way: bool, leaves: dict[str, Any] | None = None) -> None:
        """The part from ``first`` up to ``last`` of a ramp (``line``: where it starts and arrives, each as tick and tempo);
        ``under_way``: the stretch before gave the tempo it has at ``first``; ``leaves``: the mark of the stretch it starts
        from, which it is one with."""
        t0, v0, t1, v1 = line
        if under_way:
            step = t0 + max(1, -((t0 - first) // RAMP_STEP)) * RAMP_STEP
            if step >= last and last < t1:
                return  # it has no step here
            first = step if step < last else first
        out.append((first - start, {"from": [t0 - first, v0], "to": [t1 - first, v1], "ticks": last - first, **({"ramp": True} if leaves and ramps(leaves) else {})}))

    has = True  # whether the copy has the mark the next ramp starts from
    for n, (at, bpm, tick, mark, value, until, _) in enumerate(_tempo_path(marks, incoming)):
        ramp = ramps(mark)
        taken = among is None or "bar" not in mark or mark in among
        given = ramp and tick == start and not opens  # whether the stretch before gave it
        if taken and ramp:
            begins, line = at, (at, bpm, tick, value)
            if not has and at == tick and "from" in marks[n - 1][1]:  # the ramp to this mark is the cut ramp before it
                begins, line = marks[n - 1][0], _cut_line(marks[n - 1][1], marks[n - 1][0])
            first, last = max(begins, start), min(tick, end)
            if first < last and (begins < start or not has or tick > end and value != bpm):
                leaves = out.pop()[1] if has and begins >= start and out and out[-1][0] == begins - start else None
                cut(line, first, last, under_way=not opens and leaves is None and first == start and (has or begins < start), leaves=leaves)
        if taken and start <= tick < end and not given:
            written = {key: held for key, held in mark.items() if key not in POSITION_FIELDS}
            out.append((tick - start, {**written, "ticks": min(tick_number(mark["ticks"]), end - tick)} if "from" in mark else written))
        elif taken and tick == end and ramp and (ends or at >= start):
            out.append((tick - start, arrival(mark)))
        has = taken
        if "from" in mark and taken and (tick < start or given) and start < until:
            cut(_cut_line(mark, tick), start, min(until, end), under_way=not opens)
    if opened and start == 0 and out and out[0] == (0, {"bpm": section.data["bpm"]}):
        return out.pop(0)[1]["bpm"], out
    return None, out


def _seconds_at(change: tuple[int, float, int, float], tick: float) -> float:
    """Where ``tick`` falls in seconds, in the time a tempo change (tick, seconds, microseconds per quarter note, BPM)
    holds from its tick on."""
    start, seconds, micros, _ = change
    return seconds + (tick - start) * Fraction(micros, 1_000_000 * PPQ)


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

    def exact_seconds(self, tick):
        return _seconds_at(self._at(tick, 0), tick)

    def seconds(self, tick: float) -> float:
        return float(self.exact_seconds(tick))

    def tick(self, seconds: float) -> float:
        start, at, micros, _ = self._at(seconds, 1)
        return start + (seconds - at) * Fraction(1_000_000 * PPQ, micros)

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
        rows = [(tick, float(seconds), bpm) for tick, seconds, _, bpm in self.changes if tick < self.end]
        return [*rows, (self.end, self.length, self.bpm(self.end))]


def from_elapsed(tempos: list[tuple[Fraction, int]]) -> TimeMap:
    """An SMPTE sequence's tempo changes are located by elapsed seconds. Invert the same map used for playback."""
    changes = [(0, 0, 500_000, 120)]
    for at, micros in tempos:
        tick = TimeMap(changes, 0).tick(at)
        changes.append((tick, at, micros, 60_000_000 / micros))
    return TimeMap(tuple(changes), 0)


def effective_marks(marks, at=lambda mark: mark[0]):
    """The last declaration at each position controls the music, in original performance order."""
    return list({at(mark): mark for mark in marks}.values())


def time_map(state: dict[str, Any], layout: Layout) -> TimeMap:
    """The song's time map, from its tempo changes (``tempo_points``) as the MIDI carries them."""
    changes: list[tuple[int, float, int, float]] = []
    for tick, bpm in effective_marks(tempo_points(state, layout)):
        micros = microseconds_per_quarter(bpm)
        seconds = _seconds_at(changes[-1], tick) if changes else 0
        changes.append((tick, seconds, micros, bpm))
    return TimeMap(tuple(changes), layout.end)


def key_events(state: dict[str, Any], layout: Layout, *, as_written: bool = False) -> list[tuple[int, str, Written]]:
    """The keys the song sounds in, as (tick, key, where it is written), in performed order: each key a section writes, as
    its transposition sounds it, and at a section that writes none at its start the key it goes on in, only where the
    transposition makes it sound another (which is then what is written there). A key starts where it is written, so a
    section's end plays none. An overlay compares the written keys before the destination's transposition."""
    out: list[tuple[int, str, Written]] = []
    written = state["song"]["key"]
    raw = _file_marks(state, layout, KEY_SIGNATURE_META)
    for section in layout.sections:
        rows = []
        shift = 0 if as_written else section.transpose
        if "pattern" in section.data:
            written = state["song"]["key"]
        marks = played_events([(tick, mark, False) for tick, mark in section_marks(section, "key", "key_changes")], section)
        if not marks or marks[0][0] != section.start_tick:
            sounds = transpose_key(written, shift)
            if "pattern" in section.data and not shift:
                rows.append((section.start_tick, sounds, ("implicit", section.id)))
            elif not out or sounds != out[-1][1]:
                rows.append((section.start_tick, sounds, None if not out and not shift else ("section", section.id, "transpose")))
        rows.extend((tick, transpose_key(mark["key"], shift), _written(section, "key", "key_changes", mark)) for tick, mark in marks)
        rows = _ordered_marks(state, layout, rows, raw.get(section.id), KEY_PLACE)
        out.extend(rows)
        if rows and rows[-1][2] and rows[-1][2][0] == "file_events":
            written = rows[-1][1]
        elif marks:
            written = marks[-1][1]["key"]
    return out or [(0, written, None)]


def key_points(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    """The keys the song sounds in, as (tick, key) (``key_events``)."""
    return [(tick, key) for tick, key, _ in key_events(state, layout)]


def key_spans(state: dict[str, Any], layout: Layout) -> list[tuple[int, str]]:
    """The key over the whole song, as a series (``bandroom.spans``) for the reads: the key changes in performed order
    (``key_points``), from tick 0 with the song's key where none is written there."""
    return from_start(key_points(state, layout), state["song"]["key"])


def signature_click(state, section, change=None):
    """Effective metronome at a section opening or written meter change."""
    return {**METRONOME, **state["song"].get("metronome", {}), **section.data.get("metronome", {}), **(change or {}).get("metronome", {})}


def signature_events(state: dict[str, Any], layout: Layout):
    """The time signatures the song sets, as (tick, signature, metronome, file placement, section id), in performed
    order: each change a section writes, and at a section's start only where it differs from what is in effect there.
    What a change leaves out of the click is its section's, and what a section leaves out is the song's."""
    song = {**METRONOME, **state["song"].get("metronome", {})}
    out = []
    for section in layout.sections:
        changes = {change["bar"]: change for change in section.data.get("time_sig_changes", [])}
        click = signature_click(state, section)
        for bar in section.rows:
            change = changes.get(bar.section_bar)
            if change is not None:
                click = signature_click(state, section, change)
            if change is not None or not out or out[-1][1:3] != (bar.time_sig, click) or bar.section_bar == 1 and ("pattern" in section.data or "meter_event" in section.data):
                source = change if change is not None else section.data
                out.append((bar.start, bar.time_sig, click, source.get("meter_event"), section.id))
        # An imported closing meter declares the following bar even before that bar is played.
        closing = changes.get(section.bars + 1)
        if closing and closing_meter(section.data, closing):
            out.append((section.end_tick, parse_time_sig(closing["time_sig"]), signature_click(state, section, closing), closing["meter_event"], section.id))
    return out or [(0, parse_time_sig(state["song"]["time_sig"]), song, None, None)]


def signature_points(state: dict[str, Any], layout: Layout):
    return [(tick, meter, click) for tick, meter, click, _, _ in signature_events(state, layout)]
