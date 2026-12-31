"""The rule of a change to the song's structure: its sections, what each one's form says, and their order.

A section is a named run of bars the song plays at most once. The rows of a call name sections as the song has them
before it; the order names them as it leaves them. A copy is made first (``core.copies``), then each row edits its section,
then what new time signatures take away is asked about, deleted or redrawn (``core.signature``). What is recorded is the
difference the whole change makes (``_recorded``).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

import bandroom.core.signature as signature
from bandroom.core.copies import Copied, before_copies, copy_section, sing, stretch_of
from bandroom.core.fields import UNSET_LISTS, bpm_value, given_name, key_value, metronome, require_role, taken_back, text_value, unset_names
from bandroom.core.inputs import find_name, require_new_name, require_owner
from bandroom.core.layout import (
    MARK_FIELDS, POSITION_FIELDS, SECTION_MARKS, Layout, beyond_bars, clip_label, entry_identity, layout_of, mark_key, mark_tick, section_grid, set_form, signature_schedule,
    song_layout, stored_address, written_of,
)
from bandroom.core.state import SONG_PLACED, TRACK_END, TRACK_PLACED, WORDS, clone, hold, is_vocal, rename_sections
from bandroom.core.tags import live_tags
from bandroom.core.tool_input import check_argument_names
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import Grid, chord_bars, chord_intervals, chord_text, parse_time_sig, tick_number, parse_tick_order
from bandroom.errors import BandroomError, require, require_whole
from bandroom.jsonutil import is_whole, same_value

SECTION_UNSETTABLE = ("time_sig_changes", "metronome", "bpm", "key", *SECTION_MARKS, "transpose", "marker", "chords")
STRUCTURE_FIELDS = {
    "sections": [{
        **dict.fromkeys(("name", "new_name", "copy_of", "copy_bars", "copy_tracks", "bars", "written_bars", "time_sig")),
        "time_sig_changes": [{**dict.fromkeys(("bar", "time_sig", "metronome")), "meter_event": dict.fromkeys(("file_track", "tick_order"))}],
        **{field: [dict.fromkeys(takes)] for field, takes in MARK_FIELDS.items()},
        **dict.fromkeys(("metronome", "bpm", "key", "transpose", "marker", "chords", "unset")),
    }],
    "order": None,
    "time_sig_resolution": [{"section": None, "choice": None}],
}
_RESOLUTION_CHOICES = ("delete", "rebar")


def _check_structure_names(value: Any, fields: Any, where: str = "") -> None:
    """Check every object's names before reading any values."""
    if isinstance(fields, dict) and isinstance(value, dict):
        check_argument_names(where or "Song structure", value, fields, where=where)
        for field in value:
            _check_structure_names(value[field], fields[field], f"{where}.{field}" if where else field)
    if isinstance(fields, list) and isinstance(value, list):
        for i, item in enumerate(value):
            _check_structure_names(item, fields[0], f"{where}[{i}]")


def _structure_rows(p: dict[str, Any], field: str, *, code: str = "BAD_PAYLOAD") -> list[dict[str, Any]]:
    rows = p.get(field, [])
    require(isinstance(rows, list), code, f"{field} must be a list of objects", where=field)
    for i, row in enumerate(rows):
        require(isinstance(row, dict), code, f"{field} must be a list of objects, got {row!r}", where=f"{field}[{i}]")
    return rows


@dataclass(frozen=True)
class _Row:
    """A row of ``sections``: as given and where; the section's name from now on; the name it had (None: it is new); and
    of a copy, the section it copies."""

    given: dict[str, Any]
    where: str
    name: str
    before: str | None
    source: str | None


def structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any], *, imported: bool = False) -> tuple[str | None, dict[str, Any], Any]:
    """The structure as the call leaves it, and what kept things of the song before it the call reached (``rules.Reach``):
    the whole lists and chords its rows give of the sections they name."""
    if not imported:
        _check_structure_names(p, STRUCTURE_FIELDS)
    require_role(state, author, ("human",), "change the song structure")
    current = state.get("structure") or {"sections": {}, "order": []}
    rows = _rows(current["sections"], _structure_rows(p, "sections"))
    renamed = {row.before: row.name for row in rows if row.before is not None and row.name != row.before}
    before = clone(state)  # the song before the call, its sections by their names from now on
    before["structure"] = clone(current)
    if renamed:
        rename_sections(before, renamed)
    work = clone(before)
    made: list[Copied] = []
    if any(row.source is not None for row in rows):
        prior = before_copies(state)
        for i, row in enumerate(rows):
            if row.source is not None:
                made.append(copy_section(prior, work, author, revision, source=row.source, name=row.name, id_=f"{revision}.{i}",
                                         stretch=stretch_of(prior, row.source, row.given.get("copy_bars"), where=f"{row.where}.copy_bars"),
                                         tracks=row.given.get("copy_tracks"), where=row.where))
    was = work["structure"]["sections"]  # each section before its row edits it, a copy as it was made
    sections = deepcopy(was)
    for i, row in enumerate(rows):
        sections[row.name] = _edited(state, row, sections.get(row.name, {"id": f"{revision}.{i}"}), imported=imported)
        if imported:
            sections[row.name].update({k: row.given[k] for k in ("partial_bars", "file_stop", "pattern", "meter_event") if k in row.given})
    order = _order(p, current["order"], rows, renamed, sections)
    signature.extend_sequences(work, sections, order)
    edits = {row.name: row for row in rows}
    changed = {name for name in edits if name in was and signature_schedule(was[name]) != signature_schedule(sections[name])}
    grids = [{name: section_grid(held[name]) for name in changed} for held in (was, sections)]
    losses = signature.find_losses(work, *grids, changed)
    rebarring = _resolved(state, author, p, edits, changed, _signature_resolution(p, sections), losses) == "rebar"

    # where the song had places before the call, a copy's as the section it copies
    opened = layout_of({"sections": was, "order": [*before["structure"]["order"], *(row.name for row in rows if row.source is not None and row.source in current["order"])]})
    work["structure"] = {"sections": sections, "order": order}
    taken_out: dict[tuple[str, str], set[Place]] = {}
    if rebarring:
        rewritten = signature.rebar(work, was, set(edits))
    else:
        taken_out = signature.delete_losses(work, losses)
        rewritten = set(taken_out)
        for name, row in edits.items():
            _write_lists(name, row, sections[name], was.get(name, {}), [loss for loss in losses if loss.section == name], resized=grids if name in changed else None, active=name in order)
    layout = layout_of(work["structure"])
    if not rebarring:
        signature.reopen(work, opened, layout)
    signature.in_song_order(work, layout)
    unsung = sing(prior, work, made, taken_out) if made else []
    _refit_clips(work, layout, rewritten, revision=revision, author=author if not rebarring else None)

    payload = _recorded(before, work)
    if made:
        payload["copy_of"] = {row.name: row.source for row in rows if row.source is not None}
    if renamed:
        payload["renamed"] = renamed
    if losses and not rebarring:
        payload["deleted"] = [loss.path for loss in losses]
    if rebarring and (moved := _moved_tags(state, opened, layout)):
        payload["warnings"] = moved
    if unsung:  # a rebar makes no copy, so there is one kind of warning
        payload["warnings"] = unsung
    kinds = {"time_sig_changes": "signature", "chords": "chord", **{field: field for field in SECTION_MARKS}}
    parts = {(kind, sections[row.name]["id"]) for row in rows if row.before is not None for field, kind in kinds.items() if field in row.given}
    return "structure", payload, lambda key: key[:2] in parts


def _rows(sections: dict[str, Any], given_rows: list[dict[str, Any]]) -> list[_Row]:
    """The rows by the sections they name: each an existing section, or a new one."""
    out: list[_Row] = []
    for i, given in enumerate(given_rows):
        where = f"sections[{i}]"
        name = given_name(given.get("name"), code="BAD_SECTION", what="section", where=f"{where}.name")
        existing, source = find_name(sections, name), None
        if given.get("copy_of") is not None:
            source = find_name(sections, given["copy_of"])
            require(source is not None, "BAD_SECTION", f"No section {given['copy_of']!r} to copy", where=f"{where}.copy_of",
                    hint=f"copy_of names a section the song has before this call: {', '.join(sorted(sections)) or 'it has none yet'}.")
            require(existing is None, "BAD_SECTION", f"Section {existing!r} is there already, so it cannot be made as a copy", where=f"{where}.name",
                    hint="A copy is a new section with a name of its own. Leave copy_of out to edit the section that is there.")
        else:
            for field in ("copy_bars", "copy_tracks"):
                require(given.get(field) is None, "BAD_SECTION", f"{field} is for a copy", where=f"{where}.{field}", hint="Give copy_of with the section to copy.")
        after = existing or name
        if given.get("new_name") is not None:
            require(existing is not None, "BAD_SECTION", f"There is no section {name!r} to rename", where=f"{where}.new_name", hint="Give a new section its name in 'name'.")
            after = given_name(given["new_name"], code="BAD_SECTION", what="section", where=f"{where}.new_name")
        require(existing is None or all(row.before != existing for row in out), "BAD_PAYLOAD", f"Section {existing!r} is edited twice", where=f"{where}.name",
                hint="Put all the changes of a section in one row.")
        out.append(_Row(given, where, after, existing, source))
    taken = [name for name in sections if all(row.before != name for row in out)]
    for row in out:
        require_new_name(taken, row.name, code="BAD_SECTION", what="Section", where=f"{row.where}.{'new_name' if row.before is not None else 'name'}",
                         hint="Every section has a name of its own.")
        taken.append(row.name)
    return out


