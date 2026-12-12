"""Section grids and the performed bars that lay them out in a song."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bisect import bisect_left, bisect_right

from bandroom.core.inputs import find_name
from bandroom.dsl.automation import BEND_STEP, CONTROLLER_STEP, DEFAULT_BEND_RANGE, Curve, midi_value, sample
from bandroom.dsl.compile import Compiled, compile_clip
from bandroom.dsl.parse import Grid, TimeSig, parse_time_sig
from bandroom.errors import BandroomError

OCCURRENCE_POSITIONED = ("tempo_map", "key_changes")
OCCURRENCE_FIELDS = ("transpose", "repeat_bars", "appended_bars", *OCCURRENCE_POSITIONED)


@dataclass(frozen=True)
class Bar:
    """A performed song bar with its written address."""

    number: int
    start: int
    time_sig: TimeSig
    source_bar: int
    pass_: int | None  # None for appended bars
    written_start: int = 0  # where it is on its occurrence's written form, in ticks from the occurrence's start

    @property
    def numerator(self) -> int:
        return self.time_sig.numerator

    @property
    def denominator(self) -> int:
        return self.time_sig.denominator

    @property
    def beat_ticks(self) -> int:
        return self.time_sig.ticks_per_beat

    @property
    def ticks(self) -> int:
        return self.time_sig.ticks_per_bar

    @property
    def end(self) -> int:
        return self.start + self.ticks


@dataclass(frozen=True)
class WrittenBar:
    """A bar of an occurrence's written form: every written bar, in order, whether it plays or not."""

    source_bar: int
    pass_: int | None  # None for appended bars
    time_sig: TimeSig
    start: int  # ticks from the occurrence's start on its written form
    plays: bool

    @property
    def end(self) -> int:
        return self.start + self.time_sig.ticks_per_bar


@dataclass(frozen=True)
class Run:
    """Bars that play one after another and follow each other on the written form too."""

    written_start: int
    written_end: int
    start: int  # the song tick of written_start

    def song_tick(self, written_tick: int) -> int:
        return self.start + written_tick - self.written_start


def played_events(events: list[tuple[int, Any, bool]], occurrence: Occurrence, song_end: int, returns: frozenset[int] = frozenset()) -> list[tuple[int, Any]]:
    """What a lane plays in an occurrence: (song tick, value), in order. ``events`` are the lane's changes on the
    occurrence's written form (``lane_changes``), (tick, value, arrives), in order; nothing else decides what it
    sends, and everything this gives is sent.

    A run of played bars starts with what is written on its first tick. Where nothing is, a lane that changed in the
    written bars skipped before the run sends the value it reached there, so a transition can jump; a lane that
    changed nothing there sends nothing, and what played before stays. What the written form does inside the run
    follows. Nothing passes the run's end, except at the song's end, which carries the values the lane moves to there
    (``arrives``: a move's value or its target, not a value that starts there, such as a jump, a key change or a
    curve's first point). Where a played run reaches a tick where the lane returns to a value (``returns``: a
    curve's repeat passes, where ``Occurrence.lay`` gives one), the value the lane holds there is sent again: the pass
    plays it, though nothing was written to change it, so it is no change for a run that starts after skipped bars."""
    ticks = [tick for tick, _, _ in events]
    out: list[tuple[int, Any]] = []
    skipped_from = 0
    for run in occurrence.runs:
        lo, first = bisect_left(ticks, run.written_start), bisect_right(ticks, run.written_start)
        if lo < first:
            out.extend((run.start, value) for _, value, _ in events[lo:first])
        elif bisect_left(ticks, skipped_from) < lo or (lo and run.written_start in returns):
            out.append((run.start, events[lo - 1][1]))
        end = bisect_left(ticks, run.written_end)
        inside = [(run.song_tick(tick), value) for tick, value, _ in events[first:end]]
        for tick in returns:
            i = bisect_right(ticks, tick)
            if run.written_start < tick < run.written_end and i and ticks[i - 1] != tick:
                inside.append((run.song_tick(tick), events[i - 1][1]))
        out.extend(sorted(inside, key=lambda event: event[0]))
        if run.song_tick(run.written_end) == song_end:
            out.extend((song_end, value) for _, value, arrives in events[end:bisect_right(ticks, run.written_end)] if arrives)
        skipped_from = run.written_end
    return out


