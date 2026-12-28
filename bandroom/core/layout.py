"""Section grids and the performed bars that lay them out in a song."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, NamedTuple

from bisect import bisect_left, bisect_right

from bandroom.core.inputs import find_name
from bandroom.dsl.automation import BEND_STEP, CONTROLLER_STEP, DEFAULT_BEND_RANGE, FILL, POINT, Curve, midi_value, sample
from bandroom.dsl.clip_fields import BENDS, CONTROLLER, KEYED
from bandroom.dsl.compile import Compiled, compile_clip
from bandroom.dsl.parse import Grid, TimeSig, parse_time_sig, shifted
from bandroom.errors import BandroomError
from bandroom.jsonutil import same_value, within
from bandroom.midi.numbers import DATA_BYTES, PORTAMENTO_CONTROL
from bandroom.spans import last_at

ADDRESS_FIELDS = ("bar", "appended_bar", "pass", "beat", "tick")

# Where a value a curve has on an occurrence's written form comes from, besides a sample a stretch reads (``POINT``,
# ``FILL``): the value where the lane starts again, an appended bar's hold of the section's written end, and what the
# written form's end carries (``Occurrence.lay``).
RETURN = "return"
HOLD = "hold"
END = "end"


class Laid(NamedTuple):
    """Where a value a curve has on an occurrence's written form comes from, decided where it is laid there
    (``Occurrence.lay``) and kept with the value wherever it is sent (``curve_events``): what laid it (``POINT``,
    ``FILL``, ``RETURN``, ``HOLD``, ``END``); the pass of the section it is laid on (None on appended bars); and the
    sample it reads (``sample``): its tick from the section's start, and the written point it is or moves from (its
    index in the curve's written list). A return to the value before the curve's first point reads no sample: both
    None. A tick on the written form answers another question (where on the form), and is not kept."""

    by: str
    pass_: int | None
    tick: int | None
    point: int | None

# Each setting of one occurrence, by its name, with the names its value is written with (an object's fields; for a
# list of positioned entries, one entry's), in the order the settings are read and shown in.
OCCURRENCE_SHAPES: dict[str, Any] = {
    "transpose": None,
    "repeat_bars": {"from_bar": None, "to_bar": None, "count": None, "written_count": None},
    "appended_bars": {"bars": None, "written_bars": None, "time_sig": None},
    "tempo_map": [dict.fromkeys((*ADDRESS_FIELDS, "bpm", "ramp"))],
    "key_changes": [dict.fromkeys((*ADDRESS_FIELDS, "key"))],
}
OCCURRENCE_FIELDS = tuple(OCCURRENCE_SHAPES)
# The settings that are lists of entries at positions in the occurrence; the others are one value for all of it.
OCCURRENCE_POSITIONED = tuple(name for name, shape in OCCURRENCE_SHAPES.items() if isinstance(shape, list))
OCCURRENCE_WHOLE = tuple(name for name in OCCURRENCE_FIELDS if name not in OCCURRENCE_POSITIONED)
OCCURRENCE_FORM = ("repeat_bars", "appended_bars")  # the whole settings that give an occurrence its bars (``written_rows``)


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
        return shifted(written_tick, self.written_start, self.start)


def source_ticks(grid: Grid, rows: tuple[Any, ...] | list[Any]) -> tuple[int, int]:
    """The section ticks that bars following each other on the section (``source_follows``) read: from the first
    one's start to the last one's end on the section's grid."""
    return grid.bar_start(rows[0].source_bar), grid.bar_end(rows[-1].source_bar)


def continued_grid(rows: tuple[Any, ...], section: Grid | None, section_bars: int) -> Grid:
    """Bars in order as one grid, continued past the last of them, when it is a section bar (not an appended one), by
    the section's grid past its ``section_bars`` bars. The written form of an occurrence and the song's bars are
    both laid out this way."""
    signatures = tuple(row.time_sig for row in rows)
    if rows and rows[-1].pass_ is not None and section is not None:
        signatures += section.time_sigs[section_bars:]
    return Grid(signatures)


