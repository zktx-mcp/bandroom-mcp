"""Section grids and the bars that lay them out in the song.

A section is a named run of bars that owns everything written in it: its time signatures, tempo and key marks,
transposition and chords, each track's clip, and what the song and its tracks place at an address in it. The song plays
the sections of its order, each once, one after another. An address is a bar, beat and tick of a section; where it plays
in the song is worked out here (``Layout``), and nothing is written by song bar.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, NamedTuple

from bandroom.core.inputs import find_name
from bandroom.core.state import KEPT_SILENT
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, FILL, Curve, midi_value, sample
from bandroom.dsl.clip_fields import BENDS, CONTROLLER, KEYED
from bandroom.dsl.compile import Compiled, compile_clip
from bandroom.dsl.parse import TICK_ORDER, Grid, TimeSig, parse_time_sig, shifted, tick_number
from bandroom.errors import BandroomError
from bandroom.jsonutil import same_value, within
from bandroom.midi.numbers import DATA_BYTES, PORTAMENTO_CONTROL

# An address where it is written on the song or a track: the section (by its id as the song keeps it, by its name as the
# tools read and write it) and the bar, beat and tick in it. What is written inside a section gives the last three.
ADDRESS_FIELDS = ("section", "bar", "beat", "tick")
POSITION_FIELDS = ("bar", "beat", "tick")
# The lists of marks a section holds at addresses in it, each with what a mark of it takes.
MARK_FIELDS = {"tempo_map": (*POSITION_FIELDS, "tick_order", "file_track", "bpm", "ramp", "from", "to", "ticks"), "key_changes": (*POSITION_FIELDS, "tick_order", "file_track", "key")}
SECTION_MARKS = tuple(MARK_FIELDS)


class Laid(NamedTuple):
    """Where a value a curve sends comes from (``curve_events``), kept with it: what made it (``POINT`` or ``FILL``), its
    tick from the section's start, and the written point it is or moves from (its index in the curve's written list);
    its order among what the track sends at its tick; and whether the curve reaches it at the section's end
    (``ends``), where it goes before what the next section has at that tick."""

    by: str
    tick: int
    point: int
    tick_order: int = TICK_ORDER
    ends: bool = False


@dataclass(frozen=True)
class Bar:
    """A song bar with the bar of its section it is."""

    number: int
    start: int
    time_sig: TimeSig
    section_bar: int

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
class Section:
    """A section in the song's order: its id and name, the song bars it plays, what the structure keeps of it (``data``)
    and its grid, which goes on past the bars it plays."""

    id: str
    name: str
    rows: tuple[Bar, ...]
    data: dict[str, Any]
    grid: Grid

    @property
    def start_bar(self) -> int:
        return self.rows[0].number

    @property
    def end_bar(self) -> int:
        return self.rows[-1].number

    @property
    def bars(self) -> int:
        return len(self.rows)

    @property
    def start_tick(self) -> int:
        return self.rows[0].start

    @property
    def end_tick(self) -> int:
        return self.rows[-1].end

    @property
    def ticks(self) -> int:
        return self.end_tick - self.start_tick

    @property
    def transpose(self) -> int:
        return self.data.get("transpose", 0)

    def song_tick(self, tick: int) -> int:
        """Where a tick counted from the section's start plays in the song."""
        return shifted(tick, 0, self.start_tick)

    def tick(self, item: dict[str, Any], *, closing: bool = False) -> int | None:
        """Where an address of the section is, in ticks from its start; None when the bars it plays have no such place.
        ``closing``: the section's end is a place too, given as the start of the bar after its last."""
        return place_tick(self.grid, self.bars, item, closing=closing)


def played_events(events: list[tuple[int, Any, bool]], section: Section) -> list[tuple[int, Any]]:
    """What a lane written in a section plays: (song tick, value), in order. ``events``: its values in ticks from the
    section's start, as (tick, value, arrives), in order. Those inside the bars the section plays are played, and at the
    section's end the one the lane moves to there (``arrives``), not one that starts there."""
    out = []
    for tick, value, arrives in events:
        if tick < section.ticks:
            out.append((section.song_tick(tick), value))
        elif tick == section.ticks and arrives:
            out.append((section.end_tick, value))
            break
    return out