def lane_changes(values: list[tuple[int, Any, bool]]) -> list[tuple[int, Any, bool]]:
    """A lane's values on an occurrence's written form, (tick, value, arrives), kept where each differs from the one
    before it (the first always): its changes, decided on what is written before any of it is left out of play
    (``played_events``)."""
    return [point for i, point in enumerate(values) if not i or point[1] != values[i - 1][1]]


def curve_events(curve: Curve, occurrence: Occurrence, song_end: int, rest: Any = None, bend_range: float = DEFAULT_BEND_RANGE) -> list[tuple[int, Any]]:
    """What a curve sends in an occurrence, (song tick, value), in order: its changes on the occurrence's written
    form (``lane_changes``), each value as MIDI carries it (``midi_value``) at the tick where the lane first holds it,
    as the occurrence plays them (``played_events``); a repeat's later pass sends again the value ``Occurrence.lay``
    returns it to at its start, where it gives one. ``rest`` is what the lane holds before the curve's first point,
    which a later pass returns to: the controller's default, or for a parameter the value last sent, as sent; None
    when not known."""
    found: dict[int, Any] = {}
    for tick, value in sample(curve, BEND_STEP if curve.kind == "bend" else CONTROLLER_STEP):
        found[tick] = midi_value(curve, value, bend_range)
    laid = occurrence.lay(list(found.items()), rest)
    restarts = occurrence.restarts()
    returns = frozenset(tick for tick, _, _ in laid if tick in restarts)
    return played_events(lane_changes(laid), occurrence, song_end, returns)