def played_events(events: list[tuple[int, Any, bool]], occurrence: Occurrence, song_end: int, returns: dict[int, Any] | None = None,
                  changes: list[int] | None = None) -> list[tuple[int, Any]]:
    """What a lane plays in an occurrence: (song tick, value), in order. ``events`` are the lane's values on the
    occurrence's written form that it places, (tick, value, arrives), in order: its changes (``lane_changes``), and for
    a curve also the values placed where they equal the one before (``curve_events``); ``changes`` are the ticks of
    those that change the lane (all of them unless given). Nothing else decides what it sends, and everything this
    gives is sent. A value is passed on as given, so what a caller keeps with it (a curve's ``Laid``) stays with it.

    A run of played bars starts with what is written on its first tick. Where nothing is, a lane that changed in the
    written bars skipped before the run sends the value it reached there, so a transition can jump; a lane that
    changed nothing there sends nothing, and what played before stays. What the written form does inside the run
    follows. Nothing passes the run's end, except at the song's end, which carries the values the lane moves to there
    (``arrives``: a move's value or its target, not a value that starts there, such as a jump, a key change or a
    curve's first point). Where a played run reaches a tick where the lane returns to a value (``returns``, by tick: a
    curve's repeat passes, where ``Occurrence.lay`` gives one, each with the value it returns to as ``events`` give
    values), that value is sent again: the pass plays it, though nothing was written to change it (it is the value
    the lane holds there), so it is no change for a run that starts after skipped bars."""
    returns = returns or {}
    ticks = [tick for tick, _, _ in events]
    changed = ticks if changes is None else changes
    out: list[tuple[int, Any]] = []
    skipped_from = 0
    for run in occurrence.runs:
        lo, first = bisect_left(ticks, run.written_start), bisect_right(ticks, run.written_start)
        prior = last_at(ticks, run.written_start)
        if lo < first:
            out.extend((run.start, value) for _, value, _ in events[lo:first])
        elif prior is not None and run.written_start in returns:
            out.append((run.start, returns[run.written_start]))  # nothing placed at the run's start: the lane returns there
        elif bisect_left(changed, skipped_from) < bisect_left(changed, run.written_start):
            out.append((run.start, events[prior][1]))  # nothing at the run's start: the last change before it
        end = bisect_left(ticks, run.written_end)
        inside = [(run.song_tick(tick), value) for tick, value, _ in events[first:end]]
        for tick, value in returns.items():
            i = last_at(ticks, tick)
            if run.written_start < tick < run.written_end and i is not None and ticks[i] != tick:
                inside.append((run.song_tick(tick), value))
        out.extend(sorted(inside, key=lambda event: event[0]))
        if run.song_tick(run.written_end) == song_end:
            out.extend((song_end, value) for _, value, arrives in events[end:bisect_right(ticks, run.written_end)] if arrives)
        skipped_from = run.written_end
    return out


def changes_lane(values: list[tuple[Any, ...]]) -> list[bool]:
    """The one decision of which of a lane's values on an occurrence's written form, in order, each with its value
    second, change the lane: the first always, then each that differs from the one before it. It is made on what is
    written, before any of it is left out of play (``played_events``)."""
    return [not i or point[1] != values[i - 1][1] for i, point in enumerate(values)]


def lane_changes(values: list[tuple[int, Any, bool]]) -> list[tuple[int, Any, bool]]:
    """A lane's values on an occurrence's written form, (tick, value, arrives), kept where they change the lane
    (``changes_lane``)."""
    return [point for point, change in zip(values, changes_lane(values)) if change]


def curve_events(curve: Curve, occurrence: Occurrence, song_end: int, rest: Any = None, bend_range: float | None = DEFAULT_BEND_RANGE) -> list[tuple[int, Any, Laid]]:
    """What a curve sends in an occurrence, (song tick, value, laid), in order, ``laid`` being where the value comes
    from as ``Occurrence.lay`` laid it (``Laid``: what laid it, the pass, the sample tick and the written point), kept
    with the value from there on, for comparing what is written with what is sent: its values on the occurrence's
    written form (``Occurrence.lay``), each as MIDI carries it (``midi_value``), one per tick (the tick's last, with
    its origin: of points written at one tick, the last written), as the occurrence plays them (``played_events``). A
    point a stretch reads, on every pass, and a value the lane arrives at at the written form's end are placed even
    where they equal the value before; a filled step, the value a repeat's later pass starts again from and an
    appended bar's hold only where they differ from it. Only the values that change the lane carry it over skipped
    bars, each with where it was laid. A repeat's later pass sends again the value ``Occurrence.lay`` returns it to at
    its start, where it gives one, as laid there. A portamento control (``PORTAMENTO_CONTROL``) places only its points
    and filled steps that lie in played bars: nothing carries, returns or arrives. ``rest`` is what the lane holds
    before the curve's first point, which a later pass returns to: the controller's default, or for a parameter the
    value last sent, as sent; None when not known. ``bend_range`` None: a bend stays in semitones as written, for a
    track whose bends no one range carries all alike, where the range a value is carried in is the one in force where it
    plays (``automation.track_automation``)."""
    written = bend_range is None and curve.kind in BENDS
    found: dict[int, tuple[Any, tuple[str, int]]] = {}
    for tick, value, origin in sample(curve, BEND_STEP if curve.kind in BENDS else CONTROLLER_STEP):
        found[tick] = value if written else midi_value(curve, value, bend_range), origin
    laid = occurrence.lay([(tick, value, origin) for tick, (value, origin) in found.items()], rest)
    if curve.kind == CONTROLLER and curve.number == PORTAMENTO_CONTROL:
        placed = _placed([(tick, value, False, at) for tick, value, _, at in laid if at.by in (POINT, FILL)])
        played = played_events([(tick, (value, at), arrives) for tick, value, arrives, _, at in placed], occurrence, song_end, changes=[])
    else:
        restarts = occurrence.restarts()
        returns = {tick: (value, at) for tick, value, _, at in laid if tick in restarts}
        placed = _placed(laid)
        played = played_events([(tick, (value, at), arrives) for tick, value, arrives, _, at in placed], occurrence, song_end, returns,
                               changes=[tick for tick, _, _, change, _ in placed if change])
    return [(tick, value, at) for tick, (value, at) in played]