def _order(p: dict[str, Any], current: list[str], rows: list[_Row], renamed: dict[str, str], sections: dict[str, Any]) -> list[str]:
    """The sections in the order the song plays them, each once, by their names after the call."""
    if "order" in p:
        given = p["order"]
        require(isinstance(given, list) and bool(given), "BAD_PAYLOAD", "order must be a non-empty list of section names", where="order",
                hint='For example ["Intro", "Verse", "Chorus"], each section once.')
        order: list[str] = []
        for i, name in enumerate(given):
            found = find_name(sections, name)
            if found is None:
                now = renamed.get(find_name(renamed, name) or "")
                raise BandroomError("BAD_SECTION", f"Unknown section {name!r}", where=f"order[{i}]",
                                    hint=f"This call renames it to {now!r}; the order takes the new name." if now else
                                    f"Sections: {', '.join(sorted(sections)) or 'none'}. A new one is defined in sections.")
            require(found not in order, "BAD_SECTION", f"Section {found!r} is in the order twice", where=f"order[{i}]",
                    hint=f'The song plays each section once. To play its music again, make a section of its own in sections, for example {{"name": "{found} 2", "copy_of": "{found}"}}, and put that name here.')
            order.append(found)
    else:
        order = [renamed.get(name, name) for name in current]
        require(bool(order) or bool(rows), "BAD_PAYLOAD", "The song has no sections yet", where="order", hint='Give sections and their order, for example sections=[{"name": "A", "bars": 8}], order=["A"].')
    for row in rows:
        require(row.before is not None or row.name in order, "BAD_SECTION", f"New section {row.name!r} is not in the order", where=f"{row.where}.name",
                hint=f"order lists every section the song plays, the new one too: {[*order, row.name]} puts it last.")
    return order


# --- one section's row ------------------------------------------------------------------------------------------------


def _edited(state: dict[str, Any], row: _Row, section: dict[str, Any], *, imported: bool) -> dict[str, Any]:
    """The section with what its row gives, but its chords and marks (``_write_lists``)."""
    given, where = row.given, row.where
    for field in unset_names(given.get("unset"), SECTION_UNSETTABLE, code="BAD_PAYLOAD", given=given, where=f"{where}.unset", hint=UNSET_LISTS):
        section.pop(field, None)
    set_form(section, *_bars(given, section, where=where))
    section.setdefault("time_sig", state["song"]["time_sig"])
    if "midi_file" in state["song"] and (given.get("time_sig") is not None or given.get("metronome") is not None):
        section.setdefault("meter_event", {"file_track": section.get("pattern", 0), "tick_order": 0})
    if given.get("time_sig") is not None:
        section["time_sig"] = str(parse_time_sig(given["time_sig"], where=f"{where}.time_sig"))
    if given.get("time_sig_changes") is not None:
        hold(section, "time_sig_changes", _signature_changes(given["time_sig_changes"], section, imported=imported, where=f"{where}.time_sig_changes"))
    if "partial_bars" in section or "file_stop" in section:
        # A bar cannot be longer than the meter chosen for it. Keep cuts that still fall inside it.
        whole = section_grid({k: v for k, v in section.items() if k not in ("partial_bars", "file_stop")})
        if "file_stop" in section:
            bar, ticks = section["file_stop"]
            if tick_number(ticks) >= whole.time_sig(bar).ticks_per_bar:
                del section["file_stop"]
        hold(section, "partial_bars", [[n, length] for n, length in section.get("partial_bars", [])
                                       if tick_number(length) < whole.time_sig(n).ticks_per_bar])
    if given.get("metronome") is not None:
        section["metronome"] = metronome(given["metronome"], where=f"{where}.metronome")
    if given.get("bpm") is not None:
        section["bpm"] = bpm_value(given["bpm"], f"{where}.bpm")
    if given.get("key") is not None:
        section["key"] = key_value(given["key"], f"{where}.key")
    if given.get("transpose") is not None:
        require(is_whole(given["transpose"]), "BAD_PAYLOAD", f"transpose must be a whole number of semitones, got {given['transpose']!r}", where=f"{where}.transpose",
                hint="Such as 1, -2 or 0.")
        section["transpose"] = given["transpose"]
    if given.get("marker") is not None:
        section["marker"] = text_value(given["marker"], f"{where}.marker", hint='The text of the MIDI file\'s marker at the section; "" sends none, and unset gives it the section\'s name again.')
    return section