@dataclass(frozen=True)
class Occurrence:
    """One visit to a section, with expanded bars and effective settings."""

    index: int
    id: str
    section: str
    number: int
    rows: tuple[Bar, ...]
    settings: dict[str, Any]
    written: tuple[WrittenBar, ...] = ()
    grid: Grid | None = None

    @property
    def start_bar(self) -> int:
        return self.rows[0].number

    @property
    def start_tick(self) -> int:
        return self.rows[0].start

    @property
    def bars(self) -> int:
        return len(self.rows)

    @property
    def end_bar(self) -> int:
        return self.rows[-1].number

    @property
    def ticks(self) -> int:
        return self.rows[-1].end - self.start_tick

    @property
    def transpose(self) -> int:
        return self.settings.get("transpose", 0)

    @property
    def written_length(self) -> int:
        return self.written[-1].end if self.written else 0

    @property
    def runs(self) -> tuple[Run, ...]:
        """The played bars, as stretches of the written form."""
        out: list[Run] = []
        for row in self.rows:
            if out and out[-1].written_end == row.written_start and out[-1].song_tick(row.written_start) == row.start:
                out[-1] = Run(out[-1].written_start, row.written_start + row.ticks, out[-1].start)
            else:
                out.append(Run(row.written_start, row.written_start + row.ticks, row.start))
        return tuple(out)

    def stretches(self) -> list[tuple[int, int, int, bool]]:
        """The written form as stretches that read the section's ticks one after another, in order: (written start,
        first section tick, end section tick, appended). Appended bars read no ticks: they hold the section's written end."""
        out: list[tuple[int, int, int, bool]] = []
        written = max((row.source_bar for row in self.written if row.pass_ == 1), default=0)
        previous: WrittenBar | None = None
        for row in self.written:
            if row.pass_ is None:
                if previous is None or previous.pass_ is not None:
                    end = self.grid.bar_start(written + 1)
                    out.append((row.start, end, end, True))
            elif previous is not None and previous.pass_ == row.pass_ and previous.source_bar + 1 == row.source_bar:
                start, first, _, _ = out[-1]
                out[-1] = (start, first, self.grid.bar_start(row.source_bar + 1), False)
            else:
                out.append((row.start, self.grid.bar_start(row.source_bar), self.grid.bar_start(row.source_bar + 1), False))
            previous = row
        return out

    def restarts(self) -> frozenset[int]:
        """The written ticks where a stretch reads the section's ticks again from earlier (a repeat's later pass): a
        lane starts again there, from the value it has at that section tick, as at the occurrence's start."""
        out: set[int] = set()
        end: int | None = None
        for start, first, last, _ in self.stretches():
            if end is not None and first != end:
                out.add(start)
            end = last
        return frozenset(out)

    def lay(self, samples: list[tuple[int, Any]], rest: Any = None) -> list[tuple[int, Any, bool]]:
        """A lane drawn on the section's grid (``samples``: (section tick, value), in order, one per tick) laid on the
        occurrence's written form, as (tick, value, arrives): each stretch reads its ticks; where the lane starts again
        (``restarts``), a lane with values before it starts from the value there (``rest`` before the first sample,
        when known); appended bars hold the value at the section's written end; and the written form's end carries
        what the lane reaches there. A value arrives when the lane moves to it: not the first sample, which nothing
        leads to, and not one where the lane starts again."""
        ticks = [tick for tick, _ in samples]
        opening = ticks[0] if ticks else None
        restarts = self.restarts()
        out: list[tuple[int, Any, bool]] = []
        end: int | None = None
        appended = False
        for start, first, last, appended in self.stretches():
            again = start in restarts
            if again and out:
                i = bisect_right(ticks, first)
                value = samples[i - 1][1] if i else rest
                if not (i and ticks[i - 1] == first) and value is not None:
                    out.append((start, value, False))
            lo, hi = bisect_left(ticks, first), (bisect_right if appended else bisect_left)(ticks, last)
            out.extend((start + tick - first, value, tick != opening and not (again and tick == first)) for tick, value in samples[lo:hi])
            end = last
        if end is not None and not appended:
            lo, hi = bisect_left(ticks, end), bisect_right(ticks, end)
            out.extend((self.written_length, value, tick != opening) for tick, value in samples[lo:hi])
        return out

    def position_bar(self, item: dict[str, Any]) -> Bar | None:
        """The performed bar at a written position."""
        appended = "appended_bar" in item
        number = item["appended_bar" if appended else "bar"]
        pass_ = None if appended else item.get("pass", 1)
        return next((row for row in self.rows if (row.source_bar, row.pass_) == (number, pass_)), None)

    def played_tick(self, item: dict[str, Any], *, ramp: bool = False) -> int | None:
        """Where a source or appended address plays in the song: its place on the written form, in a run of played
        bars; None when it does not play. An address on a written bar plays when that bar plays. A ramp may also
        arrive at a part's written end (the section's, or the appended bars'), which has no bar of its own: it plays
        when a run of played bars ends there."""
        at = self.written_tick(item, ramp=ramp)
        if at is None:
            return None
        arrival = ramp and self.written_bar(item) is None
        for run in self.runs:
            if run.written_start <= at < run.written_end or (arrival and at == run.written_end):
                return run.song_tick(at)
        return None

    def written_bar(self, item: dict[str, Any]) -> WrittenBar | None:
        """The written bar a source or appended address names, if the written form has it."""
        appended = "appended_bar" in item
        number = item["appended_bar" if appended else "bar"]
        pass_ = None if appended else item.get("pass", 1)
        return next((row for row in self.written if (row.source_bar, row.pass_) == (number, pass_)), None)

    def written_tick(self, item: dict[str, Any], *, ramp: bool = False) -> int | None:
        """Where a source or appended address is on the occurrence's written form, whether it plays or not; None when
        the written form has no place for it. Past the written end of the occurrence's last written part (the section
        with nothing appended, or the appended bars), the address continues that part's grid; a ramp may also arrive at
        the written end of the section before appended bars."""
        appended = "appended_bar" in item
        number = item["appended_bar" if appended else "bar"]
        pass_ = None if appended else item.get("pass", 1)
        if (row := self.written_bar(item)) is not None:
            return address_tick(row.start, row.time_sig, item)
        part = [row for row in self.written if (row.pass_ is None) == appended]
        if not part or pass_ not in (None, 1):
            return None
        written = max(row.source_bar for row in part)
        if number <= written:
            return None
        end = max(row.end for row in part)
        if appended:
            signature = part[-1].time_sig
            return address_tick(end + (number - written - 1) * signature.ticks_per_bar, signature, item)
        if any(row.pass_ is None for row in self.written):
            arrival = ramp and number == written + 1 and (item.get("beat", 1), item.get("tick", 0)) == (1, 0)
            return end if arrival else None
        grid = self.grid
        return address_tick(end + grid.bar_start(number) - grid.bar_start(written + 1), grid.time_sig(number), item)


