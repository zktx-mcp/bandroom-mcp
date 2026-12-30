"""The rule of a partial MIDI edit: changing, deleting and copying written items, one by one or a range of them.

Every target of a call is found on the song as it is before the call (``core.midi_items``), so no edit moves what another
one names, and no item is changed or deleted twice. Then each clip, list and section mark list an edit reaches is made
once, checked as the write that gives it whole checks it, and recorded as it is from then on; one that comes out as it was
is not recorded, and an item given what it has is no change. What no edit names stays as it is stored: other items, and the
fields of a changed item the edit does not give. What a curve sends is its points' together: a point changed or deleted
changes the moves beside it, and a parameter's curve sends the data entry LSB with every value once one of them has a
fraction (``dsl.automation``), and goes on doing so when that one is changed or deleted (``FINE``).

A deletion takes written items only. A move between points outside a range runs through it before and after, and the answer
names it (``passing``). A copy of a range takes what is written from a place in it. A note keeps its whole length. A curve's
or a tempo's move that an edge of the range or of a section cuts keeps its own shape inside, as in a copied section
(``core.copies``), and a tempo's never reaches back before the copy (``_opened``); a value set before the range is no part of
it. Every tempo mark of the range is a mark of the copy once, wherever the sections it lands in meet
(``export.tempo.tempo_between``). All of it lands in the song or none does. What is at the destination stays:
a copied point joins the curve there of the same thing on the same port and channel, whose moves then run through it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cache
from typing import Any, TypeVar

from bandroom.core.copies import points_between
from bandroom.core.fields import require_role
from bandroom.core.inputs import require_kind, require_owner, track_of
from bandroom.core.layout import ADDRESS_FIELDS, SECTION_MARKS, Layout, Section, Standing, clip_label, mark_key, mark_tick, packed_address, section_grid, song_layout
from bandroom.core.midi_items import CLIP_ITEMS, NOTES, Item, Named, curve_names, is_curve, named, says, silent_parts, written_items, written_marks
from bandroom.core.sound_settings import laid_over, shown_entry
from bandroom.core.state import KEPT_SILENT, hold, is_drums, track_names_by_id
from bandroom.core.structure import MARK_CODES, ONE_MARK_HINT, compiled_clip, mark_says, marks_written
from bandroom.core.tool_input import refuse_unknown
from bandroom.dsl.automation import Curve, curve_identity, curve_name, cut_moves, named_route
from bandroom.dsl.clip_fields import CURVES, CUT_FIELDS, FINE, Route, clip_curves, point_at, point_values
from bandroom.dsl.compile import curve_at, join_points, part_at
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import format_position, parse_position, position_numbers
from bandroom.errors import BandroomError, NotPlayedError, require
from bandroom.export.tempo import arrival_alone, ramps, section_marks, tempo_before, tempo_between, tempo_moves, tempo_points

T = TypeVar("T")

EDITS = ("change", "delete", "copy")
_TAKES = {"change": ("change", "set"), "delete": ("delete",), "copy": ("copy", "to")}
_EXAMPLE = ('{"change": {"track": "Piano", "section": "A", "in": "notes", "position": "2:1:0", "pitch": "C4"}, "set": {"velocity": 72}}, {"delete": {...}}, '
            'or {"copy": {"track": "Piano", "bars": "1-2"}, "to": {"section": "B", "position": "1:1:0"}}')

# Checks one entry of a list of the song (None) or of a track, as it is read and at a place the song plays, and gives it as
# it is stored: the check of the write that gives the list whole (``rules``).
CheckEntry = Callable[[str | None, str, dict[str, Any]], dict[str, Any]]


@dataclass
class _Edit:
    """What a call does to one clip, list or mark list: the items changed, each by its place, with the fields given (None:
    deleted) and where the call says so; and what comes in, with where: a clip's notes, its points (the field, the curve
    they were on and themselves), or entries and marks as read."""

    changes: dict[Place, tuple[dict[str, Any] | None, str]] = field(default_factory=dict)
    notes: list[tuple[dict[str, Any], str]] = field(default_factory=list)
    points: list[tuple[str, dict[str, Any], list[Any], str]] = field(default_factory=list)
    entries: list[tuple[dict[str, Any], str]] = field(default_factory=list)


_CurveKey = tuple[str, str, str, int | None, Route]  # track, section and curve_identity


def _label(state: dict[str, Any], key: _CurveKey) -> str:
    track, section, field, number, route = key
    drums = is_drums(state, state["tracks"][track]["instrument"])
    return f"{clip_label(track, section)} {curve_name(CURVES[field].kind, number, drums=drums)}{named_route(route)}"


class _Call:
    """What a call does, clip by clip (a track and a section), list by list (whose, and the list) and mark list by mark
    list (a section and the list); how many items it changes (one that comes out other than it was), deletes and copies; and
    the curves its copies join, by identity, each with whether all its points send more from then on (``FINE``)."""

    def __init__(self) -> None:
        self.clips: dict[tuple[str, str], _Edit] = {}
        self.lists: dict[tuple[str | None, str], _Edit] = {}
        self.marks: dict[tuple[str, str], _Edit] = {}
        self.changed = self.deleted = self.copied = 0
        self.joined: dict[_CurveKey, bool] = {}

    def of(self, holder: str | None, section: str, field_name: str) -> _Edit:
        if field_name in CLIP_ITEMS:
            return self.clips.setdefault((holder, section), _Edit())  # type: ignore[arg-type]
        if field_name in SECTION_MARKS:
            return self.marks.setdefault((section, field_name), _Edit())
        return self.lists.setdefault((holder, field_name), _Edit())


def midi_patched(state: dict[str, Any], author: str, edits: Any, checked: CheckEntry) -> tuple[str, dict[str, Any], list[Named]]:
    """What a partial edit changed, and what is recorded of it: every clip, list and mark list that is another from then
    on, whole, how many items it changed, deleted and copied, the curves its copies joined, and the ranges to check
    for moves that run through them after the call."""
    require(isinstance(edits, list) and bool(edits), "BAD_PAYLOAD", "'edits' must be a non-empty list", where="edits", hint=f"Each edit is one of: {_EXAMPLE}.")
    layout = song_layout(state)
    require(layout.total_bars > 0, "NO_STRUCTURE", "The song has no sections yet, so nothing is written in it", hint="Nothing was written. set_structure writes the song's sections.")
    items_of = cache(lambda holder: written_items(state, layout, holder))
    call = _Call()
    deleted: list[Named] = []
    asked = False  # whether an edit asks for a change
    for i, edit in enumerate(edits):
        where = f"edits[{i}]"
        kinds = [kind for kind in EDITS if isinstance(edit, dict) and kind in edit]
        require(len(kinds) == 1, "BAD_PAYLOAD", f"Each edit does one of: {', '.join(EDITS)}", where=where, hint=f"For example {_EXAMPLE}.")
        kind = kinds[0]
        refuse_unknown(edit, _TAKES[kind], "BAD_PAYLOAD", f"fields of a {kind}", where=where, hint=f"A {kind} takes {' and '.join(_TAKES[kind])}.")
        found = named(state, layout, items_of, edit[kind], where=f"{where}.{kind}")
        if kind == "copy":
            _copy(state, layout, call, found, edit.get("to"), where=where)
            continue
        if not found.items:
            through = passing(state, [found])
            raise BandroomError("ITEM_MISSING", "Nothing plays from a place in that range by this target", where=f"{where}.{kind}",
                                hint="Nothing was written. A range reaches only written items that play; an item kept but not played is named by its position." + (
                                    f" Moves between points outside the range run through it ({'; '.join(through)}): change those points, or write one here (write_clips; tempo_map in set_structure)." if through else ""))
        given = _given(state, edit.get("set"), found, where=f"{where}.set") if kind == "change" else None
        for item in found.items:
            changes = call.of(item.holder, item.section, item.field).changes
            require(item.place not in changes, "BAD_PAYLOAD", f"{item.field} at {item.at} of {item.section} is named by two edits", where=where,
                    hint="Nothing was written. Every target is found on the song before the call: give one item all its changes in one edit.")
            # a range deletes what plays: of a mark whose arrival alone does, the arrival, and the rest is kept as it was
            changes[item.place] = ({"ramp": None} if kind == "delete" and found.ranged and item.kept else given, where)
        if kind == "change":
            asked = True
        else:
            call.deleted += sum(not (found.ranged and item.kept) for item in found.items)
            if found.ranged:
                deleted.append(found)
    _permitted(state, author, call)

    clips: dict[str, dict[str, Any]] = {}
    for (track, section), edit_ in sorted(call.clips.items()):
        if (made := _clip(state, layout, track, section, edit_, call)) is not None:
            clips.setdefault(track, {})[section] = made
    positions: dict[str | None, dict[str, Any]] = {}
    for (holder, name), edit_ in sorted(call.lists.items(), key=lambda row: (row[0][0] or "", row[0][1])):
        stored = (state["song"] if holder is None else state["tracks"][holder]).get(name, [])
        if (made := _list(state, layout, holder, name, stored, edit_, checked, call)) != stored:
            positions.setdefault(holder, {})[name] = made
    marks: dict[str, dict[str, Any]] = {}
    for (section, name), edit_ in sorted(call.marks.items()):
        held = state["structure"]["sections"][section]
        if (made := _marks(held, section, name, edit_, call)) != held.get(name, []):
            marks.setdefault(section, {})[name] = made

    out: dict[str, Any] = {name: count for name, count in (("changed", call.changed), ("deleted", call.deleted), ("copied", call.copied)) if count or name == "changed" and asked}
    song = ["song_info"] if marks or None in positions else []
    tracks = {*clips, *(holder for holder in positions if holder is not None)}
    hold(out, "clips", clips)
    hold(out, "song_positions", positions.pop(None, None))
    hold(out, "track_positions", positions)
    hold(out, "marks", marks)
    hold(out, "joined", [_label(state, key) + (": every point of it sends its LSB now" if more else "") for key, more in call.joined.items()])
    return ", ".join([*song, *sorted(tracks)]), out, deleted


def _given(state: dict[str, Any], given: Any, found: Named, *, where: str) -> dict[str, Any]:
    """The fields a change gives, null for one it takes away, each one that every item it names may say."""
    require(isinstance(given, dict) and bool(given), "BAD_PAYLOAD", "A change needs 'set': the fields to give, null to take one away", where=where, hint='For example "set": {"velocity": 72, "lyric": null}.')
    address = next((name for name in ("track", "in", *ADDRESS_FIELDS) if name in given), None)
    require(address is None, "BAD_PAYLOAD", f"'set' takes no {address}: an item moves by its position in its section", where=f"{where}.{address}",
            hint="position is bar:beat:tick. To put an item elsewhere, copy it there and delete it here, in one call.")
    require("position" not in given or not found.ranged, "BAD_PAYLOAD", "A range's items have places of their own", where=f"{where}.position", hint="To move a range, copy it and delete it in one call.")
    require("position" not in given or position_numbers(given["position"]) is not None, "BAD_POSITION", f"Invalid position {given.get('position')!r}", where=f"{where}.position",
            hint="Use bar:beat:tick counted from 1 in the section, for example 5:3:240.")
    require(given.get(KEPT_SILENT) is None, "BAD_PAYLOAD", f"{KEPT_SILENT} is a rebar's to say", where=f"{where}.{KEPT_SILENT}", hint="null lets the entry play at its place again.")
    for name in dict.fromkeys(item.field for item in found.items):
        takes = [one for one in says(state, found.holder, name) if one != FINE]  # a curve's, not a point's
        refuse_unknown(given, ("position", *takes), "BAD_PAYLOAD", f"fields of an item of {name}", where=where,
                       hint=f"Nothing was written. An item of {name} takes position, {', '.join(takes)}. 'in' of the target names the lists a range is of.")
    return given


def _permitted(state: dict[str, Any], author: str, call: _Call) -> None:
    """Each thing the call writes, by the rule of the write that gives it whole: clips, their track's owner; a track's
    lists, the person or the main agent on a track it owns; the song's own, the person or the main agent. What a copy
    only reads needs none."""
    for track in sorted({track for track, _ in call.clips}):
        require_owner(author, track, state["tracks"][track], person_may=False)
    for track in sorted({holder for holder, _ in call.lists if holder is not None}):
        require_role(state, author, ("human",), "change tracks")
        require_owner(author, track, state["tracks"][track], person_may=True)
    if call.marks or any(holder is None for holder, _ in call.lists):
        require_role(state, author, ("human",), "change the song's own MIDI")


def _said_at(where: str, check: Callable[[], T]) -> T:
    """What the check of one item gives; its refusal is told at the edit that gives the item."""
    try:
        return check()
    except BandroomError as exc:
        inside = (exc.where or "").partition("]")[2]
        raise BandroomError(exc.code, exc.message, where=f"{where}{inside}", hint=exc.hint, affected=exc.affected) from exc


def _merged(held: dict[str, Any], given: dict[str, Any]) -> dict[str, Any]:
    """An item's fields with those given laid over them; null takes one away."""
    return {name: value for name, value in {**held, **given}.items() if name not in given or value is not None}


