"""The song laid out on its bars: every bar, every section occurrence, and each section's grid.

Everything that counts bars, beats or ticks over the whole song goes through
one ``Layout``. It is built once from the song (its time signatures) and the
list of sections, and handed to whoever needs it, so the rules, the views, the
export, tags and the selection all count the same way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bandroom.core.inputs import find_name
from bandroom.dsl.compile import Compiled, compile_clip
from bandroom.dsl.parse import Grid, TimeSig, parse_time_sig
from bandroom.errors import BandroomError


@dataclass(frozen=True)
class Bar:
    """One bar of the song: where it starts and its time signature."""

    number: int  # 1-based, counted over the whole song
    start: int  # tick
    numerator: int
    denominator: int

    @property
    def time_sig(self) -> TimeSig:
        return TimeSig(self.numerator, self.denominator)

    @property
    def beat_ticks(self) -> int:
        return self.time_sig.ticks_per_beat

    @property
    def ticks(self) -> int:
        return self.numerator * self.beat_ticks

    @property
    def end(self) -> int:
        return self.start + self.ticks


@dataclass(frozen=True)
class Occurrence:
    """One occurrence of a section in the song."""

    index: int  # its index in the song's list of sections, from 0
    name: str
    number: int  # which occurrence of this section it is, from 1
    bars: int
    start_bar: int  # 1-based, over the whole song
    start_tick: int
    ticks: int

    @property
    def end_bar(self) -> int:
        return self.start_bar + self.bars - 1


@dataclass(frozen=True)
class Span:
    """Part of one occurrence: bars ``from_bar``-``to_bar`` counted inside the section."""

    occurrence: Occurrence
    from_bar: int
    to_bar: int


@dataclass(frozen=True)
class Layout:
    bars: tuple[Bar, ...] = ()
    occurrences: tuple[Occurrence, ...] = ()
    grids: dict[str, Grid] = field(default_factory=dict)  # each section's bars as its clips count them

    @property
    def total_bars(self) -> int:
        return len(self.bars)

    @property
    def end(self) -> int:
        """The tick where the song ends."""
        return self.bars[-1].end if self.bars else 0

    def lengths(self) -> dict[str, int]:
        return {o.name: o.bars for o in self.occurrences}

    def section(self, given: Any, *, where: str) -> str:
        """The section a call names, by its name as the song keeps it (matched by ``name_key``); otherwise
        SECTION_MISSING, with the sections there are."""
        name = find_name(self.grids, given)
        if name is None:
            hint = f"Sections: {', '.join(sorted(self.grids))}." if self.grids else "The song has no sections yet."
            raise BandroomError("SECTION_MISSING", f"Unknown section {given!r}", where=where, hint=hint)
        return name

    def compile_clip(self, clip: dict[str, Any], *, where: str) -> Compiled:
        """A clip compiled on the bars of its section (``clip["section"]``, a section of the song)."""
        section = clip["section"]
        return compile_clip(clip, self.grids[section], self.section_ticks(section), where=where)

    def compile_track(self, track_name: str, clips: dict[str, Any]) -> dict[str, Compiled]:
        """Every clip of a track (``state["clips"][track_name]``) whose section is in the song, compiled, by section.
        The clips of a section taken out of the song are kept but not played."""
        return {section: self.compile_clip(entry["clip"], where=f"{track_name}@{section}") for section, entry in sorted(clips.items()) if section in self.grids}

    def plays(self, track_name: str, clips: dict[str, Any]) -> bool:
        """Whether a track (its clips, ``state["clips"][track_name]``) plays anything: a note or automation on bars and
        beats a section of the song has."""
        return any(compiled.notes or compiled.curves for compiled in self.compile_track(track_name, clips).values())

    def first(self, name: str) -> Occurrence | None:
        return next((o for o in self.occurrences if o.name == name), None)

    def of(self, name: str) -> list[Occurrence]:
        return [o for o in self.occurrences if o.name == name]

    def section_ticks(self, name: str) -> int:
        """How long section ``name`` is, in ticks (the same at every occurrence)."""
        occurrence = self.first(name)
        assert occurrence is not None, name
        return occurrence.ticks

    def tick(self, bar: int, beat: int = 1, tick: int = 0) -> int:
        """The tick of a song position. Bar total_bars+1, beat 1 is the end of the song."""
        if bar == len(self.bars) + 1 and self.bars:
            last = self.bars[-1]
            return last.end + (beat - 1) * last.beat_ticks + tick
        row = self.bars[bar - 1]
        return row.start + (beat - 1) * row.beat_ticks + tick

    def played_tick(self, item: dict[str, Any], *, at_end: bool = False) -> int | None:
        """The tick of something placed on the song's bars ({bar, beat?, tick?}), or None when that position is no longer in
        the song (the song was shortened, or its bar got fewer beats): such things are kept but not played.
        ``at_end``: the end of the song (bar total_bars+1, beat 1) is a position too, as it is for a gradual tempo change."""
        bar, beat, tick = item["bar"], item.get("beat", 1), item.get("tick", 0)
        if at_end and self.bars and (bar, beat, tick) == (len(self.bars) + 1, 1, 0):
            return self.end
        if bar > len(self.bars) or beat > self.bars[bar - 1].numerator or tick >= self.bars[bar - 1].beat_ticks:
            return None
        return self.tick(bar, beat, tick)

    def not_played(self, item: dict[str, Any], *, at_end: bool = False) -> bool:
        """Whether something placed on the song's bars is kept but not played: the song has bars, and not its position.
        Before the song has bars, changes sit on bars alone and none is kept back."""
        return bool(self.bars) and self.played_tick(item, at_end=at_end) is None

    def split(self, from_bar: int, to_bar: int) -> list[Span]:
        """Song bars ``from_bar``-``to_bar``, cut into the occurrences they cross."""
        out = []
        for o in self.occurrences:
            lo, hi = max(from_bar, o.start_bar), min(to_bar, o.end_bar)
            if lo <= hi:
                out.append(Span(o, lo - o.start_bar + 1, hi - o.start_bar + 1))
        return out

    def repeat_conflicts(self) -> list[tuple[str, int, int]]:
        """Sections that repeat with different time signatures: (name, first start bar, other start bar)."""
        out = []
        for o in self.occurrences:
            first = self.first(o.name)
            assert first is not None
            if o is not first and self._time_sigs(o) != self._time_sigs(first):
                out.append((o.name, first.start_bar, o.start_bar))
        return out

    def _time_sigs(self, o: Occurrence) -> tuple[TimeSig, ...]:
        return tuple(bar.time_sig for bar in self.bars[o.start_bar - 1 : o.end_bar])


def bars_text(first: int, last: int) -> str:
    """A stretch of bars as written: '9-16', or '9' for one bar."""
    return f"{first}-{last}" if last > first else str(first)


def bar_time_sigs(song: dict[str, Any], total_bars: int) -> list[TimeSig]:
    """The time signature of each of the song's bars: the song's own, changed from each time_sig change's bar on."""
    current = parse_time_sig(song["time_sig"])
    changes = sorted(song.get("time_sig_changes") or [], key=lambda change: change["bar"])
    out, i = [], 0
    for bar in range(1, total_bars + 1):
        while i < len(changes) and changes[i]["bar"] <= bar:
            current = parse_time_sig(changes[i]["time_sig"])
            i += 1
        out.append(current)
    return out