def _placed(laid: list[tuple[int, Any, bool, Laid]]) -> list[tuple[int, Any, bool, bool, Laid]]:
    """The values of a curve laid on a written form (``Occurrence.lay``) that are placed, as (tick, value, arrives,
    change, laid): each that changes the lane (``changes_lane``), and a point a stretch reads or a value that arrives at
    the written form's end where it does not."""
    out: list[tuple[int, Any, bool, bool, Laid]] = []
    for (tick, value, arrives, at), change in zip(laid, changes_lane(laid)):
        if change or at.by == POINT or (at.by == END and arrives):
            out.append((tick, value, arrives, change, at))
    return out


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
    # for each setting in effect, the row it came from, as its selector: ("id", occurrence id) or ("last", section)
    sources: dict[str, tuple[str, str]] = field(default_factory=dict)
    written_bars: int = 0  # how many of the section's bars the written form holds (``written_of``)
    written_appended: int = 0  # how many appended bars it holds; none when nothing is appended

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
    def appended_time_sig(self) -> TimeSig | None:
        """The signature every appended address of the occurrence has, past the written appended bars too (the
        appended bars store one); None when nothing is appended."""
        return next((row.time_sig for row in self.written if row.pass_ is None), None)

    @property
    def runs(self) -> tuple[Run, ...]:
        """The played bars, as stretches of the written form."""
        follows = lambda before, after: before.written_start + before.ticks == after.written_start and before.end == after.start
        return tuple(Run(run[0].written_start, run[-1].written_start + run[-1].ticks, run[0].start) for run in groups(self.rows, follows))

    def stretches(self) -> list[tuple[int, int, int, int | None]]:
        """The written form as stretches that read the section's ticks one after another, in order: (written start,
        first section tick, end section tick, pass). Appended bars (pass None) read no ticks: they hold the section's
        written end."""
        end = self.grid.bar_end(self.written_bars)
        return [
            (part[0].start, end, end, None) if part[0].pass_ is None else (part[0].start, *source_ticks(self.grid, part), part[0].pass_)
            for part in groups(self.written, source_follows)
        ]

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

    def lay(self, samples: list[tuple[int, Any, tuple[str, int]]], rest: Any = None) -> list[tuple[int, Any, bool, Laid]]:
        """A curve drawn on the section's grid (``samples``: (section tick, value, origin), in order, one per tick; the
        origin a ``sample``'s, (``POINT`` or ``FILL``, written point)) laid on the occurrence's written form, as (tick,
        value, arrives, laid), ``laid`` deciding here where the value comes from (``Laid``): each stretch reads its
        ticks, each value as its sample's origin on the stretch's pass; where the lane starts again (``restarts``), a
        lane with values before it starts from the value there, the sample before that section tick (``rest`` before the
        first sample, when known: no sample) (``RETURN``); appended bars hold the sample at the section's written end
        (``HOLD``, no pass); and the written form's end carries what the lane reaches there, the last stretch's sample
        at its end (``END``). A value arrives when the lane moves to it: not the first sample, which nothing leads to,
        and not one where the lane starts again."""
        ticks = [tick for tick, _, _ in samples]
        opening = ticks[0] if ticks else None
        restarts = self.restarts()
        out: list[tuple[int, Any, bool, Laid]] = []
        end: int | None = None
        pass_: int | None = None
        for start, first, last, pass_ in self.stretches():
            again = start in restarts
            appended = pass_ is None
            if again and out:
                i = last_at(ticks, first)
                value = rest if i is None else samples[i][1]
                if not (i is not None and ticks[i] == first) and value is not None:
                    at = Laid(RETURN, pass_, None, None) if i is None else Laid(RETURN, pass_, ticks[i], samples[i][2][1])
                    out.append((start, value, False, at))
            lo, hi = bisect_left(ticks, first), (bisect_right if appended else bisect_left)(ticks, last)
            out.extend((shifted(tick, first, start), value, tick != opening and not (again and tick == first),
                        Laid(HOLD if appended else by, pass_, tick, point))
                       for tick, value, (by, point) in samples[lo:hi])
            end = last
        if end is not None and pass_ is not None:
            lo, hi = bisect_left(ticks, end), bisect_right(ticks, end)
            out.extend((self.written_length, value, tick != opening, Laid(END, pass_, tick, point))
                       for tick, value, (_, point) in samples[lo:hi])
        return out

    def position_bar(self, item: dict[str, Any]) -> Bar | None:
        """The performed bar at a written position."""
        return row_at(self.rows, item)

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
        return row_at(self.written, item)

    def written_tick(self, item: dict[str, Any], *, ramp: bool = False) -> int | None:
        """Where a source or appended address is on the occurrence's written form, whether it plays or not; None when
        the written form has no place for it. Past the written end of the occurrence's last written part (the section
        with nothing appended, or the appended bars), the address continues that part's grid; a ramp may also arrive at
        the written end of the section before appended bars."""
        number, pass_ = written_address(item)
        appended = pass_ is None
        if (row := self.written_bar(item)) is not None:
            return address_tick(self.written_grid, shifted(self.written.index(row), 0, 1), item)
        written = self.written_appended if appended else self.written_bars
        if not written or pass_ not in (None, 1) or among(written, number):
            return None
        part = [row for row in self.written if (row.pass_ is None) == appended]
        if not appended and self.written_appended:
            arrival = ramp and number == written + 1 and beat_and_tick(item) == BAR_START
            return max(row.end for row in part) if arrival else None
        return address_tick(self.written_grid, shifted(number, written, len(self.written)), item)

    @cached_property
    def written_grid(self) -> Grid:
        """The occurrence's written form as one grid, its bars counted in written order and continued past its written
        end by its last written part: the appended bars' signature, or else the section's grid past its written bars."""
        return continued_grid(self.written, self.grid, self.written_bars)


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

    @property
    def source(self) -> tuple[int, int]:
        """The section ticks a span of section bars plays: from its first bar's start to its last bar's end."""
        return source_ticks(self.occurrence.grid, self.rows)

    def song_tick(self, tick: int) -> int:
        """Where a section tick of the span plays in the song."""
        return shifted(tick, self.source[0], self.start_tick)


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
        """The bars of each section the song plays (``OrderIndex.present``)."""
        return {name: bars for name, bars in self.section_lengths.items() if name in self.index.present}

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
            section: self.compile_clip(entry["clip"], where=clip_label(track_name, section))
            for section, entry in sorted(clips.items())
            if section in active
        }

    def standing(self, compiled: Compiled, occurrence: Occurrence, *, drums: bool) -> Standing:
        """How a clip's notes and curves stand in one of its section's occurrences (``Standing``)."""
        return Standing(self, occurrence, compiled, drums)

    def plays(self, compiled: dict[str, Compiled], *, drums: bool = False) -> bool:
        """Whether a track's clips (``compiled``) play: a note or a curve's value reaches what plays."""
        return any(
            here.plays_notes or any(here.plays(curve) for curve, _, _ in here.curves)
            for o in self.occurrences if o.section in compiled
            for here in [self.standing(compiled[o.section], o, drums=drums)]
        )

    def sends(self, curve: Curve, occurrence: Occurrence) -> bool:
        """Whether a curve sends anything in the occurrence, by the export's own projection (``curve_events``). It gives
        something exactly when the curve's first value on the written form plays or is carried into a played run (a
        portamento control's, only when one of its points or filled steps lies in a played run: nothing carries it), so
        neither the value the lane holds before it nor the track's bend range changes the answer."""
        return bool(curve_events(curve, occurrence, self.end))

    def curve_plays(self, curve: Curve, occurrence: Occurrence, *, drums: bool) -> bool:
        """Whether a curve sends anything in the occurrence: its values reach what plays, and the pitch of a key's
        curve, transposed, is still a MIDI note."""
        return self.sends(curve, occurrence) and not curve_in(curve, occurrence, drums=drums)[1]

    def of(self, name: str) -> list[Occurrence]:
        return [o for o in self.occurrences if o.section == name]

    @cached_property
    def index(self) -> OrderIndex:
        return order_index(self.occurrences)

    @cached_property
    def by_id(self) -> dict[str, Occurrence]:
        return {o.id: o for o in self.occurrences}

    def holds_bar(self, section: str, bar: int, *, in_order: bool = True) -> bool:
        """Whether ``section`` plays bar ``bar`` of its own: within its bars and, ``in_order``, in the song's order
        (a section out of it plays none)."""
        return among((self.lengths() if in_order else self.section_lengths).get(section, 0), bar)

    def section_ticks(self, name: str) -> int:
        return self.grids[name].bar_end(self.section_lengths[name])

    @cached_property
    def occurrence_of(self) -> dict[int, Occurrence]:
        """The occurrence each performed song bar is in, by the bar's number."""
        return {row.number: occurrence for occurrence in self.occurrences for row in occurrence.rows}

    def crossing(self, from_bar: int, to_bar: int) -> list[tuple[Occurrence, int, int]]:
        """The occurrences song bars ``from_bar``-``to_bar`` cross, in order, each with the first and last of those
        bars in it (song bars)."""
        return [
            (o, max(from_bar, o.start_bar), min(to_bar, o.end_bar))
            for o in self.occurrences if o.start_bar <= to_bar and o.end_bar >= from_bar
        ]

    @cached_property
    def song_grid(self) -> Grid:
        """The performed bars as one grid, continued past the song's end as its last row goes on (``continued_grid``): a
        section bar by its section's grid, an appended bar by its own signature."""
        if not self.occurrences:
            return continued_grid(self.bars, None, 0)
        section = self.occurrences[-1].section
        return continued_grid(self.bars, self.grids[section], self.section_lengths[section])

    def tick(self, bar: int, beat: int = 1, tick: int = 0) -> int:
        return self.song_grid.tick(bar, beat, tick)

    def played_tick(self, item: dict[str, Any]) -> int | None:
        return None if item.get("not_played") else self.position_tick(item)

    def position_tick(self, item: dict[str, Any]) -> int | None:
        """Resolve a written song address against the performed grid."""
        bar = item["bar"]
        if not among(self.total_bars, bar):
            return None
        return address_tick(self.song_grid, bar, item)

    def not_played(self, item: dict[str, Any]) -> bool:
        return bool(self.bars) and self.played_tick(item) is None

    def split(self, from_bar: int, to_bar: int) -> list[Span]:
        """Split song bars at occurrence boundaries, jumps, pass changes and appended bars."""
        return [
            Span(occurrence, part)
            for occurrence, first, last in self.crossing(from_bar, to_bar)
            for part in groups(occurrence.rows[shifted(first, occurrence.start_bar, 0) : shifted(last, occurrence.start_bar, 0) + 1], source_follows)
        ]

    def spans(self, occurrence: Occurrence) -> list[Span]:
        return self.split(occurrence.start_bar, occurrence.end_bar)

    def transitions(self) -> frozenset[int]:
        """The song bars that begin a transition: two played bars that are not neighbours on the written form meet
        there (an occurrence's played bars leave part of its written form out), so a value may jump."""
        out: set[int] = set()
        previous: Occurrence | None = None
        for occurrence in self.occurrences:
            if previous is not None and previous.runs[-1].written_end != previous.written_length:
                out.add(occurrence.start_bar)  # the occurrence before stops short of the end of its written form
            for run in occurrence.runs[1:]:
                out.add(next(row.number for row in occurrence.rows if row.start == run.start))
            previous = occurrence
        return frozenset(out)