# --- a clip -----------------------------------------------------------------------------------------------------------


def _clip(state: dict[str, Any], layout: Layout, track: str, section: str, edit: _Edit, call: _Call) -> dict[str, Any] | None:
    """A clip with an edit made in it, as the song keeps one; None where it comes out as it was."""
    entry = state["clips"].get(track, {}).get(section)
    clip = entry["clip"] if entry is not None else {"section": section, "kind": "notes", "notes": []}
    where = clip_label(track, section)
    placed: dict[Place, str] = {}  # what got a place by the call, and by which edit: it must be one the section plays

    def change(place: Place) -> tuple[bool, dict[str, Any] | None, str]:
        found = edit.changes.get(place)
        return (True, *found) if found is not None else (False, None, "")

    notes: list[dict[str, Any]] = []
    for n, note in enumerate(clip["notes"]):
        named_, given, by = change(Place(NOTES, n))
        if named_ and given is None:
            continue
        new = note if given is None else _merged(note, given)
        if new != note:
            call.changed += 1
            if "position" in given:  # type: ignore[operator]
                placed[Place(NOTES, len(notes))] = by
        notes.append(new)
    for note, by in edit.notes:
        placed[Place(NOTES, len(notes))] = by
        notes.append(note)
    out = {**clip, "notes": notes}

    fine = _fine_curves(layout, clip, where)
    joining: list[tuple[str, dict[str, Any], list[Any], str, bool]] = []
    for name in CURVES:
        if not clip.get(name):
            continue
        curves = []
        for i, curve in clip_curves(clip, name):
            points: list[Any] = []
            others = fraction = False  # whether points no edit names stay, and whether a value an edit took away or changed had a fraction
            for n, point in enumerate(curve["points"]):
                named_, given, by = change(Place(name, i, n))
                if not named_:
                    others = True
                    points.append(point)
                    continue
                new, onto = (None, None) if given is None else _point(name, curve, point, given, where=f"{by}.set")
                if new == point and onto is None:
                    points.append(point)
                    continue
                if given is None or onto is not None or not given.keys().isdisjoint(("value", "from", "to", "ticks")):
                    fraction = fraction or any(value != int(value) for value in point_values(point))
                if given is None:
                    continue
                call.changed += 1
                if onto is not None:
                    joining.append((name, _fine_kept(onto, Place(name, i) in fine), [new], by, "position" in given))
                    continue
                if "position" in given:
                    placed[Place(name, len(curves), len(points))] = by
                points.append(new)
            if points:
                curves.append(_fine_kept({**curve, "points": points}, others and fraction and Place(name, i) in fine))
        if curves:
            out[name] = curves
        else:
            out.pop(name)
    there = {name: len(out.get(name) or []) for name in CURVES}  # the curves the clip had, before those the call brings
    stood = _fine_curves(layout, out, where) if joining or edit.points else set()
    for name, source, points, by, moved in [*joining, *((*given, True) for given in edit.points)]:
        at = join_points(out, name, source, points, where=by)
        curve = out[name][at] = _fine_kept(out[name][at], bool(source.get(FINE)))
        if at < there[name]:
            joined = (track, section, *curve_identity(name, curve, where=by))
            call.joined[joined] = call.joined.get(joined, False) or bool(source.get(FINE)) and Place(name, at) not in stood
        if moved:
            placed.update({Place(name, at, n): by for n in range(len(curve["points"]) - len(points), len(curve["points"]))})
    if entry is not None and out == clip:
        return None
    kept = compiled_clip(layout, out, where=where)
    for place, error in layout.compile_clip(out, where=where).not_played:
        if place in placed:
            raise BandroomError(error.code, error.message, where=placed[place], hint=f"Nothing was written. {error.hint}")
    return kept