def curve_events(curve: Curve, section: Section) -> list[tuple[int, Any, Laid]]:
    """What a curve of a clip sends where its section plays, (song tick, value, laid), in order: each value as MIDI
    carries it (``midi_value``), but a bend's in semitones, as the range it is carried in is the one in force where it
    is sent (``smf``). Every point is sent, several at one tick each in its order; a step filled in between two of them
    only where it differs from the value before, which holds (a bend's, once it is carried). So it is at the section's
    end too: a point the curve moves to there is sent there, and a move that goes on past it sends its value there only
    where that is a new one. A portamento control (``PORTAMENTO_CONTROL``) acts on the next note only, so it sends nothing
    at the end."""
    bends = curve.kind in BENDS
    lasting = not (curve.kind == CONTROLLER and curve.number == PORTAMENTO_CONTROL)
    out: list[tuple[int, Any, Laid]] = []
    before: Any = None
    for one in sample(curve):
        ends = one.tick == section.ticks
        if one.tick > section.ticks or ends and not (one.arrives and lasting):
            break
        value = one.value if bends else midi_value(curve, one.value, DEFAULT_BEND_RANGE)
        if one.by != FILL or value != before:
            out.append((section.song_tick(one.tick), value, Laid(one.by, one.tick, one.point, one.tick_order, ends)))
        before = value
        if ends:
            break
    return out