@dataclass(frozen=True)
class Span:
    """Consecutive written bars within one pass (or within appended bars)."""

    occurrence: Occurrence
    rows: tuple[Bar, ...]

    @property
    def from_bar(self) -> int:
        return self.rows[0].source_bar

    @property
    def to_bar(self) -> int:
        return self.rows[-1].source_bar

    @property
    def pass_(self) -> int | None:
        return self.rows[0].pass_

    @property
    def start_tick(self) -> int:
        return self.rows[0].start


@dataclass(frozen=True)
class Layout:
    bars: tuple[Bar, ...] = ()
    occurrences: tuple[Occurrence, ...] = ()
    grids: dict[str, Grid] = field(default_factory=dict)
    section_lengths: dict[str, int] = field(default_factory=dict)

    @property
    def total_bars(self) -> int:
        return len(self.bars)

    @property
    def end(self) -> int:
        return self.bars[-1].end if self.bars else 0

    def lengths(self) -> dict[str, int]:
        return {o.section: self.section_lengths[o.section] for o in self.occurrences}

    def section(self, given: Any, *, where: str, retained: bool = False) -> str:
        """Find a section by its stored name, optionally including absent sections."""
        names = self.grids if retained else self.lengths()
        name = find_name(names, given)
        if name is None:
            hint = f"Sections: {', '.join(sorted(names))}." if names else "The song has no sections yet."
            raise BandroomError("SECTION_MISSING", f"Unknown section {given!r}", where=where, hint=hint)
        return name

    def compile_clip(self, clip: dict[str, Any], *, where: str) -> Compiled:
        section = clip["section"]
        return compile_clip(clip, self.grids[section], self.section_ticks(section), where=where)

    def compile_track(self, track_name: str, clips: dict[str, Any]) -> dict[str, Compiled]:
        active = self.lengths()
        return {
            section: self.compile_clip(entry["clip"], where=f"{track_name}@{section}")
            for section, entry in sorted(clips.items())
            if section in active
        }

    def plays(self, track_name: str, clips: dict[str, Any], *, drums: bool = False) -> bool:
        compiled = self.compile_track(track_name, clips)
        return any(
            any(transposed_pitch(note.pitch, o, drums=drums) is not None for note in compiled[o.section].notes)
            or any(self.curve_plays(curve, o, drums=drums) for curve in compiled[o.section].curves)
            for o in self.occurrences if o.section in compiled
        )

    def sends(self, curve: Curve, occurrence: Occurrence) -> bool:
        """Whether a curve sends anything in the occurrence, by the export's own projection (``curve_events``). It gives something exactly when the curve's first value on the written form plays or is
        carried into a played run, so neither the value the lane holds before it nor the track's bend range changes
        the answer."""
        return bool(curve_events(curve, occurrence, self.end))

    def curve_plays(self, curve: Curve, occurrence: Occurrence, *, drums: bool) -> bool:
        """Whether a curve sends anything in the occurrence: its values reach what plays, and a key pressure's pitch,
        transposed, is still a MIDI note."""
        return self.sends(curve, occurrence) and (curve.kind != "key_pressure" or transposed_pitch(curve.number, occurrence, drums=drums) is not None)

    def of(self, name: str) -> list[Occurrence]:
        return [o for o in self.occurrences if o.section == name]

    def section_ticks(self, name: str) -> int:
        return self.grids[name].bar_start(self.section_lengths[name] + 1)

    def song_grid(self) -> Grid:
        signatures = tuple(row.time_sig for row in self.bars)
        if self.occurrences and self.bars[-1].pass_ is not None:
            section = self.occurrences[-1].section
            signatures += self.grids[section].time_sigs[self.section_lengths[section]:]
        return Grid(signatures)

    def tick(self, bar: int, beat: int = 1, tick: int = 0) -> int:
        if bar <= self.total_bars:
            row = self.bars[bar - 1]
            return row.start + (beat - 1) * row.beat_ticks + tick
        grid = self.song_grid()
        return grid.bar_start(bar) + (beat - 1) * grid.time_sig(bar).ticks_per_beat + tick

    def played_tick(self, item: dict[str, Any]) -> int | None:
        return None if item.get("not_played") else self.position_tick(item)

    def position_tick(self, item: dict[str, Any]) -> int | None:
        """Resolve a written song address against the performed grid."""
        bar = item["bar"]
        if not 1 <= bar <= self.total_bars:
            return None
        row = self.bars[bar - 1]
        return address_tick(row.start, row.time_sig, item)

    def not_played(self, item: dict[str, Any]) -> bool:
        return bool(self.bars) and self.played_tick(item) is None

    def split(self, from_bar: int, to_bar: int) -> list[Span]:
        """Split song bars at occurrence boundaries, jumps, pass changes and appended bars."""
        spans = []
        for occurrence in self.occurrences:
            first, last = max(from_bar, occurrence.start_bar), min(to_bar, occurrence.end_bar)
            rows = occurrence.rows[first - occurrence.start_bar : last - occurrence.start_bar + 1] if first <= last else ()
            start = 0
            for i, (before, after) in enumerate(zip(rows, rows[1:]), 1):
                if after.pass_ != before.pass_ or after.source_bar != before.source_bar + 1:
                    spans.append(Span(occurrence, rows[start:i]))
                    start = i
            if rows:
                spans.append(Span(occurrence, rows[start:]))
        return spans

    def spans(self, occurrence: Occurrence) -> list[Span]:
        return self.split(occurrence.start_bar, occurrence.end_bar)