def _fine_curves(layout: Layout, clip: dict[str, Any], where: str) -> set[Place]:
    """The curves of a clip that send the data entry LSB with every value: said so, or by a fraction in one of them."""
    return {curve.place for curve in layout.compile_clip(clip, where=where).curves if curve.fine and curve.place is not None}


def _fine_kept(curve: dict[str, Any], fine: bool) -> dict[str, Any]:
    """A curve that says it is ``FINE`` where it is, whatever values are left in it."""
    return {**curve, FINE: True} if fine and not curve.get(FINE) else curve


def _point(name: str, curve: dict[str, Any], point: Any, given: dict[str, Any], *, where: str) -> tuple[Any, dict[str, Any] | None]:
    """A curve's point with the fields given laid over its own, and, where they name another curve (what it moves, or its
    port or channel), that curve without points."""
    names = curve_names(name)
    own = dict(point) if isinstance(point, dict) else dict(zip(("position", "value", "shape", "tick_order"), point))
    new = _merged(own, {field_name: value for field_name, value in given.items() if field_name not in names})
    cut = any(field_name in new for field_name in ("from", "to", "ticks"))
    refuse_unknown(new, CUT_FIELDS if cut else ("position", "value", "shape", "tick_order"), "BAD_PAYLOAD", "fields of a point", where=where,
                   hint=f"A point takes position, value, shape and tick_order, and {', '.join(names)} to put it on another curve; a cut move takes from, to and ticks in place of value.")
    require(cut or "value" in new, "BAD_PAYLOAD", "A point needs its value", where=f"{where}.value")
    written: Any = new
    if not cut:
        written = [new["position"], new["value"]]
        if "shape" in new or "tick_order" in new:
            written.append(new.get("shape"))
        if "tick_order" in new:
            written.append(new["tick_order"])
    if not any(field_name in given for field_name in names):
        return written, None
    onto = _merged({field_name: value for field_name, value in curve.items() if field_name != "points"}, {field_name: given[field_name] for field_name in names if field_name in given})
    same = curve_identity(name, onto, where=where) == curve_identity(name, curve, where=where)
    return written, None if same else onto