# What an address means where it leaves a field out: the first pass, at the bar's start. The one table of these: every
# reader of an address takes them from here, and its stored form leaves each of them out (``stored_address``).
ADDRESS_DEFAULTS = {"pass": 1, "beat": 1, "tick": 0}
BAR_START = (ADDRESS_DEFAULTS["beat"], ADDRESS_DEFAULTS["tick"])  # the beat and tick where a bar starts
POSITION_FIELDS = ("bar", "beat", "tick")  # a song address as a position, in order: what ``song_position_key`` orders
FIRST_POSITION = (1, *BAR_START)  # the song's first bar, at its start


def groups(rows: Any, follows: Any) -> list[tuple[Any, ...]]:
    """``rows`` in stretches of consecutive rows, each row in the stretch of the one before when ``follows(before,
    row)``."""
    out: list[list[Any]] = []
    for row in rows:
        if out and follows(out[-1][-1], row):
            out[-1].append(row)
        else:
            out.append([row])
    return [tuple(part) for part in out]


def source_follows(before: Any, after: Any) -> bool:
    """Whether a written or performed bar reads on from the one before in its section: the same pass (or both appended)
    and the next bar."""
    return before.pass_ == after.pass_ and before.source_bar + 1 == after.source_bar


def row_at(rows: Any, item: dict[str, Any]) -> Any:
    """The bar among ``rows`` (written or performed) that an occurrence's address names (``written_address``)."""
    return next((row for row in rows if (row.source_bar, row.pass_) == written_address(item)), None)