def address_tick(start: int, signature: TimeSig, item: dict[str, Any]) -> int | None:
    beat, tick = item.get("beat", 1), item.get("tick", 0)
    if 1 <= beat <= signature.numerator and 0 <= tick < signature.ticks_per_beat:
        return start + (beat - 1) * signature.ticks_per_beat + tick
    return None


def song_position_key(item: dict[str, Any]) -> tuple[int, int, int]:
    return item["bar"], item.get("beat", 1), item.get("tick", 0)


def bars_text(first: int, last: int) -> str:
    return f"{first}-{last}" if last > first else str(first)


def bar_time_sigs(section: dict[str, Any], total_bars: int) -> list[TimeSig]:
    """Build a section's signature schedule, including changes in its retained tail."""
    current = parse_time_sig(section["time_sig"])
    changes = {change["bar"]: parse_time_sig(change["time_sig"]) for change in section.get("time_sig_changes", [])}
    out = []
    for bar in range(1, total_bars + 1):
        current = changes.get(bar, current)
        out.append(current)
    return out


def written_bars(section: dict[str, Any]) -> int:
    """How many bars of a section are written. ``bars`` is how many of them play."""
    return section.get("written_bars", section["bars"])


def written_count(repeat: dict[str, Any]) -> int:
    """How many traversals of a repeat are written. ``count`` is how many of them play."""
    return repeat.get("written_count", repeat["count"])


def written_appended(appended: dict[str, Any]) -> int:
    """How many appended bars are written. ``bars`` is how many of them play."""
    return appended.get("written_bars", appended["bars"])


def section_grid(section: dict[str, Any]) -> Grid:
    last = max((item["bar"] for item in section.get("time_sig_changes", [])), default=1)
    return Grid(tuple(bar_time_sigs(section, max(last, written_bars(section)))))


def setting_rows(structure: dict[str, Any], name: str) -> list[dict[str, Any]]:
    section_id = structure["sections"][name]["id"]
    return [
        row for row in structure["occurrence_settings"]
        if row["occurrence"].get("last") == name or row["occurrence"].get("id", "").partition("/")[0] == section_id
    ]