# --- the lists of the song and its tracks -------------------------------------------------------------------------------


def _list(state: dict[str, Any], layout: Layout, holder: str | None, name: str, stored: list[dict[str, Any]], edit: _Edit, checked: CheckEntry, call: _Call) -> list[dict[str, Any]]:
    """A list with an edit made in it, in the order the song plays it, those of one place as they were with what came in
    after them; the one stored where nothing in it is another."""
    names = track_names_by_id(state)
    out = []
    for n, entry in enumerate(stored):
        given, where = edit.changes.get(Place(name, n), ({}, ""))
        if given is None:
            continue
        new = _entry(layout, entry, shown_entry(entry, names, layout.names), given, lambda one: checked(holder, name, one), where=f"{where}.set") if given else entry
        call.changed += new != entry
        out.append(new)
    for entry, where in edit.entries:
        out.append(_said_at(where, lambda: checked(holder, name, entry)))
    return stored if out == stored else layout.in_order(out)


def _entry(layout: Layout, entry: dict[str, Any], shown: dict[str, Any], given: dict[str, Any], checked: Callable[[dict[str, Any]], dict[str, Any]], *, where: str) -> dict[str, Any]:
    """An entry with the fields given laid over its own (``laid_over``). Given a position it plays from there; otherwise it
    stays at the address it has, one the song does not play now too, and what it says, which no address changes, is
    checked at the song's first bar."""
    told = laid_over({name: value for name, value in shown.items() if name not in (*ADDRESS_FIELDS, KEPT_SILENT)}, {name: value for name, value in given.items() if name not in ("position", KEPT_SILENT)})
    name = shown["section"]
    require("position" not in given or name in layout.by_name, "SECTION_MISSING", f"Section {name!r} is out of the song", where=f"{where}.position",
            hint="Nothing was written. Put the section in the order to place things in it (set_structure).")
    if "position" in given:
        return _said_at(where, lambda: checked({"section": name, **_packed(layout.grids[name], given["position"]), **told}))
    kept = _said_at(where, lambda: checked({"section": layout.sections[0].name, "bar": 1, **told}))
    address = {name: entry[name] for name in ADDRESS_FIELDS if name in entry}
    silent = {KEPT_SILENT: True} if entry.get(KEPT_SILENT) and KEPT_SILENT not in given else {}
    return {**address, **{name: value for name, value in kept.items() if name not in ADDRESS_FIELDS}, **silent}