def written_address(item: dict[str, Any]) -> tuple[int, int | None]:
    """The written bar an occurrence's address names, as (bar, pass): an appended bar has no pass (None), and a section
    bar given no pass is on the first one (``ADDRESS_DEFAULTS``)."""
    if "appended_bar" in item:
        return item["appended_bar"], None
    return item["bar"], item.get("pass", ADDRESS_DEFAULTS["pass"])


def beat_and_tick(item: dict[str, Any]) -> tuple[int, int]:
    """The beat and tick of an address, the bar's start (``ADDRESS_DEFAULTS``) where it leaves them out."""
    return item.get("beat", ADDRESS_DEFAULTS["beat"]), item.get("tick", ADDRESS_DEFAULTS["tick"])


def address_tick(grid: Grid, bar: int, item: dict[str, Any]) -> int | None:
    """Where an address's beat and tick fall in bar ``bar`` of ``grid`` (``Grid.tick``), or None when the bar has no
    such beat or tick."""
    beat, tick = beat_and_tick(item)
    return grid.tick(bar, beat, tick) if grid.time_sig(bar).holds(beat, tick) else None


def stored_address(item: dict[str, Any]) -> dict[str, Any]:
    """An address as it is stored, the one normal form: its bar (``bar`` or ``appended_bar``), and its pass, beat and
    tick only where they are not what leaving them out means (``ADDRESS_DEFAULTS``). Two spellings of one position
    have one stored form."""
    return {field: item[field] for field in ADDRESS_FIELDS if field in item and not _is_default(field, item[field])}


def packed_address(position: tuple[int, int, int]) -> dict[str, Any]:
    """A bar, beat and tick (``POSITION_FIELDS``) as a stored address."""
    return stored_address(dict(zip(POSITION_FIELDS, position)))


def _is_default(field: str, value: Any) -> bool:
    return field in ADDRESS_DEFAULTS and type(value) in (int, float) and value == ADDRESS_DEFAULTS[field]


