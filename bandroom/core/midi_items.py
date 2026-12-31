"""The written MIDI items of the song and its instrument tracks, one by one, and how a call names them.

An item is one note, one point of a clip's curve, one entry of a list the song or a track places in the sections, or one
tempo or key mark of a section. It is named by where it is written: its track (none for the song's own), the section, the
list it is in (``in``) and its position there, with what tells it from the others at that place (a note's pitch, what a
curve moves, a port or channel), and where that leaves several alike, which of them it is, counted from 1 in the order
they are stored (``nth``). The reads give each item with its target, and ``patch_midi`` takes the same
(``core.midi_edit``). Without a position a target is a range: every item that plays from a place in it, never one that is
kept but not played (no place for it now, or a key its section's transposition takes out of MIDI: ``silent_parts``), and
only of the lists whose items can say what the target tells them by (``says``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from bandroom.core.inputs import bar_range, require_kind, track_of
from bandroom.core.layout import MARK_FIELDS, POSITION_FIELDS, SECTION_MARKS, Layout, Standing, beat_and_tick, clip_label, is_closing, mark_tick
from bandroom.core.sound_settings import shown_entry
from bandroom.core.state import KEPT_SILENT, PLACED_ROUTES, SONG_PLACED, SONG_TAKES, TRACK_PLACED, TRACK_TAKES, is_drums, track_names_by_id
from bandroom.dsl.automation import controller_number
from bandroom.dsl.clip_fields import CURVE_FIELDS, CURVES, CUT_FIELDS, FINE, PARAMETER, ROUTE_FIELDS
from bandroom.dsl.compile import clip_positions, curve_at, part_at
from bandroom.dsl.compile_notes import NOTE_FIELDS, Place
from bandroom.dsl.parse import Grid, format_position, parse_pitch, parse_position, position_numbers, position_ticks
from bandroom.errors import BandroomError, NotPlayedError, require, require_whole
from bandroom.export.exclusive_entries import SONG_ENTRIES, TRACK_ENTRIES
from bandroom.export.tempo import ramps
from bandroom.jsonutil import same_value

NOTES = "notes"
CLIP_ITEMS = (NOTES, *CURVE_FIELDS)
TRACK_ITEMS = (*CLIP_ITEMS, *TRACK_PLACED)
SONG_ITEMS = (*SONG_PLACED, *SECTION_MARKS)
# What a target says beside what it is told apart by.
_WHERE = ("track", "section", "in", "position", "nth", "bars", "from", "to")
_TOLD = 6  # how many of the items a target could mean the refusal lists


@dataclass(frozen=True)
class Item:
    """A written item: whose it is (None: the song's own), its section's name, the list it is in, its place there (a clip's
    ``Place``; an entry's or mark's index), its bar, beat and tick as written, the song tick it plays from (None: kept, not
    played), and what it holds beside its place, as the reads give it: a note's fields; a point's value, shape and
    order with what its curve moves and says for all its points (its port and channel, its shape where the point gives
    none, ``fine``); an entry's or mark's own fields."""

    holder: str | None
    section: str
    field: str
    place: Place
    position: tuple[int, int, int]
    tick: int | None
    holds: dict[str, Any]
    arrives: bool = False  # whether it is a ramp's arrival at its section's end, which the section's last bar has
    kept: bool = False  # whether that arrival is all of it that plays: the cut ramp that goes on from there is kept

    @property
    def at(self) -> str:
        return ":".join(map(str, self.position))

    @property
    def reach(self) -> int | None:
        """The song tick a range has it by."""
        return self.tick - 1 if self.arrives and self.tick is not None else self.tick

    def in_range(self, start: int, end: int) -> bool:
        return self.reach is not None and start <= self.reach < end

    @property
    def order(self) -> tuple[int, int, bool]:
        """Where it comes among the items of its list that play: by tick, then by its order there, a ramp's arrival before a
        jump."""
        return self.tick or 0, self.holds.get("tick_order") or 0, not self.holds.get("ramp", False)


def written_items(state: dict[str, Any], layout: Layout, holder: str | None) -> list[Item]:
    """Every item of the song (None) or of an instrument track, list by list, those of a list in the order it is stored."""
    names = track_names_by_id(state)
    held, fields = (state["song"] or {}, SONG_PLACED) if holder is None else (state["tracks"][holder], TRACK_PLACED)
    out = [] if holder is None else _clip_items(state, layout, holder)
    for field in fields:
        for n, entry in enumerate(held.get(field, [])):
            shown = shown_entry(entry, names, layout.names)
            out.append(Item(holder, shown["section"], field, Place(field, n), _address(entry), layout.played_tick(entry, closing=field == "file_events"), _beside(shown)))
    return out if holder is not None else [*out, *written_marks(state, layout)]


def _address(entry: dict[str, Any]) -> tuple[int, int, int]:
    return entry["bar"], *beat_and_tick(entry)


def _beside(entry: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in entry.items() if name not in ("section", *POSITION_FIELDS)}


def _clip_items(state: dict[str, Any], layout: Layout, track: str) -> list[Item]:
    out = []
    drums = is_drums(state, state["tracks"][track]["instrument"])
    for section, entry in sorted(state["clips"].get(track, {}).items()):
        clip, here = entry["clip"], layout.by_name.get(section)
        silent = silent_parts(Standing(here, layout.compile_clip(clip, where=clip_label(track, section)), drums)) if here is not None else set()
        for place, position in clip_positions(clip):
            plays = here is not None and not {place, place._replace(point=None)} & silent
            tick = here.song_tick(position_ticks(position, here.grid)) if plays else None  # type: ignore[union-attr]
            out.append(Item(track, section, place.field, place, position_numbers(position), tick, _part(clip, place)))  # type: ignore[arg-type]
    return out


def silent_parts(standing: Standing) -> set[Place]:
    """What a clip keeps without playing it where its section plays: the notes and points the section has no place for, and
    the notes and whole curves of keys its transposition takes out of MIDI."""
    return {*(place for place, _ in standing.compiled.not_played),
            *(Place(NOTES, note.index) for note, pitch in standing.notes if pitch is None),
            *(curve.place for curve, _, outside in standing.curves if outside and curve.place is not None)}


def _part(clip: dict[str, Any], place: Place) -> dict[str, Any]:
    """What a note or point of a clip holds beside its position; a point, with what its curve says for all of its points."""
    part = part_at(clip, place)
    if place.field == NOTES:
        return {name: value for name, value in part.items() if name != "position"}
    own = part if isinstance(part, dict) else dict(zip(("position", "value", "shape", "tick_order"), part))
    return {name: value for holds in (curve_at(clip, place), own) for name, value in holds.items() if name not in ("points", "position") and value is not None}


def written_marks(state: dict[str, Any], layout: Layout) -> list[Item]:
    out = []
    for section, data in sorted((state.get("structure") or {}).get("sections", {}).items()):
        here = layout.by_name.get(section)
        for field in SECTION_MARKS:
            for n, mark in enumerate(data.get(field, [])):
                tick = None if here is None else mark_tick(here.grid, here.bars, mark)
                kept = here is not None and tick is None and ramps(mark) and is_closing(mark, here.bars)
                if kept:
                    tick = here.ticks  # type: ignore[union-attr]
                out.append(Item(None, section, field, Place(field, n), _address(mark), None if tick is None else here.song_tick(tick),  # type: ignore[union-attr]
                                _beside(mark), arrives=here is not None and tick == here.ticks, kept=kept))
    return out


# --- naming an item ---------------------------------------------------------------------------------------------------


def _told_by(field: str) -> tuple[str, ...]:
    """What tells items at one place apart in the target the reads give: a note's pitch and a curve's own key, with the
    port and channel either names. Entries and marks go by their order (``nth``)."""
    if field == NOTES:
        return ("pitch", *ROUTE_FIELDS)
    return curve_names(field) if field in CURVES else ()


def curve_names(field: str) -> tuple[str, ...]:
    """What says which curve of a clip's ``field`` one is: what it moves, and the port and channel it names."""
    key = CURVES[field].key
    return ((key,) if key is not None else ()) + ROUTE_FIELDS


def says(state: dict[str, Any], holder: str | None, field: str) -> tuple[str, ...]:
    """Everything an item of a list of the song's (None) or of this track's may say beside its place, by name, as the write
    that gives the list whole takes it: what a target may tell items by, and a change give."""
    if field == NOTES:
        return tuple(name for name in NOTE_FIELDS if name != "position")
    if field in CURVES:
        return (*curve_names(field), "value", *(name for name in CUT_FIELDS if name != "position"), *((FINE,) if CURVES[field].kind == PARAMETER else ()))
    if field in SECTION_MARKS:
        return tuple(name for name in MARK_FIELDS[field] if name not in POSITION_FIELDS)
    if field == "system_exclusive":
        takes = SONG_ENTRIES if holder is None else tuple(kind for kind in TRACK_ENTRIES if kind != "drum_keys" or is_drums(state, state["tracks"][holder]["instrument"]))
    else:
        takes = (SONG_TAKES if holder is None else TRACK_TAKES)[field]
    routes = tuple(route for route in PLACED_ROUTES.get(field, ()) if holder is not None or route != "channel")  # what goes to a channel is a track's
    return (*takes, *routes, "tick_order", KEPT_SILENT)


def _tick_on(grid: Grid, position: str) -> int | None:
    try:
        return parse_position(position, grid)
    except NotPlayedError:
        return None


def _same_place(grid: Grid, one: tuple[int, int, int], other: tuple[int, int, int]) -> bool:
    """Whether two written positions are one place: written alike, or one tick of the section's bars as they are."""
    if one == other:
        return True
    ticks = [_tick_on(grid, ":".join(map(str, position))) for position in (one, other)]
    return ticks[0] is not None and ticks[0] == ticks[1]


def _as(item: Item, names: dict[str, Any]) -> bool:
    return _holds(item.field, item.holds, names)


def is_curve(field: str, curve: dict[str, Any], names: dict[str, Any]) -> bool:
    """Whether a clip's curve is one of ``names``: what it moves, and the port and channel it names."""
    return _holds(field, curve, names)


def _holds(field: str, holds: dict[str, Any], names: dict[str, Any]) -> bool:
    """Whether what an item or a curve of ``field`` holds is as ``names`` gives it: a pitch and a named controller in any
    spelling, null for what it does not have."""
    for name, given in names.items():
        held = holds.get(name)
        if given is None or held is None:
            if given is not held:
                return False
        elif name == "pitch":
            if parse_pitch(given) != parse_pitch(held):
                return False
        elif name == "controller" and field in CURVES:
            if controller_number(given, where=name) != controller_number(held, where=name):
                return False
        elif same_value(given) != same_value(held):
            return False
    return True


def targets(layout: Layout, items: Iterable[Item]) -> dict[tuple[str, Place], dict[str, Any]]:
    """The target of each item of one holder, by its section and its place there (``Place``), ready for ``patch_midi``;
    ``items`` is all of them, as ``nth`` counts over every one a target could mean."""
    peers: dict[tuple[Any, ...], list[Item]] = {}
    for item in items:
        tick = _tick_on(layout.grids[item.section], item.at)
        peers.setdefault((item.section, item.field, item.position if tick is None else tick), []).append(item)
    out = {}
    for alike in peers.values():
        for item in alike:
            named = {name: item.holds[name] for name in _told_by(item.field) if name in item.holds}
            meant = [other for other in alike if _as(other, named)]
            out[item.section, item.place] = {
                **({"track": item.holder} if item.holder is not None else {}), "section": item.section, "in": item.field, "position": item.at, **named,
                **({"nth": meant.index(item) + 1} if len(meant) > 1 else {})}
    return out


# --- what a target names ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Named:
    """What a target names: whose items, which, and for a range its song ticks, ``start`` up to ``end`` (None for one
    item), the lists it is of, and what its items are told by."""

    holder: str | None
    items: list[Item]
    start: int | None = None
    end: int | None = None
    fields: tuple[str, ...] = ()
    told_by: dict[str, Any] | None = None

    @property
    def ranged(self) -> bool:
        return self.start is not None


ItemsOf = Callable[[str | None], list[Item]]  # the items of each holder of one state (``written_items``), read once


def named(state: dict[str, Any], layout: Layout, items_of: ItemsOf, given: Any, *, where: str) -> Named:
    """What a target names, on the song as it is: one item, or every item of a range that plays. A range with nothing in
    it is given as it is; its caller says what that means."""
    example = '{"track": "Piano", "section": "A", "in": "notes", "position": "2:1:0", "pitch": "C4"}'
    require(isinstance(given, dict), "BAD_TARGET", "A target must be an object", where=where, hint=f"For example {example}, or a range: {{\"track\": \"Piano\", \"bars\": \"9-12\"}}.")
    holder = None
    if given.get("track") is not None:
        holder, track = track_of(state, given["track"], where=f"{where}.track")
        require_kind(holder, track, vocal=False, doing="has MIDI items", where=f"{where}.track")
    takes = SONG_ITEMS if holder is None else TRACK_ITEMS
    fields = _fields(given.get("in"), takes, holder, where=f"{where}.in")
    told_by = {name: value for name, value in given.items() if name not in _WHERE}
    fields = _telling({field: says(state, holder, field) for field in fields}, told_by, where=where)
    if given.get("position") is not None:
        return _one(layout, items_of, given, holder, fields, told_by, where=where)
    require(given.get("nth") is None, "BAD_TARGET", "nth picks among the items at one position", where=f"{where}.nth", hint="Give the position with it.")
    start, end = _range(layout, given, where=where)
    items = [item for item in items_of(holder) if item.field in fields and item.in_range(start, end) and _as(item, told_by)]
    return Named(holder, items, start, end, fields, told_by)


def _fields(given: Any, takes: tuple[str, ...], holder: str | None, *, where: str) -> tuple[str, ...]:
    if given is None:
        return takes
    listed = given if isinstance(given, list) else [given]
    unknown = [name for name in listed if not (isinstance(name, str) and name in takes)]
    require(bool(listed) and not unknown, "BAD_TARGET", f"{'The song' if holder is None else holder} has no list {unknown[0] if unknown else ''!r} of MIDI items", where=where,
            hint=f"{'Without track: the song' if holder is None else 'A track'} has {', '.join(takes)}.")
    return tuple(name for name in takes if name in listed)


def _telling(fields: dict[str, tuple[str, ...]], told_by: dict[str, Any], *, where: str) -> tuple[str, ...]:
    """The lists (each with what its items may say: ``says``) whose items can say everything a target tells its items by,
    null or not: a name none of them knows, or no one list has with the others, is refused, so it never widens what the
    target names."""
    telling = tuple(field for field, takes in fields.items() if set(told_by) <= set(takes))
    if not telling:
        unknown = next((name for name in told_by if all(name not in takes for takes in fields.values())), None)
        raise BandroomError("BAD_TARGET", f"No item of {', '.join(fields)} says {unknown!r}" if unknown is not None else f"No list has items that say all of {', '.join(told_by)}",
                            where=f"{where}.{unknown}" if unknown is not None else where,
                            hint="Nothing was written. Tell items by what they hold: " + "; ".join(f"{field}: {', '.join(takes)}" for field, takes in list(fields.items())[:_TOLD]) + ".")
    return telling


def _range(layout: Layout, given: dict[str, Any], *, where: str) -> tuple[int, int]:
    """The song ticks a range covers: song bars, or a section that plays, whole or ``from`` up to ``to`` in it."""
    if given.get("bars") is not None:
        both = next((name for name in ("section", "from", "to") if given.get(name) is not None), None)
        require(both is None, "BAD_TARGET", "bars are the song's; a section's range takes from and to", where=f"{where}.{both}", hint="Give bars alone, or section with from and to.")
        first, last = bar_range(given["bars"], layout.total_bars, where=f"{where}.bars")
        return layout.bars[first - 1].start, layout.bars[last - 1].end
    require(given.get("section") is not None, "BAD_TARGET", "A target needs a position in a section, or a range", where=where,
            hint="One item: section, in and position. A range: bars ('9-12', of the song), or section with from and to (from up to to), either left out for the section's start and end.")
    section = layout.by_name[layout.section(given["section"], where=f"{where}.section")]
    ends = [0, section.ticks]
    for i, name in enumerate(("from", "to")):
        if given.get(name) is not None:
            ends[i] = parse_position(given[name], section.grid, where=f"{where}.{name}")
    require(ends[0] < ends[1] <= section.ticks, "BAD_TARGET", f"from must be before to, inside {section.name}", where=f"{where}.from" if given.get("from") is not None else f"{where}.to",
            hint=f"to is where the range ends and is not in it: {format_position(section.ticks, section.grid)} is the end of {section.name}.")
    return section.song_tick(ends[0]), section.song_tick(ends[1])


def _one(layout: Layout, items_of: ItemsOf, given: dict[str, Any], holder: str | None, fields: tuple[str, ...], told_by: dict[str, Any], *, where: str) -> Named:
    require(isinstance(given.get("in"), str), "BAD_TARGET", "One item is named with the list it is in", where=f"{where}.in", hint=f"in is one of: {', '.join(fields)}.")
    mixed = next((name for name in ("bars", "from", "to") if given.get(name) is not None), None)
    require(mixed is None, "BAD_TARGET", "A position names one item; bars, from and to are a range's", where=f"{where}.{mixed}")
    name = layout.section(given.get("section"), where=f"{where}.section", retained=True)
    position = position_numbers(given["position"])
    if position is None:
        raise BandroomError("BAD_POSITION", f"Invalid position {given['position']!r}", where=f"{where}.position", hint="Use bar:beat:tick counted from 1 in the section, for example 5:3:240.")
    there = [item for item in items_of(holder) if item.section == name and item.field == fields[0] and _same_place(layout.grids[name], item.position, position)]
    found = [item for item in there if _as(item, told_by)]
    if given.get("nth") is not None:
        require_whole(given["nth"], 1, None, "BAD_TARGET", "nth", where=f"{where}.nth")
        found = found[given["nth"] - 1 : given["nth"]]
    if len(found) == 1:
        return Named(holder, found, fields=fields)
    whose = f"{f'{holder}.' if holder is not None else ''}{fields[0]} at {given['position']} of {name}"
    shown = found or there
    affected = [{"nth": n, **item.holds} for n, item in enumerate(shown[:_TOLD], 1)] or None
    if found:
        raise BandroomError("AMBIGUOUS_TARGET", f"{len(found)} items are {whose} by this target", where=where, affected=affected,
                            hint="Nothing was written. Say more of what the one you mean holds, or which it is by nth (as listed, in the order they are stored).")
    raise BandroomError("ITEM_MISSING", f"No item is {whose}" + (" as this target says it" if there else ""), where=where, affected=affected,
                        hint="Nothing was written. get_state(detail='performed', bars, track) gives every written item of those bars with its target" + ("; what is at that place is listed." if there else "."))