def _bars(given: dict[str, Any], section: dict[str, Any], *, where: str) -> tuple[int, int]:
    """How many bars the section plays (``bars``) and has written (``written_bars``). What plays stays inside what is
    written: given one number, the other moves only as far as needed; given both, playing more than is written is
    refused."""
    was_played, was_written = section.get("bars"), written_of(section)
    for field in ("bars", "written_bars"):
        if given.get(field) is not None:
            require_whole(given[field], 1, None, "BAD_SECTION", field, where=f"{where}.{field}",
                          hint="bars is how many bars of the section play, written_bars how many it has written. To play none of it, leave the section out of the order.")
    played, written = given.get("bars"), given.get("written_bars")
    if played is not None and written is not None:
        require(played <= written, "BAD_SECTION", f"bars {played} is more than the {written} written", where=f"{where}.bars",
                hint="bars is how much of what is written plays. Give written_bars at least bars, or give one of them and the other follows.")
        return played, written
    if played is not None:
        return played, played if was_written is None else max(was_written, played)
    if written is not None:
        return written if was_played is None else min(was_played, written), written
    require(was_played is not None, "BAD_SECTION", "A new section needs its number of bars", where=f"{where}.bars", hint='For example {"name": "A", "bars": 8}.')
    return was_played, was_written  # type: ignore[return-value]


def _signature_changes(value: Any, section: dict[str, Any], *, imported: bool, where: str) -> list[dict[str, Any]]:
    """A section's time signature changes written whole, as they will be kept. Those past the bars it plays stay as they
    are, but one the call gives anew at its bar: another signature or click takes its place, and a null ``time_sig`` takes
    it away."""
    require(isinstance(value, list), "BAD_TIME_SIG", "time_sig_changes must be a list", where=where, hint='For example [{"bar": 5, "time_sig": "3/4"}]; [] removes them.')
    markers = {row["bar"]: row["meter_event"] for row in section.get("time_sig_changes", []) if "meter_event" in row}
    kept = [row for row in section.get("time_sig_changes", []) if beyond_bars(section, row["bar"])]
    sent = taken_back([same_value(row) for row in value], [same_value(row) for row in kept])
    out = {row["bar"]: row for row in kept}
    past = set(out)  # the bars of the kept changes
    given = {row["bar"] for row, back in zip(value, sent) if back}  # the bars given so far
    for i, (row, back) in enumerate(zip(value, sent)):
        if back:
            continue
        at = f"{where}[{i}]"
        require(isinstance(row, dict), "BAD_TIME_SIG", "Each change needs bar and time_sig", where=at, hint='For example {"bar": 5, "time_sig": "3/4"}.')
        bar = row.get("bar")
        if not (is_whole(bar) and bar in past):
            require_whole(bar, 2, section["bars"] + int(imported and "meter_event" in row), "BAD_TIME_SIG", "bar", where=f"{at}.bar", hint="A bar the section plays after its first, whose signature is the section's time_sig, or one past them that keeps a change.")
        require(bar not in given, "BAD_TIME_SIG", f"Two time signature changes at bar {bar}", where=f"{at}.bar", hint="A bar has one time signature.")
        given.add(bar)
        if bar in past and "time_sig" in row and row["time_sig"] is None:
            del out[bar]
            continue
        event = row.get("meter_event", markers.get(bar))
        if event is not None:
            require(isinstance(event, dict), "BAD_TIME_SIG", "A meter event needs its file track and order.", where=at)
            require_whole(event.get("file_track"), 0, None, "BAD_TIME_SIG", "file_track", where=at)
            parse_tick_order(event.get("tick_order"), code="BAD_TIME_SIG", where=at)
        out[bar] = {"bar": bar, **({"meter_event": event} if event else {}), "time_sig": str(parse_time_sig(row.get("time_sig"), where=f"{at}.time_sig")),
                    **({"metronome": metronome(row["metronome"], where=f"{at}.metronome")} if row.get("metronome") is not None else {})}
    return [out[bar] for bar in sorted(out)]