def entry_identity(item: Any) -> str:
    """What a positioned entry (one with an address) is, by value: the entry with its address in the stored form
    (``stored_address``), then as ``same_value`` gives a value. The one identity of such an entry: a given entry is a
    kept one sent back as read when they are the same by it, and a kept entry is known by it across changes."""
    if not isinstance(item, dict):
        return same_value(item)
    return same_value({**{k: v for k, v in item.items() if k not in ADDRESS_FIELDS}, **stored_address(item)})


def new_occurrence_id(section_id: str, revision: int, inserted: int) -> str:
    """The id of an occurrence a change inserts: its section's id, then the change's revision and how many it
    inserted before this one, counting from 1."""
    return f"{section_id}/{revision}:{inserted}"


def section_names_by_id(sections: dict[str, Any]) -> dict[str, str]:
    """Each section's name now, by its id (what holds a section across renames); ``sections`` as the structure keeps them."""
    return {section["id"]: name for name, section in sections.items()}


def occurrence_section_id(occurrence_id: str) -> str:
    """The id of the section an occurrence id belongs to."""
    return occurrence_id.partition("/")[0]


def address_order(place: tuple[Any, ...], ramp: bool | None = None) -> tuple[Any, ...]:
    """The order of positioned things by their place (a song address, an occurrence's address, or a tick it resolves
    to), and at one place a ramp's arrival before a jump; ``ramp`` None where the list has no ramps to order."""
    return place if ramp is None else (*place, not ramp)


def song_position_key(item: dict[str, Any]) -> tuple[int, int, int]:
    """Song address order: bar, beat, tick."""
    return address_order((item["bar"], *beat_and_tick(item)))


def bars_text(first: int, last: int) -> str:
    return f"{first}-{last}" if last > first else str(first)


def clip_label(track: str, section: str) -> str:
    """How a clip is named in errors, answers and lines: ``Piano@Verse``."""
    return f"{track}@{section}"


def bar_labels(tracks: list[str], texts: list[str]) -> list[str]:
    """Labels such as ``Piano@9-16``: each track with each stretch of bars (``bars_text``); the stretches alone when
    there is no track."""
    return [f"{t}@{text}" for t in tracks for text in texts] or [f"@{text}" for text in texts]


def signature_schedule(section: dict[str, Any]) -> dict[int, TimeSig]:
    """The bars where a section's time signature is set, with the signature from there: its first signature at bar 1,
    then its changes."""
    return {1: parse_time_sig(section["time_sig"]), **{change["bar"]: parse_time_sig(change["time_sig"]) for change in section.get("time_sig_changes", [])}}


def bar_time_sigs(section: dict[str, Any], total_bars: int) -> list[TimeSig]:
    """Build a section's signature schedule, including changes in its retained tail."""
    changes = signature_schedule(section)
    current = changes[1]
    out = []
    for bar in range(1, total_bars + 1):
        current = changes.get(bar, current)
        out.append(current)
    return out


# The form values that play part of what is written: each played field with the field of how many are written. A
# section's and appended bars' ``bars``, a repeat's ``count``.
WRITTEN = {"bars": "written_bars", "count": "written_count"}


def written_of(form: dict[str, Any], played: str = "bars") -> Any:
    """How many of a form value are written (a section's or appended bars, a repeat's traversals); ``played`` is how
    many of them play, and the written number is stored only when it is larger."""
    return form.get(WRITTEN[played], form.get(played))


def form_fields(played: str, number: int, written: int) -> dict[str, int]:
    """A form value as it is stored: how many play, and how many are written only when that is more."""
    return {played: number, **({WRITTEN[played]: written} if written > number else {})}


def set_form(holder: dict[str, Any], played: str, number: int, written: int) -> None:
    """Store a form value in ``holder`` (``form_fields``), taking away a written number it no longer needs."""
    holder.pop(WRITTEN[played], None)
    holder.update(form_fields(played, number, written))


def section_grid(section: dict[str, Any]) -> Grid:
    last = max((item["bar"] for item in section.get("time_sig_changes", [])), default=1)
    return Grid(tuple(bar_time_sigs(section, max(last, written_of(section)))))