def written_rows(section: dict[str, Any], grid: Grid, settings: dict[str, Any]) -> tuple[WrittenBar, ...]:
    """An occurrence's written bars in order: the section's, every written traversal of its repeat, and its written
    appended bars. A section bar plays when it is within ``bars``; a repeat's later traversals play, up to ``count``,
    only when the whole range plays (no partial traversal); an appended bar plays when it is within the appended
    ``bars``."""
    length, written = section["bars"], written_bars(section)
    rows = [(bar, 1, grid.time_sig(bar), bar <= length) for bar in range(1, written + 1)]
    repeat = settings.get("repeat_bars")
    if repeat and repeat["to_bar"] <= written:
        rows[repeat["to_bar"]:repeat["to_bar"]] = [
            (bar, pass_, grid.time_sig(bar), repeat["to_bar"] <= length and pass_ <= repeat["count"])
            for pass_ in range(2, written_count(repeat) + 1)
            for bar in range(repeat["from_bar"], repeat["to_bar"] + 1)
        ]
    appended = settings.get("appended_bars")
    if appended:
        time_sig = parse_time_sig(appended["time_sig"])
        rows.extend((bar, None, time_sig, bar <= appended["bars"]) for bar in range(1, written_appended(appended) + 1))
    out, start = [], 0
    for bar, pass_, signature, plays in rows:
        out.append(WrittenBar(bar, pass_, signature, start, plays))
        start += signature.ticks_per_bar
    return tuple(out)


def occurrence_rows(written: tuple[WrittenBar, ...], start_bar: int = 1, start: int = 0) -> tuple[Bar, ...]:
    """The bars of an occurrence that play, numbered and timed in the song."""
    rows = []
    for number, row in enumerate((row for row in written if row.plays), start_bar):
        rows.append(Bar(number, start, row.time_sig, row.source_bar, row.pass_, row.start))
        start += row.time_sig.ticks_per_bar
    return tuple(rows)


def layout_of(structure: dict[str, Any]) -> Layout:
    sections = structure["sections"]
    grids = {name: section_grid(section) for name, section in sections.items()}
    settings = {
        next(iter(row["occurrence"].items())): {field: row[field] for field in OCCURRENCE_FIELDS if field in row}
        for row in structure["occurrence_settings"]
    }
    last = {row["section"]: row["id"] for row in structure["occurrences"]}
    bars: list[Bar] = []
    occurrences = []
    seen: dict[str, int] = {}
    for i, row in enumerate(structure["occurrences"]):
        name, id_ = row["section"], row["id"]
        effective = {**(settings.get(("last", name), {}) if id_ == last[name] else {}), **settings.get(("id", id_), {})}
        written = written_rows(sections[name], grids[name], effective)
        rows = occurrence_rows(written, len(bars) + 1, bars[-1].end if bars else 0)
        seen[name] = seen.get(name, 0) + 1
        occurrences.append(Occurrence(i, id_, name, seen[name], rows, effective, written, grids[name]))
        bars.extend(rows)
    return Layout(tuple(bars), tuple(occurrences), grids, {name: section["bars"] for name, section in sections.items()})


def song_layout(state: dict[str, Any]) -> Layout:
    return layout_of(state["structure"]) if state.get("structure") else Layout()


def transposed_pitch(pitch: int, occurrence: Occurrence, *, drums: bool) -> int | None:
    shifted = pitch if drums else pitch + occurrence.transpose
    return shifted if 0 <= shifted <= 127 else None


def settings_occurrence(layout: Layout, selector: dict[str, str]) -> Occurrence | None:
    if "id" in selector:
        return next((o for o in layout.occurrences if o.id == selector["id"]), None)
    return next((o for o in reversed(layout.occurrences) if o.section == selector["last"]), None)


def selector_text(selector: dict[str, str]) -> str:
    kind, name = next(iter(selector.items()))
    return f"occurrence_settings[{kind}={name}]"



def occurrence_position_key(item: dict[str, Any]) -> tuple:
    """Stored address order, with a ramp arrival before a step at the same address."""
    return ("appended_bar" in item, item.get("bar", item.get("appended_bar")), item.get("pass", 1),
            item.get("beat", 1), item.get("tick", 0), not item.get("ramp", False))