def _write_lists(name: str, row: _Row, section: dict[str, Any], was: dict[str, Any], losses: list[signature.Loss], *, resized: list[dict[str, Grid]] | None, active: bool) -> None:
    """Write a section's chords and marks, once what new time signatures take away is settled (``losses``, the section's,
    deleted from it by now). ``was``: the section as it stood before the row; ``resized``: its grid before and after,
    where its signatures changed."""
    given = row.given
    if resized is not None:
        removed: dict[int, set[int]] = {}
        for loss in losses:
            if loss.field == "chords":
                removed.setdefault(loss.place.index, set()).add(loss.index)  # type: ignore[union-attr,arg-type]
        signature.resize_chords(section, resized[0][name], resized[1][name], removed)
    # the chart sent back as read stays as resized
    if given.get("chords") is not None and not (resized is not None and _same_chords(given["chords"], was, where=f"{row.where}.chords")):
        hold(section, "chords", _chords(name, given["chords"], section, active, where=f"{row.where}.chords"))
    for field in SECTION_MARKS:
        if given.get(field) is not None:
            gone = {loss.index for loss in losses if loss.field == field and loss.track is None}
            hold(section, field, marks_written(name, section, field, given[field], was.get(field, []), gone, where=f"{row.where}.{field}"))


def _same_chords(value: Any, section: dict[str, Any], *, where: str) -> bool:
    """Whether the chords a row gives a section are the chart it keeps, bar for bar (refused unless text): the one test
    of a chart sent back as read."""
    require(isinstance(value, str), "BAD_CHORDS", "Chords must be text", where=where, hint="'|' separates bars: \"Dm7 | G7 | C\".")
    return chord_bars(value) == chord_bars(section.get("chords"))


def _chords(name: str, value: Any, section: dict[str, Any], active: bool, *, where: str) -> str:
    same = _same_chords(value, section, where=where)
    if not active:
        require(same, "BAD_SECTION", f"Section {name!r} is not in the song order", where=where, hint="Put it in the order to write its chords.")
        return section.get("chords", "")
    bars = section["bars"]

    def parts(chart: list[list[str]]) -> tuple[list[list[str]], list[list[str]]]:
        # the bars the section plays, and those past them (``beyond_bars``, as ``views.classified`` marks them kept)
        return ([chords for n, chords in enumerate(chart, 1) if not beyond_bars(section, n)],
                [chords for n, chords in enumerate(chart, 1) if beyond_bars(section, n)])

    (played, given_past), kept = parts(chord_bars(value)), parts(chord_bars(section.get("chords")))[1]
    # bars past the section's are only the kept ones sent back as read
    require(given_past == kept[:len(given_past)],
            "BAD_CHORDS", f"Section {name} has {bars} bars, but its chords cover {len(played) + len(given_past)}", where=where,
            hint="'|' separates bars. Give at most one group of chords per bar.")
    grid = section_grid(section)
    for n, chords in enumerate(played, 1):
        beats = grid.time_sig(n).numerator
        require(chord_intervals(chords, beats) is not None, "BAD_CHORDS",
                f"Bar {n} of section {name}: the chords' beats must be given for every chord and add up to {beats}, got '{' '.join(chords)}'",
                where=f"{where}.bar{n}", hint="Leave beats out for equal shares, or give beats for every chord. Use G7 for a chord name and G:7 for a duration.")
    # a chart written whole replaces the bars the section plays and keeps those past them
    return chord_text([*played, *([[]] * (bars - len(played))), *kept] if kept else played)


def marks_written(name: str, section: dict[str, Any], field: str, given: Any, previous: list[dict], gone: set[int], *, where: str) -> list[dict]:
    """A section's tempo or key marks written whole, as they will be kept. An entry given that is one the section has no
    place for, or one this call deletes (``gone``: indexes in ``previous``, the list as stored), as read, is that entry
    sent back (``fields.taken_back``): a kept one stays, a deleted one stays deleted. The rest are new."""
    tempo, code = field == "tempo_map", MARK_CODES[field]
    example = '{"bar": 5, "beat": 1, "bpm": 96}' if tempo else '{"bar": 5, "key": "D"}'
    require(isinstance(given, list), code, f"{field} must be a list", where=where, hint=f"For example [{example}]; [] removes them.")
    grid, bars = section_grid(section), section["bars"]

    def tick_of(item: dict[str, Any]) -> int | None:
        return mark_tick(grid, bars, item)

    held = [n for n, item in enumerate(previous) if n in gone or tick_of(item) is None]
    sent = taken_back([entry_identity(item) for item in given], [entry_identity(previous[n]) for n in held])
    out = [previous[n] for n in held if n not in gone]
    positions = set()
    for i, (item, back) in enumerate(zip(given, sent)):
        if back:
            continue
        at = f"{where}[{i}]"
        require(isinstance(item, dict), code, "Each entry must be an object", where=at, hint=f"For example {example}.")
        for part, low in (("bar", 1), ("beat", 1), ("tick", 0)):
            if part == "tick" and isinstance(tick_number(item.get(part)), Fraction):
                continue
            if part == "bar" or part in item:
                require_whole(item.get(part), low, None, code, part, where=f"{at}.{part}", hint=f"Bars are counted in the section: {name} plays {bars}. Beats count from 1, ticks from 0 after the beat.")
        says = mark_says(field, item, where=at)
        if tick_of(item) is None:
            outside = "bar" if item["bar"] > bars else grid.time_sig(item["bar"]).outside(item.get("beat", 1), item.get("tick", 0)) or "bar"
            raise BandroomError(code, f"Section {name} plays no such place", where=f"{at}.{outside}",
                                hint=f"It plays {bars} bars, bar {min(item['bar'], bars)} in {grid.time_sig(min(item['bar'], bars))}." + (" Only a ramp may arrive at its end, the start of the bar after its last." if tempo else ""))
        mark = {**stored_address({part: item[part] for part in POSITION_FIELDS if part in item}), **says}
        require(mark_key(mark) not in positions, code, "Two entries at the same position", where=at, hint=ONE_MARK_HINT)
        positions.add(mark_key(mark))
        out.append(mark)
    return sorted(out, key=mark_key)