def setting_rows(structure: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """The setting rows whose selector names section ``name`` or one of its occurrences (``selector_section``)."""
    names_by_id = section_names_by_id(structure["sections"])
    return [row for row in structure["occurrence_settings"] if selector_section(row["occurrence"], names_by_id) == name]


def among(count: int, number: int) -> bool:
    """Whether the ``number``-th (counted from 1) is among the first ``count``: a bar of a section or of appended bars
    among those that play (or are written), a repeat's pass among its traversals, a song bar among the song's, an
    occurrence among a section's, a bar among a chord chart's. One past them is kept, not played. The one extent test:
    the limit is the argument; the comparison is ``within``, as every range check's."""
    return within(number, 1, count)


def repeat_fits(repeat: dict[str, Any], bars: int) -> bool:
    """Whether a repeat's range is within ``bars`` bars of its section: the bars that play, for its later passes to
    play; the bars written, for them to be written."""
    return among(bars, repeat["to_bar"])


def written_rows(section: dict[str, Any], grid: Grid, settings: dict[str, Any]) -> tuple[WrittenBar, ...]:
    """An occurrence's written bars in order: the section's, every written traversal of its repeat, and its written
    appended bars. A section bar plays when it is within ``bars``; a repeat's later traversals play, up to ``count``,
    only when the whole range plays (no partial traversal); an appended bar plays when it is within the appended
    ``bars``."""
    length, written = section["bars"], written_of(section)
    rows = [(bar, 1, grid.time_sig(bar), among(length, bar)) for bar in range(1, written + 1)]
    repeat = settings.get("repeat_bars")
    if repeat and repeat_fits(repeat, written):
        rows[repeat["to_bar"]:repeat["to_bar"]] = [
            (bar, pass_, grid.time_sig(bar), repeat_fits(repeat, length) and among(repeat["count"], pass_))
            for pass_ in range(2, written_of(repeat, "count") + 1)
            for bar in range(repeat["from_bar"], repeat["to_bar"] + 1)
        ]
    appended = settings.get("appended_bars")
    if appended:
        time_sig = parse_time_sig(appended["time_sig"])
        rows.extend((bar, None, time_sig, among(appended["bars"], bar)) for bar in range(1, written_of(appended) + 1))
    form = Grid(tuple(signature for _, _, signature, _ in rows))  # where each written bar starts
    return tuple(WrittenBar(bar, pass_, signature, form.bar_start(i), plays) for i, (bar, pass_, signature, plays) in enumerate(rows, 1))


def occurrence_rows(written: tuple[WrittenBar, ...], start_bar: int = 1, start: int = 0) -> tuple[Bar, ...]:
    """The bars of an occurrence that play, numbered and timed in the song."""
    played = [row for row in written if row.plays]
    grid = Grid(tuple(row.time_sig for row in played))  # where each played bar starts, from the occurrence's start
    return tuple(Bar(shifted(i, 1, start_bar), shifted(grid.bar_start(i), 0, start), row.time_sig, row.source_bar, row.pass_, row.start)
                 for i, row in enumerate(played, 1))


def selector_key(selector: dict[str, str]) -> tuple[str, str]:
    """A setting row's selector (``{"id": occurrence id}`` or ``{"last": section}``) as (kind, value): what tells the
    two kinds apart and what a row is known by."""
    return next(iter(selector.items()))


def selector_section(selector: dict[str, str], names_by_id: dict[str, str]) -> str | None:
    """The section a selector names (``{"last": section}``) or whose occurrence it names (``{"id": occurrence id}``),
    by its name now (``names_by_id``, as ``section_names_by_id`` gives it); None for an occurrence of no section."""
    kind, value = selector_key(selector)
    return value if kind == "last" else names_by_id.get(occurrence_section_id(value))


def selector_identity(selector: dict[str, str], sections: dict[str, Any]) -> tuple[str, str]:
    """A selector as what holds across renames: ("last", the section's id) or ("id", the occurrence id). ``sections``
    as the structure keeps them; a ``last`` naming none of them stays as named. ``identified_selector`` is the
    inverse."""
    kind, value = selector_key(selector)
    return (kind, sections[value]["id"]) if kind == "last" and value in sections else (kind, value)


def identified_selector(identity: tuple[str, str], names_by_id: dict[str, str]) -> dict[str, str | None]:
    """The selector a ``selector_identity`` stands for in the song now: its section by its name now (``names_by_id``,
    as ``section_names_by_id`` gives it; None for a section gone)."""
    kind, value = identity
    return {kind: names_by_id.get(value) if kind == "last" else value}


def settings_by_selector(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Stored setting rows as their settings by selector (``selector_key``); ``settings_rows`` is the inverse."""
    return {selector_key(row["occurrence"]): {field: row[field] for field in OCCURRENCE_FIELDS if field in row} for row in rows}


def settings_rows(settings: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    """Settings by selector as they are stored: one row for each selector with settings, in selector order."""
    return [{"occurrence": {kind: value}, **fields} for (kind, value), fields in sorted(settings.items()) if fields]


@dataclass(frozen=True)
class OrderIndex:
    """What an order of occurrences holds: the sections it plays, each occurrence id with its section, in order, and
    each section's last occurrence. A proposed order may hold occurrences with no id yet (to be inserted): they count
    among the sections played, and none is listed by id."""

    present: frozenset[str]  # the sections the order plays
    sections: dict[str, str]  # occurrence id -> section
    last: dict[str, str | None]  # section -> the id of its last occurrence


def order_index(order: Any) -> OrderIndex:
    """The index of an order of occurrences: stored or proposed occurrence rows, or a built layout's occurrences."""
    pairs = [(row["id"], row["section"]) if isinstance(row, dict) else (row.id, row.section) for row in order]
    return OrderIndex(frozenset(section for _, section in pairs), {id_: section for id_, section in pairs if id_ is not None},
                      {section: id_ for id_, section in pairs})


def layout_of(structure: dict[str, Any]) -> Layout:
    sections = structure["sections"]
    grids = {name: section_grid(section) for name, section in sections.items()}
    settings = settings_by_selector(structure["occurrence_settings"])
    last = order_index(structure["occurrences"]).last
    bars: list[Bar] = []
    occurrences = []
    seen: dict[str, int] = {}
    for i, row in enumerate(structure["occurrences"]):
        name, id_ = row["section"], row["id"]
        # The section's last occurrence takes the settings of its "last" row; an "id" row's setting replaces one of
        # those field by field. This is the one place that decides which row's setting is in effect.
        sources = {field: ("last", name) for field in settings.get(("last", name), {})} if id_ == last[name] else {}
        sources.update({field: ("id", id_) for field in settings.get(("id", id_), {})})
        effective = {field: settings[source][field] for field, source in sources.items()}
        written = written_rows(sections[name], grids[name], effective)
        rows = occurrence_rows(written, shifted(len(bars), 0, 1), bars[-1].end if bars else 0)
        seen[name] = seen.get(name, 0) + 1
        appended = effective.get("appended_bars")
        occurrences.append(Occurrence(i, id_, name, seen[name], rows, effective, written, grids[name], sources,
                                      written_of(sections[name]), written_of(appended) if appended else 0))
        bars.extend(rows)
    return Layout(tuple(bars), tuple(occurrences), grids, {name: section["bars"] for name, section in sections.items()})


def song_layout(state: dict[str, Any]) -> Layout:
    return layout_of(state["structure"]) if state.get("structure") else Layout()


def transposed_pitch(pitch: int, occurrence: Occurrence, *, drums: bool) -> int | None:
    shifted = pitch if drums else pitch + occurrence.transpose
    return shifted if shifted in DATA_BYTES else None


def curve_in(curve: Curve, occurrence: Occurrence, *, drums: bool) -> tuple[int | None, bool]:
    """What a curve moves in an occurrence, and whether the occurrence's transposition takes it out of MIDI: the pitch
    of a curve of one key (key pressure, key bend), transposed; any other curve its own number."""
    if curve.kind not in KEYED:
        return curve.number, False
    pitch = transposed_pitch(curve.number, occurrence, drums=drums)
    return pitch, pitch is None


@dataclass(frozen=True)
class Standing:
    """How each note and curve of a compiled clip stands in one occurrence of its section: a note's pitch there (None
    when the transposition takes it out of MIDI), what a curve moves there (``curve_in``), and whether a curve sends
    anything there (``Layout.sends``). Each reader takes what it asks of it."""

    layout: Layout
    occurrence: Occurrence
    compiled: Compiled
    drums: bool

    @cached_property
    def notes(self) -> tuple[tuple[Any, int | None], ...]:
        return tuple((note, transposed_pitch(note.pitch, self.occurrence, drums=self.drums)) for note in self.compiled.notes)

    @property
    def plays_notes(self) -> bool:
        """Whether a note sounds here: one whose pitch the transposition keeps in MIDI."""
        return any(pitch is not None for _, pitch in self.notes)

    @cached_property
    def curves(self) -> tuple[tuple[Curve, int | None, bool], ...]:
        return tuple((curve, *curve_in(curve, self.occurrence, drums=self.drums)) for curve in self.compiled.curves)

    def sends(self, curve: Curve) -> bool:
        return self.layout.sends(curve, self.occurrence)

    def plays(self, curve: Curve) -> bool:
        """Whether a curve sends anything here and what it moves is still MIDI (``Layout.curve_plays``)."""
        return self.layout.curve_plays(curve, self.occurrence, drums=self.drums)


def settings_occurrence(layout: Layout, selector: dict[str, str]) -> Occurrence | None:
    """The occurrence a setting row's selector names, if the song plays it."""
    kind, value = selector_key(selector)
    return layout.by_id.get(value if kind == "id" else layout.index.last.get(value))


def governed(layout: Layout, selector: dict[str, str], field: str) -> Occurrence | None:
    """The occurrence where a setting row's ``field`` is in effect: the one its selector names, unless another row's
    setting of that field replaces it there (``layout_of``); None when it is in effect nowhere."""
    occurrence = settings_occurrence(layout, selector)
    return occurrence if occurrence is not None and occurrence.sources.get(field) == selector_key(selector) else None


def places_entry(occurrence: Occurrence, item: dict[str, Any]) -> bool:
    """Whether an occurrence's written form has a place for a positioned entry of its settings (a tempo or key mark,
    ramp arrivals included) in the bars it plays (``Occurrence.played_tick``). A list of them written whole replaces those
    it places and keeps the rest (``rules._occurrence_list``)."""
    return occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is not None


def beyond_bars(section: dict[str, Any], bar: int) -> bool:
    """Whether bar ``bar`` of a section is past the bars it plays: a list of its time signature changes or a chord chart
    written whole replaces what is on the bars it plays and keeps what is past them (``rules._signature_changes``,
    ``rules._section_chords``)."""
    return not among(section["bars"], bar)


def selector_text(selector: dict[str, str]) -> str:
    kind, name = selector_key(selector)
    return f"occurrence_settings[{kind}={name}]"



def occurrence_position_key(item: dict[str, Any]) -> tuple:
    """Stored address order, with a ramp arrival before a step at the same address."""
    return address_order(("appended_bar" in item, *written_address(item), *beat_and_tick(item)), item.get("ramp", False))