def _packed(grid: Any, position: str) -> dict[str, Any]:
    """A bar:beat:tick position as an entry's address, one just before a beat counted from the beat before it."""
    return packed_address(position_numbers(format_position(parse_position(position, grid), grid)))  # type: ignore[arg-type]


# --- a section's tempo and key marks --------------------------------------------------------------------------------------


def _marks(section: dict[str, Any], name: str, field_name: str, edit: _Edit, call: _Call) -> list[dict[str, Any]]:
    """A section's tempo or key marks with an edit made in them. A mark changed is checked as it is from then on, at its own
    address: one that plays there, given a position or not, is refused where the section has no place for it; one that had
    none stays there, and plays if what it says now has one (a ramp's arrival at the section's end)."""
    grid, bars = section_grid(section), section["bars"]
    out: list[tuple[dict[str, Any], str]] = []  # each mark, with the edit that made it so
    for n, mark in enumerate(section.get(field_name, [])):
        given, by = edit.changes.get(Place(field_name, n), ({}, ""))
        if given is None:
            continue
        told = _merged({key: value for key, value in mark.items() if key not in ADDRESS_FIELDS}, {key: value for key, value in given.items() if key != "position"})
        address = _said_at(f"{by}.set.position", lambda: _packed(grid, given["position"])) if "position" in given else {key: mark[key] for key in ADDRESS_FIELDS if key in mark}
        new = {**address, **_said_at(f"{by}.set", lambda: mark_says(field_name, told, where="mark[0]"))} if given else mark
        if new == mark:
            out.append((mark, ""))
            continue
        if mark_tick(grid, bars, new) is None and ("position" in given or mark_tick(grid, bars, mark) is not None):
            _said_at(f"{by}.set", lambda: marks_written(name, section, field_name, [new], [], set(), where="mark"))  # refused, as a row that gives it is
        call.changed += 1
        out.append((new, by))
    for mark, by in edit.entries:
        out += [(new, by) for new in _said_at(by, lambda: marks_written(name, section, field_name, [mark], [], set(), where="mark"))]
    at: dict[tuple[Any, ...], str] = {}
    for mark, by in out:
        key = mark_key(mark)
        require(key not in at, MARK_CODES[field_name], f"Two marks of {field_name} would be at one place of {name}", where=by or at.get(key) or f"{name}.{field_name}",
                hint=f"Nothing was written. {ONE_MARK_HINT}")
        at[key] = by
    return sorted((mark for mark, _ in out), key=mark_key)