MARK_CODES = {"tempo_map": "BAD_TEMPO", "key_changes": "BAD_KEY"}  # what a wrong mark of each list is refused with
ONE_MARK_HINT = "Use one key, or one tempo of each kind (a ramp's arrival, a jump), at a position."


def mark_says(field: str, item: dict[str, Any], *, where: str) -> dict[str, Any]:
    """What a tempo or key mark says beside its address, checked, as it is stored, wherever it is."""
    placement = {}
    if "tick_order" in item:
        placement["tick_order"] = parse_tick_order(item["tick_order"], code=MARK_CODES[field], where=f"{where}.tick_order")
    if "file_track" in item:
        require_whole(item["file_track"], 0, None, "BAD_META", "file_track", where=f"{where}.file_track")
        placement["file_track"] = item["file_track"]
    return {**placement, **_mark_value(field, item, where)}


def _mark_value(field: str, item: dict[str, Any], where: str) -> dict[str, Any]:
    ramp = item.get("ramp", False)
    require(isinstance(ramp, bool), MARK_CODES[field], "ramp must be true or false", where=f"{where}.ramp", hint="true moves to this tempo gradually from the mark before it.")
    if field == "key_changes":
        return {"key": key_value(item.get("key"), f"{where}.key")}
    cut = any(part in item for part in ("from", "to", "ticks"))
    if ramp and "bpm" in item and "from" not in item and "to" not in item and is_whole(item.get("ticks"), 0, 0):
        return {"bpm": bpm_value(item["bpm"], f"{where}.bpm"), "ramp": True, "ticks": 0}  # an arrival with none of its ramp (``export.tempo.ramps``)
    return {**(_cut_ramp(item, where) if cut else {"bpm": bpm_value(item.get("bpm"), f"{where}.bpm")}), **({"ramp": True} if ramp else {})}


def _cut_ramp(item: dict[str, Any], where: str) -> dict[str, Any]:
    """The part of a ramp that an edge of a copied range cut: where the ramp started and where it was going, each as
    [ticks from the mark, bpm], and how many ticks of it are kept."""
    hint = 'For example {"bar": 1, "from": [-1920, 100], "to": [1920, 80], "ticks": 960}, or a mark of its own: {"bar": 1, "bpm": 90}. Beside bpm, ticks is only 0, with "ramp": true: a tempo sent before the jump at its place, with no ramp to it.'
    require("bpm" not in item, "BAD_TEMPO", "A cut ramp gives from, to and ticks, and no bpm of its own", where=f"{where}.bpm", hint=hint)
    out: dict[str, Any] = {}
    for field in ("from", "to"):
        end = item.get(field)
        at = tick_number(end[0]) if isinstance(end, list) and len(end) == 2 else None
        require((is_whole(at) or isinstance(at, Fraction)) and (at <= 0 if field == "from" else at > 0), "BAD_TEMPO",
                f"'{field}' must be [ticks from the mark, bpm], the ticks {'0 or less' if field == 'from' else 'above 0'}", where=f"{where}.{field}", hint=hint)
        out[field] = [at, bpm_value(end[1], f"{where}.{field}")]
    ticks = tick_number(item.get("ticks"))
    require((is_whole(ticks) or isinstance(ticks, Fraction)) and 0 < ticks <= out["to"][0], "BAD_TEMPO",
            "ticks must be positive and no longer than the remaining ramp", where=f"{where}.ticks", hint=hint)
    return {**out, "ticks": ticks}


# --- what new time signatures take away --------------------------------------------------------------------------------