def layout_of(song: dict[str, Any], sections: list[dict[str, Any]]) -> Layout:
    """The layout of a song with these time signatures and this list of sections."""
    bars: list[Bar] = []
    start = 0
    for n, time_sig in enumerate(bar_time_sigs(song, sum(section["bars"] for section in sections)), start=1):
        bars.append(Bar(n, start, time_sig.numerator, time_sig.denominator))
        start += time_sig.ticks_per_bar
    occurrences: list[Occurrence] = []
    grids: dict[str, Grid] = {}
    seen: dict[str, int] = {}
    bar = 1
    for i, section in enumerate(sections):
        name, length = section["name"], section["bars"]
        first, last = bars[bar - 1], bars[bar + length - 2]
        seen[name] = seen.get(name, 0) + 1
        occurrences.append(Occurrence(i, name, seen[name], length, bar, first.start, last.end - first.start))
        grids.setdefault(name, Grid(tuple(b.time_sig for b in bars[bar - 1 : bar - 1 + length])))
        bar += length
    return Layout(tuple(bars), tuple(occurrences), grids)


def song_layout(state: dict[str, Any]) -> Layout:
    """The layout of the song as it is now; empty before the song has a structure."""
    structure = state.get("structure")
    if not structure or not state.get("song"):
        return Layout()
    return layout_of(state["song"], structure["sections"])