# --- copies, and the moves of a range ---------------------------------------------------------------------------------------


def _copy(state: dict[str, Any], layout: Layout, call: _Call, found: Named, to: Any, *, where: str) -> None:
    """Put a copy of what a target names where ``to`` says: one item at that place, a range from it on, everything in it
    as far from it as it was from the range's start, in whichever sections play there."""
    require(isinstance(to, dict), "BAD_PAYLOAD", "A copy needs 'to': where it goes", where=f"{where}.to", hint='For example "to": {"section": "B", "position": "1:1:0"}, with "track" for another track.')
    refuse_unknown(to, ("track", "section", "position"), "BAD_PAYLOAD", "fields of to", where=f"{where}.to", hint="to takes track, section and position.")
    holder = found.holder
    if to.get("track") is not None:
        require(holder is not None, "BAD_PAYLOAD", "The song's own items go to the song", where=f"{where}.to.track", hint="Leave track out.")
        holder, track = track_of(state, to["track"], where=f"{where}.to.track")
        require_kind(holder, track, vocal=False, doing="has MIDI items", where=f"{where}.to.track")
    section = layout.by_name[layout.section(to.get("section"), where=f"{where}.to.section")]
    require(position_numbers(to.get("position")) is not None, "BAD_POSITION", f"Invalid position {to.get('position')!r}", where=f"{where}.to.position",
            hint="Use bar:beat:tick counted from 1 in the section, for example 1:1:0.")
    before = call.copied
    if not found.ranged:
        _put(state, layout, call, found.items[0], holder, section, to["position"], where=where)
    else:
        start = parse_position(to["position"], section.grid, where=f"{where}.to.position")
        require(start < section.ticks, "BAD_POSITION", f"Section {section.name} plays no such place", where=f"{where}.to.position", hint=f"It plays {section.bars} bars.")
        _put_range(state, layout, call, found, holder, section.song_tick(start) - found.start, where=where)  # type: ignore[operator]
    require(call.copied > before, "ITEM_MISSING", "Nothing is written in that range by this target", where=f"{where}.copy", hint="Nothing was written. A range reaches only what plays.")


def _put(state: dict[str, Any], layout: Layout, call: _Call, item: Item, holder: str | None, section: Section, position: str, *, where: str) -> None:
    """One item, as written, at a position of a section; a parameter's point with its LSB where its curve sends one."""
    edit = call.of(holder, section.name, item.field)
    call.copied += 1
    if item.field in CLIP_ITEMS:
        clip = state["clips"][item.holder][item.section]["clip"]
        part = part_at(clip, item.place)
        if item.field == NOTES:
            edit.notes.append(({**part, "position": position}, where))
        else:
            source = {name: value for name, value in curve_at(clip, item.place).items() if name != "points"}
            fine = item.place._replace(point=None) in _fine_curves(layout, clip, clip_label(item.holder, item.section))  # type: ignore[arg-type]
            edit.points.append((item.field, _fine_kept(source, fine), [point_at(part, position)], where))
        return
    told = {name: value for name, value in item.holds.items() if name != KEPT_SILENT}
    address = _packed(section.grid, position)
    edit.entries.append(({**({} if item.field in SECTION_MARKS else {"section": section.name}), **address, **told}, where))


def _whole(found: Named) -> set[str]:
    """The curves' and marks' lists a range is of by their moves too: a curve or the keys where its target picks no single
    points or marks, and the tempo always, a ramp being of the mark it arrives at (``export.tempo.tempo_between``)."""
    return {name for name in (*CURVES, *SECTION_MARKS) if name in found.fields and (name == "tempo_map" or set(found.told_by or {}) <= set(curve_names(name) if name in CURVES else ()))}