def _rebar_takes(p: dict, edits: dict[str, _Row], changed: set[str]) -> bool:
    """Whether rebar can run on this request: it edits only signatures, of sections whose signature it changes."""
    takes = {"time_sig_changes", "metronome"}
    return (set(p) <= {"sections", "time_sig_resolution"} and bool(edits) and edits.keys() <= changed
            and all(set(row.given) <= {"name", "time_sig", "unset", *takes} and set(row.given.get("unset") or ()) <= takes for row in edits.values()))


def _signature_resolution(p: dict, sections: dict) -> tuple[str, list[str]] | None:
    """The choice a request makes for what its signatures would take away (``time_sig_resolution``), and the sections it
    names: one choice, each section once. None when it makes none."""
    names: list[str] = []
    choices: list[str] = []
    for i, row in enumerate(_structure_rows(p, "time_sig_resolution", code="BAD_TIME_SIG")):
        where = f"time_sig_resolution[{i}]"
        name, choice = find_name(sections, row.get("section")), row.get("choice")
        require(name is not None, "BAD_TIME_SIG", f"Unknown section {row.get('section')!r}", where=f"{where}.section", hint=f"Sections: {', '.join(sorted(sections))}.")
        require(name not in names, "BAD_TIME_SIG", f"Section {name!r} is given two choices", where=f"{where}.section", hint="Give each section one choice.")
        require(choice in _RESOLUTION_CHOICES, "BAD_TIME_SIG", f"Unknown choice {choice!r}", where=f"{where}.choice", hint="Without time_sig_resolution the answer lists what would be lost and the choices that can run.")
        require(choice in choices or not choices, "BAD_TIME_SIG", "Every resolution of a request makes the same choice", where=f"{where}.choice", hint="Give one choice for all the sections, or make the changes in two calls.")
        names.append(name)  # type: ignore[arg-type]
        choices.append(choice)
    return (choices[0], sorted(names)) if names else None


def _resolution_choices(p: dict, edits: dict[str, _Row], changed: set[str], lost: dict[str, tuple[list[str], set[str]]]) -> dict[str, list[str]]:
    """Each choice that can run on the whole request as it stands, with the sections a resent request names for it,
    decided once for the refusal, its hint and the resent request alike. Delete runs when something is lost (``lost``:
    each section that loses something, what, and the tracks of it the author may not write) and the author may delete
    all of it; it names every section that loses something. Rebar runs when the request edits only signatures
    (``_rebar_takes``), whether or not anything is lost; it names every section the request edits."""
    out: dict[str, list[str]] = {}
    if lost and not any(denied for _, denied in lost.values()):
        out["delete"] = sorted(lost)
    if _rebar_takes(p, edits, changed):
        out["rebar"] = sorted(edits)
    return out


def _resolved(state: dict, author: str, p: dict, edits: dict[str, _Row], changed: set[str], resolution: tuple[str, list[str]] | None, losses: list[signature.Loss]) -> str | None:
    """How the request is recorded with what it would lose (``losses``): with the choice it makes ("delete" or "rebar"),
    or None when it makes none and nothing is lost. Each answer is read from one record: what each section would lose,
    and the tracks of that the author may not write.

    A choice that cannot run as it is written is refused, changing nothing, in this order: a delete naming a section that
    loses nothing, or a rebar on a request it does not take or not naming every section the request edits, is
    ``BAD_TIME_SIG``; a delete naming a section where it would take away an item on a track the author may not write is
    ``NOT_OWNER``. Then what would be lost without being confirmed is asked about: all of it when the request makes no
    choice, and in each section a delete does not name; rebar loses nothing. Asking refuses the request, changing
    nothing, with what the song as it stands would lose, section by section, and for each section the choices that can
    run on the whole request (``_resolution_choices``), for the whole request to be sent again."""
    blocked = set()
    for track in {loss.track for loss in losses if loss.track is not None}:
        try:
            require_owner(author, track, state["tracks"][track], person_may=True)
        except BandroomError:
            blocked.add(track)
    lost: dict[str, tuple[list[str], set[str]]] = {}
    for loss in losses:
        paths, unwritable = lost.setdefault(loss.section, ([], set()))
        paths.append(loss.path)
        if loss.track in blocked:
            unwritable.add(loss.track)
    choices = _resolution_choices(p, edits, changed, lost)
    hint = _choices_hint(choices) if choices else "Leave time_sig_resolution out to be told what would be lost."
    unconfirmed = set(lost)
    if resolution is not None:
        choice, names = resolution
        if choice == "delete":
            require(set(names) <= set(lost), "BAD_TIME_SIG", "Delete names only sections that lose something", where="time_sig_resolution", hint=hint)
            denied = sorted({track for name in names for track in lost[name][1]})
            require(not denied, "NOT_OWNER", f"Cannot delete items on {', '.join(denied)}", where="time_sig_resolution",
                    hint=f"{hint} Or have an authorized editor delete the items." if choices
                    else "Have an authorized editor delete the items, or change the request.")
            unconfirmed -= set(names)
        else:
            require(names == choices.get(choice), "BAD_TIME_SIG", "Rebar takes only signature edits, each paired with a rebar choice",
                    where="time_sig_resolution", hint=hint)
            unconfirmed = set()
    if not unconfirmed:
        return resolution[0] if resolution else None
    named = sorted(set(lost) | {section for names in choices.values() for section in names})
    affected = [{"section": section, "items": lost[section][0] if section in lost else [],
                 "choices": [c for c in _RESOLUTION_CHOICES if section in choices.get(c, [])]} for section in named]
    undeletable = f"Delete cannot run: some of the items are on {', '.join(sorted(blocked))}, which you may not write. " if blocked else ""
    ways = (f"{hint} If you don't resend, the song stays as it is." if choices else
            "Ask an authorized editor to take them away, or send the signatures alone, which rebar takes. The song stays as it is.")
    raise BandroomError("TIME_SIG_RESOLUTION_REQUIRED", "The new time signatures would leave items without a position",
                        where="time_sig_resolution", hint=f"{undeletable}{ways} See get_guide('structure').", affected=affected)


