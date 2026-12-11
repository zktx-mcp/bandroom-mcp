"""Section grids and the performed bars that lay them out in a song."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bandroom.core.inputs import find_name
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
class Occurrence:
    """One visit to a section, with expanded bars and effective settings."""

    index: int
    id: str
    section: str
    number: int
    rows: tuple[Bar, ...]
    settings: dict[str, Any]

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

    def position_bar(self, item: dict[str, Any]) -> Bar | None:
        """The performed bar at a written position."""
        appended = "appended_bar" in item
        number = item["appended_bar" if appended else "bar"]
        pass_ = None if appended else item.get("pass", 1)
        return next((row for row in self.rows if (row.source_bar, row.pass_) == (number, pass_)), None)

    def placed_tick(self, item: dict[str, Any], *, ramp: bool = False) -> int | None:
        """Resolve a source or appended address, including a ramp's end target."""
        appended = "appended_bar" in item
        number = item["appended_bar" if appended else "bar"]
        relevant = [row for row in self.rows if (row.pass_ is None) == appended]
        if not relevant:
            return None
        if ramp and "pass" not in item and number == relevant[-1].source_bar + 1 and (item.get("beat", 1), item.get("tick", 0)) == (1, 0):
            return relevant[-1].end
        row = self.position_bar(item)
        return address_tick(row.start, row.time_sig, item) if row else None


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
            or any(curve.kind != "key_pressure" or transposed_pitch(curve.number, o, drums=drums) is not None for curve in compiled[o.section].curves)
            for o in self.occurrences if o.section in compiled
        )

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


def section_grid(section: dict[str, Any]) -> Grid:
    last = max((item["bar"] for item in section.get("time_sig_changes", [])), default=1)
    return Grid(tuple(bar_time_sigs(section, max(last, section["bars"]))))


def setting_rows(structure: dict[str, Any], name: str) -> list[dict[str, Any]]:
    section_id = structure["sections"][name]["id"]
    return [
        row for row in structure["occurrence_settings"]
        if row["occurrence"].get("last") == name or row["occurrence"].get("id", "").partition("/")[0] == section_id
    ]


def occurrence_rows(section: dict[str, Any], grid: Grid, settings: dict[str, Any], start_bar: int = 1, start: int = 0) -> tuple[Bar, ...]:
    length = section["bars"]
    performed = [(bar, 1, grid.time_sig(bar)) for bar in range(1, length + 1)]
    repeat = settings.get("repeat_bars")
    if repeat and repeat["to_bar"] <= length:
        performed[repeat["to_bar"]:repeat["to_bar"]] = [
            (bar, pass_, grid.time_sig(bar))
            for pass_ in range(2, repeat["count"] + 1)
            for bar in range(repeat["from_bar"], repeat["to_bar"] + 1)
        ]
    appended = settings.get("appended_bars")
    if appended:
        time_sig = parse_time_sig(appended["time_sig"])
        performed.extend((bar, None, time_sig) for bar in range(1, appended["bars"] + 1))
    rows = []
    for number, (bar, pass_, signature) in enumerate(performed, start_bar):
        rows.append(Bar(number, start, signature, bar, pass_))
        start += signature.ticks_per_bar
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
        rows = occurrence_rows(sections[name], grids[name], effective, len(bars) + 1, bars[-1].end if bars else 0)
        seen[name] = seen.get(name, 0) + 1
        occurrences.append(Occurrence(i, id_, name, seen[name], rows, effective))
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