def _put_range(state: dict[str, Any], layout: Layout, call: _Call, found: Named, holder: str | None, by: int, *, where: str) -> None:
    """A range's items, ``by`` ticks later in the song: tempo, and curves unless the target picks single points, by the
    parts of their moves inside it (``_whole``); everything else item by item. Refused where any of it would land past the song's
    end; a note may ring past it."""
    whole = _whole(found)

    def past_end(what: str) -> BandroomError:
        return BandroomError("BAD_POSITION", f"{what} would land past the song's end", where=f"{where}.to", hint="Nothing was written. Copy fewer bars, or give the song more first (set_structure).")

    for item in found.items:
        if item.field in whole:
            continue
        at = item.tick + by  # type: ignore[operator]
        section = next((one for one in layout.sections if one.start_tick <= at < one.end_tick), None)
        if section is None:
            raise past_end(f"{item.field} at {item.at} of {item.section}")
        _put(state, layout, call, item, holder, section, format_position(at - section.start_tick, section.grid), where=where)
    for source, first, last in _crossed(layout, found) if whole else ():
        for target in layout.sections:
            start, end = max(first + by, target.start_tick), min(last + by, target.end_tick)
            if start >= end:
                continue
            to = start - target.start_tick
            sets = to == 0 and any("bar" not in mark for _, mark in section_marks(target, "bpm", "tempo_map"))
            piece = _piece(state, layout, found, whole, source, start - by, end - by, lambda tick: format_position(to + tick, target.grid),
                           within=to > 0, sets=sets, opens=start == first + by, goes_on=end < last + by)
            for name, position, told in piece.marks:
                call.of(None, target.name, name).entries.append(({**packed_address(position_numbers(position)), **told}, where))  # type: ignore[arg-type]
            for name, curve, points in piece.points:
                call.of(holder, target.name, name).points.append((name, curve, points, where))
            call.copied += len(piece.marks) + sum(len(points) for _, _, points in piece.points)
        beyond = max(first, layout.end - by)
        if beyond < last:
            lost = _piece(state, layout, found, whole, source, beyond, last, lambda tick: format_position(tick, source.grid), opens=beyond == first)
            if lost.marks or lost.points:
                raise past_end(f"A part of {(*lost.marks, *lost.points)[0][0]} of {source.name}")


def _crossed(layout: Layout, found: Named) -> Iterator[tuple[Section, int, int]]:
    """The sections a range is in, in order, each with the song ticks of it the range covers."""
    for section in layout.sections:
        first, last = max(found.start, section.start_tick), min(found.end, section.end_tick)  # type: ignore[type-var]
        if first < last:
            yield section, first, last


@dataclass(frozen=True)
class _Piece:
    """What a stretch of a section holds of its curves and marks: the marks (the list, its position in the copy, what it
    says) and the points of each curve (its field, the curve without points, the points in the copy)."""

    marks: list[tuple[str, str, dict[str, Any]]]
    points: list[tuple[str, dict[str, Any], list[Any]]]


def _piece(state: dict[str, Any], layout: Layout, found: Named, whole: set[str], source: Section, first: int, last: int, at: Callable[[int], str], *,
           within: bool = False, sets: bool = False, opens: bool = True, goes_on: bool = False) -> _Piece:
    """The curves and marks of the song ticks ``first`` up to ``last`` of a section, each at the position ``at`` gives for
    its ticks from ``first``. ``within``: that is a place inside the section it goes to; ``sets``: it is that section's
    start, where it has a tempo of its own (``bpm``), so what the copy goes on at from there is written there. The range has
    more of the source section before ``first`` where not ``opens``, and after ``last`` where it ``goes_on``."""
    start, end = first - source.start_tick, last - source.start_tick
    marks: list[tuple[str, str, dict[str, Any]]] = []
    if "tempo_map" in whole:
        reached = tempo_before(state, layout, source.name)
        chosen = [item for item in found.items if item.field == "tempo_map"]
        among = [source.data["tempo_map"][item.place.index] for item in chosen if item.section == source.name] if found.told_by else None
        bpm, tempo = tempo_between(source, reached, start, end, among=among, opens=opens or sets, goes_on=goes_on)
        if not opens and len(tempo) > 1 and tempo[1][0] == 0 and ramps(tempo[0][1]):
            tempo = tempo[1:]  # what takes the place of the section's own tempo is the mark after the arrival
        # whether the copy has, before this stretch, what arrives where it starts
        led = found.start < first and bpm is None and any(tick == first for tick, _ in tempo_points(state, layout))  # type: ignore[operator]
        led = led and (among is None or any(item.tick == first for item in chosen))
        marks += [("tempo_map", at(tick), mark) for tick, mark in _opened(tempo, None if led and not sets else reached if bpm is None else bpm, within=within)]
    if "key_changes" in whole:
        marks += [("key_changes", at(tick - start), {"key": mark["key"]}) for tick, mark in section_marks(source, "key", "key_changes") if "bar" in mark and start <= tick < end]

    def tick_of(position: str) -> int | None:
        try:
            return parse_position(position, source.grid)
        except NotPlayedError:
            return None

    points = []
    for name, i, curve, made in _curves(state, layout, found, whole, source):
        there = points_between(curve, made, start, end, inside=lambda position: (tick := tick_of(position)) is not None and start <= tick < end,
                               moved=lambda position: at(tick_of(position) - start), opens=at(0))  # type: ignore[operator]
        if there:
            points.append((name, _fine_kept({key: value for key, value in curve.items() if key != "points"}, made.fine), there))
    return _Piece(marks, points)