def _choices_hint(choices: dict[str, list[str]]) -> str:
    """How to resend a request with one of the choices that run on it (``_resolution_choices``)."""
    said = {
        "delete": "delete removes the listed items; what stays keeps its written bar, beat and tick, so it sounds at other times where a beat gets another length or a bar "
                  "before it gets shorter, and chords without beats share their bar anew",
        "rebar": "rebar redraws the barlines and keeps the sound",
    }
    return ("Resend the same request with time_sig_resolution making one choice for each section listed for it: "
            + "; ".join(f"{choice} for {', '.join(sections)} ({said[choice]})" for choice, sections in choices.items()) + ".")


# --- what is recorded --------------------------------------------------------------------------------------------------


def _moved_tags(state, opened, layout):
    return [f"Review tag {name} after rebar." for name in sorted(live_tags(state))
            if signature.tag_coverage(opened, state["tags"][name]["location"]) != signature.tag_coverage(layout, state["tags"][name]["location"])]


def rebar_import(state, revision, meters):
    """Keep the existing order, section ends and event ticks when adopting an overlay's time signatures."""
    work = clone(state)
    rewritten = signature.rebar(work, state["structure"]["sections"], set(meters), meters=meters)
    layout = song_layout(work)
    signature.in_song_order(work, layout)
    _refit_clips(work, layout, rewritten, revision=revision, author=None)
    payload = _recorded(state, work)
    hold(payload, "warnings", _moved_tags(state, song_layout(state), layout))
    return payload


def _refit_clips(state: dict[str, Any], layout: Layout, rewritten: set[tuple[str, str]], *, revision: int, author: str | None) -> None:
    """Every clip compiled on its section's grid as it is now, and those the change rewrote marked as its."""
    for track, by_section in sorted(state["clips"].items()):
        for name, entry in sorted(by_section.items()):
            if (track, name) in rewritten:
                entry.update({"revision": revision, **({"author": author} if author is not None else {})})
            entry.update(compiled_clip(layout, entry["clip"], where=clip_label(track, name)))


def compiled_clip(layout: Layout, clip: dict, *, where: str) -> dict:
    """A clip as the song keeps it: as written, with what its notes compile to."""
    compiled = layout.compile_clip(clip, where=where)
    return {"clip": clip, "compiled_hash": compiled.hash, "compiler": compiled.compiler}


def _recorded(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """What the event records of a change from ``before`` to ``after`` (``state._structure_set`` applies it)."""
    def differs(held: dict[str, Any], now: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
        return {field: now.get(field) for field in fields if held.get(field) != now.get(field)}

    out: dict[str, Any] = dict(after["structure"])
    clips: dict[str, dict[str, Any]] = {}
    for track, by_section in sorted(after["clips"].items()):
        for name, entry in sorted(by_section.items()):
            held = before["clips"].get(track, {}).get(name, {})
            if update := {key: value for key, value in entry.items() if held.get(key) != value}:
                clips.setdefault(track, {})[name] = update
    hold(out, "clips", clips)
    hold(out, "song_positions", differs(before["song"], after["song"], (*SONG_PLACED, TRACK_END)))
    for key, vocal, fields in (("track_positions", False, (*TRACK_PLACED, TRACK_END)), ("vocals", True, (*WORDS, "expression"))):
        hold(out, key, {name: changed for name, track in sorted(after["tracks"].items())
                        if is_vocal(track) == vocal and (changed := differs(before["tracks"][name], track, fields))})
    return out