@dataclass(frozen=True)
class Layout:
    """The song's sections in their order and its bars. ``grids`` and ``section_lengths`` (the bars each plays) are of
    every section the song keeps, by name, and ``names`` gives each one's name by its id, whether it is in the order or
    not."""

    bars: tuple[Bar, ...] = ()
    sections: tuple[Section, ...] = ()
    grids: dict[str, Grid] = field(default_factory=dict)
    section_lengths: dict[str, int] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)

    @property
    def total_bars(self) -> int:
        return len(self.bars)

    @property
    def end(self) -> int:
        return self.bars[-1].end if self.bars else 0

    @cached_property
    def by_name(self) -> dict[str, Section]:
        """The sections the song plays, by name."""
        return {section.name: section for section in self.sections}

    @cached_property
    def patterns(self) -> dict[int, Section]:
        """Playing format 2 sequences, keyed by their file track, in current playing order."""
        return {section.data["pattern"]: section for section in self.sections if "pattern" in section.data}

    def track_start(self, track: dict[str, Any]) -> int:
        pattern = self.patterns.get(track.get("file_track"))
        return pattern.start_tick if pattern is not None else 0

    @cached_property
    def by_id(self) -> dict[str, Section]:
        """The sections the song plays, by id."""
        return {section.id: section for section in self.sections}

    def section(self, given: Any, *, where: str, retained: bool = False) -> str:
        """The name of the section ``given`` names, as the song keeps it; ``retained``: also of one out of the order."""
        names = self.grids if retained else self.by_name
        name = find_name(names, given)
        if name is None:
            hint = f"Sections: {', '.join(sorted(names))}." if names else "The song has no sections yet."
            raise BandroomError("SECTION_MISSING", f"Unknown section {given!r}", where=where, hint=hint)
        return name

    def compile_clip(self, clip: dict[str, Any], *, where: str) -> Compiled:
        section = clip["section"]
        return compile_clip(clip, self.grids[section], self.section_ticks(section), where=where)

    def compile_track(self, track_name: str, clips: dict[str, Any]) -> dict[str, Compiled]:
        """A track's clips compiled, in the sections the song plays."""
        return {
            section: self.compile_clip(entry["clip"], where=clip_label(track_name, section))
            for section, entry in sorted(clips.items())
            if section in self.by_name
        }

    def standing(self, compiled: dict[str, Compiled], *, drums: bool) -> list[Standing]:
        """How the notes and curves of a track's clips stand where they play, in the song's order (``Standing``)."""
        return [Standing(section, compiled[section.name], drums) for section in self.sections if section.name in compiled]

    def plays(self, compiled: dict[str, Compiled], *, drums: bool = False) -> bool:
        """Whether a track's clips (``compiled``) play: a note or a curve's value reaches what plays."""
        return any(here.plays_notes or any(here.plays(curve) for curve, _, _ in here.curves) for here in self.standing(compiled, drums=drums))

    def holds_bar(self, section: str, bar: int) -> bool:
        """Whether the song plays bar ``bar`` of ``section`` (one out of the order plays none)."""
        return section in self.by_name and among(self.section_lengths[section], bar)

    def section_ticks(self, name: str) -> int:
        return self.grids[name].bar_end(self.section_lengths[name])

    @cached_property
    def section_of(self) -> dict[int, Section]:
        """The section each song bar is in, by the bar's number."""
        return {row.number: section for section in self.sections for row in section.rows}

    def crossing(self, from_bar: int, to_bar: int) -> list[tuple[Section, int, int]]:
        """The sections song bars ``from_bar``-``to_bar`` cross, in order, each with the first and last of those bars in
        it, as its own bars."""
        return [
            (section, shifted(max(from_bar, section.start_bar), section.start_bar, 1), shifted(min(to_bar, section.end_bar), section.start_bar, 1))
            for section in self.sections if section.start_bar <= to_bar and section.end_bar >= from_bar
        ]

    @cached_property
    def song_grid(self) -> Grid:
        """The song's bars as one grid, continued past the song's end as its last section's grid goes on."""
        signatures = tuple(bar.time_sig for bar in self.bars)
        if self.sections:
            last = self.sections[-1]
            signatures += last.grid.time_sigs[last.bars:]
        return Grid(signatures)

    def tick(self, bar: int, beat: int = 1, tick: int = 0) -> int:
        """Where a song bar, beat and tick fall in the song."""
        return self.song_grid.tick(bar, beat, tick)

    def position_tick(self, item: dict[str, Any], *, closing: bool = False) -> int | None:
        """The song tick of an address on the song or a track; None when the song has no such place: its section is out
        of the order, or plays no such bar, beat or tick (``Section.tick``)."""
        section = self.by_id.get(item["section"])
        tick = None if section is None else section.tick(item, closing=closing)
        return None if tick is None else section.song_tick(tick)

    def played_tick(self, item: dict[str, Any], *, closing: bool = False) -> int | None:
        """Where an entry placed on the song or a track plays; None when the song has no such place now, or a rebar left
        the entry silent there (``KEPT_SILENT``)."""
        return None if item.get(KEPT_SILENT) else self.position_tick(item, closing=closing)

    def not_played(self, item: dict[str, Any], *, closing: bool = False) -> bool:
        """Whether an entry placed on the song or a track is kept but not played."""
        return self.played_tick(item, closing=closing) is None

    def in_order(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Placed entries in time order, those of one place in the order given; the ones of a section out of the order
        last, by section."""
        places = {section.id: n for n, section in enumerate(self.sections)}
        return sorted(items, key=lambda item: (places.get(item["section"], len(places)), item["section"], position_key(item)))

    def transitions(self) -> frozenset[int]:
        """The song bars that begin a transition: the section before them plays fewer bars than it has written, so what
        meets there was not written side by side and a value may jump."""
        return frozenset(after.start_bar for before, after in zip(self.sections, self.sections[1:]) if written_of(before.data) > before.bars)


# What an address means where it leaves a field out: the bar's start. The one table of these: every reader of an address
# takes them from here, and its stored form leaves each of them out (``stored_address``).
ADDRESS_DEFAULTS = {"beat": 1, "tick": 0}
BAR_START = (ADDRESS_DEFAULTS["beat"], ADDRESS_DEFAULTS["tick"])  # the beat and tick where a bar starts


def beat_and_tick(item: dict[str, Any]) -> tuple[int, int]:
    """The beat and tick of an address, the bar's start (``ADDRESS_DEFAULTS``) where it leaves them out."""
    return item.get("beat", ADDRESS_DEFAULTS["beat"]), tick_number(item.get("tick", ADDRESS_DEFAULTS["tick"]))


def address_tick(grid: Grid, bar: int, item: dict[str, Any]) -> int | None:
    """Where an address's beat and tick fall in bar ``bar`` of ``grid`` (``Grid.tick``), or None when the bar has no
    such beat or tick."""
    beat, tick = beat_and_tick(item)
    return grid.tick(bar, beat, tick) if grid.time_sig(bar).holds(beat, tick) else None


def place_tick(grid: Grid, bars: int, item: dict[str, Any], *, closing: bool = False) -> int | None:
    """Where an address is in a section of ``bars`` bars on ``grid``, in ticks from its start (``Section.tick``)."""
    if closing and is_closing(item, bars):
        return grid.bar_end(bars)
    return address_tick(grid, item["bar"], item) if among(bars, item["bar"]) else None


def mark_tick(grid: Grid, bars: int, mark: dict[str, Any]) -> int | None:
    """Where a tempo or key mark is in a section of ``bars`` bars on ``grid``, as ``place_tick`` gives it. Only a ramp may
    arrive at the section's end, not one that starts there or keeps none of its ramp (``ticks``)."""
    return place_tick(grid, bars, mark, closing=mark.get("ramp", False) is True and "ticks" not in mark)


def is_closing(item: dict[str, Any], bars: int) -> bool:
    """Whether an address is the end of a section of ``bars`` bars: the start of the bar after its last."""
    return item["bar"] == bars + 1 and beat_and_tick(item) == BAR_START


def stored_address(item: dict[str, Any]) -> dict[str, Any]:
    """An address as it is stored, the one normal form: its section where it has one, its bar, and its beat and tick
    only where they are not what leaving them out means (``ADDRESS_DEFAULTS``). Two spellings of one position have one
    stored form."""
    return {field: item[field] for field in ADDRESS_FIELDS if field in item and not _is_default(field, item[field])}


def packed_address(position: tuple[int, int, int]) -> dict[str, Any]:
    """A bar, beat and tick (``POSITION_FIELDS``) as a stored address."""
    return stored_address(dict(zip(POSITION_FIELDS, position)))


def _is_default(field: str, value: Any) -> bool:
    return field in ADDRESS_DEFAULTS and type(value) in (int, float) and value == ADDRESS_DEFAULTS[field]


def entry_identity(item: Any) -> str:
    """What a positioned entry (one with an address) is, by value: the entry with its address in the stored form
    (``stored_address``), then as ``same_value`` gives a value. The one identity of such an entry: a given entry is a
    kept one sent back as read when they are the same by it, and a kept entry is known by it across changes. An entry a
    rebar left silent says so (``KEPT_SILENT``), so it is never taken for one written the same to play."""
    if not isinstance(item, dict):
        return same_value(item)
    return same_value({**{k: v for k, v in item.items() if k not in ADDRESS_FIELDS}, **stored_address(item)})


def section_names_by_id(sections: dict[str, Any]) -> dict[str, str]:
    """Each section's name now, by its id (what holds a section across renames); ``sections`` as the structure keeps them."""
    return {section["id"]: name for name, section in sections.items()}


def named_entry(item: dict[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    """An entry placed on the song or a track as the tools read and write it: its section by name (``names``, by id)."""
    return {**item, "section": names[item["section"]]}


def position_key(item: dict[str, Any]) -> tuple[int, int, int]:
    """The order of addresses in a section: bar, beat, tick."""
    return (item["bar"], *beat_and_tick(item))


def mark_key(item: dict[str, Any]) -> tuple[int, int, int, bool]:
    """The order of a section's tempo and key marks: by address, and at one address a ramp's arrival before a jump."""
    return (*position_key(item), not item.get("ramp", False), item.get("file_track", 0), item.get("tick_order", 0))


def bars_text(first: int, last: int) -> str:
    return f"{first}-{last}" if last > first else str(first)


def clip_label(track: str, section: str) -> str:
    """How a clip is named in errors, answers and lines: ``Piano@Verse``."""
    return f"{track}@{section}"


def bar_labels(tracks: list[str], texts: list[str]) -> list[str]:
    """Labels such as ``Piano@9-16``: each track with each stretch of bars (``bars_text``); the stretches alone when
    there is no track."""
    return [f"{t}@{text}" for t in tracks for text in texts] or [f"@{text}" for text in texts]


def closing_meter(section: dict[str, Any], change: dict[str, Any]) -> bool:
    """An imported signature at the end of the written sequence still sends its declaration there."""
    return "meter_event" in change and change["bar"] == section["bars"] + 1 and section["bars"] == written_of(section)


def signature_schedule(section: dict[str, Any]) -> dict[int, TimeSig]:
    """The bars where a section's time signature is set, with the signature from there: its first signature at bar 1,
    then its changes."""
    return {1: parse_time_sig(section["time_sig"]), **{change["bar"]: parse_time_sig(change["time_sig"]) for change in section.get("time_sig_changes", [])}}


def section_grid(section: dict[str, Any]) -> Grid:
    """A section's bars, each in its time signature: all it has written, and further changes kept past them."""
    schedule = signature_schedule(section)
    current = schedule[1]
    signatures = []
    lengths = dict(section.get("partial_bars", []))
    if stop := section.get("file_stop"):
        lengths[stop[0]] = stop[1]
    for bar in range(1, max(max(schedule), written_of(section)) + 1):
        current = schedule.get(bar, current)
        signatures.append(TimeSig(current.numerator, current.denominator, tick_number(lengths[bar])) if bar in lengths else current)
    return Grid(tuple(signatures))


def written_of(section: dict[str, Any]) -> int:
    """How many bars a section has written; ``bars`` is how many of them play, and the written number is stored only when
    it is larger."""
    return section.get("written_bars", section.get("bars"))


def set_form(section: dict[str, Any], bars: int, written: int) -> None:
    """Store how many bars a section plays and, only when that is more, how many it has written."""
    section.pop("written_bars", None)
    section.update({"bars": bars, **({"written_bars": written} if written > bars else {})})


def among(count: int, number: int) -> bool:
    """Whether the ``number``-th (counted from 1) is among the first ``count``: a bar of a section among those that play
    (or are written), a song bar among the song's, a bar among a chord chart's. One past them is kept, not played. The
    one extent test: the limit is the argument; the comparison is ``within``, as every range check's."""
    return within(number, 1, count)


def beyond_bars(section: dict[str, Any], bar: int) -> bool:
    """Whether bar ``bar`` of a section is past the bars it plays: a list of its time signature changes, tempo or key
    marks or a chord chart written whole replaces what is on the bars it plays and keeps what is past them
    (``rules``)."""
    return not among(section["bars"], bar)


def layout_of(structure: dict[str, Any]) -> Layout:
    kept = structure["sections"]
    grids = {name: section_grid(section) for name, section in kept.items()}
    bars: list[Bar] = []
    sections = []
    for name in structure["order"]:
        grid, start = grids[name], bars[-1].end if bars else 0
        rows = tuple(Bar(shifted(bar, 0, len(bars)), shifted(grid.bar_start(bar), 0, start), grid.time_sig(bar), bar)
                     for bar in range(1, kept[name]["bars"] + 1))
        sections.append(Section(kept[name]["id"], name, rows, kept[name], grid))
        bars.extend(rows)
    return Layout(tuple(bars), tuple(sections), grids, {name: section["bars"] for name, section in kept.items()}, section_names_by_id(kept))


def song_layout(state: dict[str, Any]) -> Layout:
    return layout_of(state["structure"]) if state.get("structure") else Layout()


def transposed_pitch(pitch: int, section: Section, *, drums: bool) -> int | None:
    moved = pitch if drums else pitch + section.transpose
    return moved if moved in DATA_BYTES else None


def curve_in(curve: Curve, section: Section, *, drums: bool) -> tuple[int | None, bool]:
    """What a curve moves where its section plays, and whether the section's transposition takes it out of MIDI: the
    pitch of a curve of one key (key pressure, key bend), transposed; any other curve its own number."""
    if curve.kind not in KEYED:
        return curve.number, False
    pitch = transposed_pitch(curve.number, section, drums=drums)
    return pitch, pitch is None


@dataclass(frozen=True)
class Standing:
    """How each note and curve of a compiled clip stands where its section plays: a note's pitch there (None when the
    transposition takes it out of MIDI), what a curve moves there (``curve_in``), and whether a curve sends anything
    there. Each reader takes what it asks of it."""

    section: Section
    compiled: Compiled
    drums: bool

    @cached_property
    def notes(self) -> tuple[tuple[Any, int | None], ...]:
        return tuple((note, transposed_pitch(note.pitch, self.section, drums=self.drums)) for note in self.compiled.notes)

    @property
    def plays_notes(self) -> bool:
        """Whether a note sounds here: one whose pitch the transposition keeps in MIDI."""
        return any(pitch is not None for _, pitch in self.notes)

    @cached_property
    def curves(self) -> tuple[tuple[Curve, int | None, bool], ...]:
        return tuple((curve, *curve_in(curve, self.section, drums=self.drums)) for curve in self.compiled.curves)

    def sends(self, curve: Curve) -> bool:
        """Whether a curve sends anything here, by the export's own projection (``curve_events``)."""
        return bool(curve_events(curve, self.section))

    def plays(self, curve: Curve) -> bool:
        """Whether a curve sends anything here and what it moves is still MIDI."""
        return self.sends(curve) and not curve_in(curve, self.section, drums=self.drums)[1]