def _opened(marks: list[tuple[int, dict[str, Any]]], bpm: float | None, *, within: bool) -> list[tuple[int, dict[str, Any]]]:
    """A copied stretch's tempo marks, by their ticks from its start, so that none reaches back before it: a ramp starts from
    the mark before it in its section, or where it is first there from the section's start. One with no mark before it in the
    stretch started at the stretch's start from ``bpm``, which is written there (None: the copy has that tempo there
    already). One that arrives at the start is the tempo sent there and nothing of its ramp: at a section's start it has no
    length as it is, and ``within`` a section it is a plain mark, or beside a jump, which comes after it, an arrival alone
    (``export.tempo.arrival_alone``)."""
    here, later = [mark for tick, mark in marks if tick == 0], [(tick, mark) for tick, mark in marks if tick > 0]
    if within and len(here) == 1 and ramps(here[0]):
        here = [{name: value for name, value in here[0].items() if name != "ramp"}]
    elif within:
        here = [arrival_alone(mark) if mark.get("ramp") else mark for mark in here]
    if not here and later and ramps(later[0][1]) and bpm is not None:
        here = [{"bpm": bpm}]
    return [*((0, mark) for mark in here), *later]


def _curves(state: dict[str, Any], layout: Layout, found: Named, fields: set[str], section: Section) -> Iterator[tuple[str, int, dict[str, Any], Curve]]:
    """The curves of a range's lists that play in a section, each with its field and index, as written and as compiled.
    Only the curve's own fields identify it. The caller decides whether a filter on points reaches the whole curve."""
    if fields.isdisjoint(CURVES):
        return
    entry = state["clips"].get(found.holder, {}).get(section.name) if found.holder is not None else None
    if entry is None:
        return
    clip = entry["clip"]
    compiled = layout.compile_clip(clip, where=clip_label(found.holder, section.name))  # type: ignore[arg-type]
    silent = silent_parts(Standing(section, compiled, is_drums(state, state["tracks"][found.holder]["instrument"])))
    made = {curve.place: curve for curve in compiled.curves if curve.place not in silent}
    for name in CURVES:
        if name not in fields:
            continue
        names = {key: value for key, value in (found.told_by or {}).items() if key in curve_names(name)}
        for i, curve in clip_curves(clip, name):
            if Place(name, i) in made and is_curve(name, curve, names):
                yield name, i, curve, made[Place(name, i)]


def passing(state: dict[str, Any], ranges: list[Named]) -> list[str]:
    """The moves between outside points running through deleted ranges in the finished song. A filter on individual
    items reaches only curves and tempos that lost an item. On refusal an empty range gets the same hint on the song
    as it stands, for whole curves and tempo only."""
    layout = song_layout(state)
    out: dict[_CurveKey | str, None] = {}
    marks = []
    if any("tempo_map" in found.fields for found in ranges):
        marks = [item for item in written_marks(state, layout) if item.field == "tempo_map"]
    for found in ranges:
        whole = _whole(found)
        lost = {(item.section, *curve_identity(item.field, item.holds, where=item.at)) for item in found.items if item.field in CURVES and item.field not in whole}
        fields = whole | {key[1] for key in lost}
        for section, first, last in _crossed(layout, found):
            start, end = first - section.start_tick, last - section.start_tick
            for name, _, curve, made in _curves(state, layout, found, fields, section):
                key = (section.name, *curve_identity(name, curve, where=section.name))
                if name not in whole and key not in lost:
                    continue
                if not any(start <= point.tick < end for point in made.points) and cut_moves(made, start, end)[0] is not None:
                    out[(found.holder, *key)] = None  # type: ignore[index]
            if "tempo_map" in whole and (not found.told_by or any(item.section == section.name and item.field == "tempo_map" for item in found.items)):
                if not any(item.in_range(first, last) for item in marks) and tempo_moves(section, tempo_before(state, layout, section.name), start, end):
                    out[section.name] = None
    return [f"{key} tempo" if isinstance(key, str) else _label(state, key) for key in out]
