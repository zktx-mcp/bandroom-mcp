"""Compare written addresses on proposed grids, and rewrite them at fixed ticks on rebar.

The functions that rewrite take the state a structure change is making, and change it in place."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from bandroom.core.layout import (
    POSITION_FIELDS, SECTION_MARKS, Layout, beat_and_tick, clip_label, is_closing, mark_key, packed_address, place_tick, section_grid, set_form, written_of,
)
from bandroom.core.state import KEPT_SILENT, SONG_PLACED, TRACK_END, TRACK_PLACED, hold, written_entry
from bandroom.core.tags import located
from bandroom.dsl.compile import clip_positions, rewrite_clip
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import Grid, TimeSig, chord_bars, chord_intervals, chord_text, chord_ticks, chords_timed, format_position, parse_position, parse_time_sig, position_numbers, position_ticks, shifted
from bandroom.errors import NotPlayedError


@dataclass(frozen=True)
class Loss:
    """Something a section's new time signatures take the place of away: the section, how the answers name the thing, and
    which it is: a note or point of a track's clip (``place``), a chord of a bar (``place`` its bar), one of the section's
    marks, or an entry the song or a track places in the section."""

    section: str
    path: str
    field: str
    index: int
    track: str | None = None
    place: Place | None = None


def _replace_position(item: dict[str, Any], position: str) -> dict[str, Any]:
    address = packed_address(position_numbers(position))  # type: ignore[arg-type]
    return {**{key: val for key, val in item.items() if key not in POSITION_FIELDS}, **address}


def grid_loses(before: Grid, after: Grid, item: dict[str, Any]) -> bool:
    """Whether a positioned entry's bar had its beat and tick on ``before`` and has lost them on ``after``."""
    beat, tick = beat_and_tick(item)
    return before.time_sig(item["bar"]).holds(beat, tick) and not after.time_sig(item["bar"]).holds(beat, tick)


def _position_valid(position: str, grid: Grid) -> bool:
    try:
        parse_position(position, grid)
    except NotPlayedError:
        return False
    return True


def positioned_lists(state: dict[str, Any]) -> Iterator[tuple[str | None, str, list[dict[str, Any]]]]:
    """Every list the song (None) and its tracks place at addresses in the sections; a track end as a list of the one."""
    for owner, held, fields in ((None, state["song"], SONG_PLACED), *((track, data, TRACK_PLACED) for track, data in sorted(state["tracks"].items()))):
        for field in fields:
            if field in held:
                yield owner, field, held[field]
        if TRACK_END in held:
            yield owner, TRACK_END, [held[TRACK_END]]


def keep_list(state: dict[str, Any], owner: str | None, field: str, entries: list[dict[str, Any]]) -> None:
    """Keep a list of ``positioned_lists`` as it is now."""
    hold(state["song"] if owner is None else state["tracks"][owner], field, next(iter(entries), None) if field == TRACK_END else entries)


def extend_sequences(state, sections, order):
    """Complete only an identified file stop when its own sequence gains bars. Never move closing events."""
    moved = {}
    for name, section in sections.items():
        if "file_stop" not in section:
            continue
        bar, _ = section["file_stop"]
        followed = "pattern" not in section and name in order and name != order[-1]
        if section["bars"] < bar or section["bars"] == bar and not followed:
            continue
        end = section_grid(section).bar_end(bar)
        del section["file_stop"]
        moved[section["id"]] = bar, format_position(end, section_grid(section))
    if not moved:
        return
    for owner, field, entries in list(positioned_lists(state)):
        if field in (TRACK_END, "file_events"):
            keep_list(state, owner, field, [
                _replace_position(item, target[1])
                if (target := moved.get(item["section"])) and not item.get(KEPT_SILENT) and is_closing(item, target[0])
                else item for item in entries])


def entry_label(owner: str | None, field: str, index: int, item: dict[str, Any], section: str) -> str:
    """How an entry of ``positioned_lists`` is named: "Lead.texts[2] at bar 9 of Verse", "track_end at bar 9 of Verse"."""
    return f"{f'{owner}.' if owner else ''}{field}{'' if field == TRACK_END else f'[{index}]'} at bar {item['bar']} of {section}"


def find_losses(state: dict[str, Any], before: dict[str, Grid], after: dict[str, Grid], changed: set[str]) -> list[Loss]:
    """What the new signatures of the sections ``changed`` take away: each entry stored at a place its section's grid had
    (``before``) and has no more (``after``), on the bars that play and past them alike."""
    found = []
    sections = state["structure"]["sections"]
    for name in sorted(changed):
        old, new = before[name], after[name]
        for track, clips in sorted(state["clips"].items()):
            if entry := clips.get(name):
                for place, position in clip_positions(entry["clip"]):
                    if _position_valid(position, old) and not _position_valid(position, new):
                        found.append(Loss(name, f"{clip_label(track, name)}: {place.path} at {position}", place.field, place.index, track, place))
        for bar, chords in enumerate(chord_bars(sections[name].get("chords")), 1):
            if not chords_timed(chords):
                continue
            for i, (chord, start, _) in enumerate(chord_intervals(chords, old.time_sig(bar).numerator)):
                if start >= new.time_sig(bar).numerator:
                    found.append(Loss(name, f"chords.{name}: bar {bar} chord[{i}] {chord}", "chords", i, place=Place("chords", bar)))
        for field in SECTION_MARKS:
            found += [Loss(name, f"{name}: {field}[{i}] at bar {item['bar']}", field, i)
                      for i, item in enumerate(sections[name].get(field, [])) if grid_loses(old, new, item)]
    names = {sections[name]["id"]: name for name in changed}
    for owner, field, entries in positioned_lists(state):
        for i, item in enumerate(entries):
            name = names.get(item["section"])
            if name is not None and not item.get(KEPT_SILENT) and grid_loses(before[name], after[name], item):
                found.append(Loss(name, entry_label(owner, field, i, item, name), field, i, owner))
    return found


def delete_losses(state: dict[str, Any], losses: list[Loss]) -> dict[tuple[str, str], set[Place]]:
    """Take away what was lost, but chords (``resize_chords``). Gives the places taken out of each clip."""
    clip_places: dict[tuple[str, str], set[Place]] = defaultdict(set)
    marks: dict[tuple[str, str], set[int]] = defaultdict(set)
    entries_of: dict[tuple[str | None, str], set[int]] = defaultdict(set)
    for loss in losses:
        if loss.field == "chords":
            continue
        if loss.place is not None:
            clip_places[loss.track, loss.section].add(loss.place)  # type: ignore[index]
        elif loss.field in SECTION_MARKS:
            marks[loss.section, loss.field].add(loss.index)
        else:
            entries_of[loss.track, loss.field].add(loss.index)
    for owner, field, entries in list(positioned_lists(state)):
        if removed := entries_of.get((owner, field)):
            keep_list(state, owner, field, [item for i, item in enumerate(entries) if i not in removed])
    for (section, field), removed in marks.items():
        fields = state["structure"]["sections"][section]
        hold(fields, field, [item for i, item in enumerate(fields.get(field, [])) if i not in removed])
    for (track, section), places in clip_places.items():
        entry = state["clips"][track][section]
        entry["clip"] = rewrite_clip(entry["clip"], lambda place, position: None if place in places else position)
    return dict(clip_places)


def resize_chords(section: dict, before: Grid, after: Grid, removed: dict[int, set[int]]) -> None:
    """Keep timed chord starts in their bars and let the last chord fill the new bar."""
    if "chords" not in section:
        return
    chart = chord_bars(section["chords"])
    for bar, tokens in enumerate(chart, 1):
        beats = after.time_sig(bar).numerator
        if not chords_timed(tokens) or before.time_sig(bar).numerator == beats:
            continue
        intervals = chord_intervals(tokens, before.time_sig(bar).numerator)
        kept = [(name, start) for i, (name, start, _) in enumerate(intervals) if i not in removed.get(bar, ())]
        chart[shifted(bar, 1, 0)] = _timed_bar(kept, beats, exact=True)
    section["chords"] = chord_text(chart)


def _short_bars(ticks: int, requested: TimeSig) -> list[TimeSig]:
    """Represent a remainder in the requested beat unit or in exact shorter units."""
    beat = requested.ticks_per_beat
    if ticks % beat == 0:
        return [TimeSig(ticks // beat, requested.denominator)]
    for denominator in TimeSig.DENOMINATORS:
        unit = TimeSig(1, denominator).ticks_per_beat
        if ticks % unit == 0 and ticks // unit <= TimeSig.MAX_NUMERATOR:
            return [TimeSig(ticks // unit, denominator)]
    return [TimeSig(requested.numerator, requested.denominator, ticks)]


def rebar_section(before: dict, after: dict, meters=None) -> tuple[Grid, Grid]:
    """Redraw the section's grid with the signatures ``after`` asks for, its changes, the end of what plays and the end of
    what is written each staying at its tick. What a change says of the metronome click goes on with it."""
    old = section_grid(before)
    end, written_end = old.bar_end(before["bars"]), old.bar_end(written_of(before))
    desired: dict[int, tuple[TimeSig, Any]] = {0: (parse_time_sig(after["time_sig"]), None)}
    desired.update({old.bar_start(change["bar"]): (parse_time_sig(change["time_sig"]), change.get("metronome")) for change in after.get("time_sig_changes", [])})
    if meters:
        desired = {at: (sig, click) for at, (sig, click, _) in meters.items()}
        hold(after, "meter_event", meters[0][2])
        hold(after, "metronome", desired[0][1])
    schedule: list[tuple[TimeSig, Any]] = []
    start, (current, click) = 0, desired[0]
    stop = old.bar_end(before["file_stop"][0]) if "file_stop" in before else None
    for pin in sorted({end, written_end, *desired}):
        whole, rest = divmod(pin - start, current.ticks_per_bar)
        schedule.extend([(current, click)] * whole)
        if rest:
            if meters or pin == stop:
                schedule.append((TimeSig(current.numerator, current.denominator, rest), click))
            else:
                schedule.extend((short, click) for short in _short_bars(rest, current))
        current, click = desired.get(pin, (current, click))
        start = pin
    schedule.append((current, click))  # resume the requested signature after the last pin
    new = Grid(tuple(signature for signature, _ in schedule))
    set_form(after, new.bars_in(end), new.bars_in(written_end))
    after["time_sig"] = str(schedule[0][0])
    after.pop("file_stop", None)
    cuts = []
    for i, (sig, _) in enumerate(schedule, 1):
        if sig.length is not None:
            if new.bar_end(i) == stop:
                after["file_stop"] = [i, sig.length]
            else:
                cuts.append([i, sig.length])
    hold(after, "partial_bars", cuts)
    if meters:
        changes = [{"bar": new.bars_in(at) + 1, "time_sig": str(sig), **({"metronome": click} if click else {}),
                    **({"meter_event": placement} if placement else {})}
                   for at, (sig, click, placement) in sorted(meters.items()) if at]
    else:
        # Rebar moves barlines, not the imported declarations, including one exactly at the final tick.
        placements = {old.bar_start(row["bar"]): row["meter_event"] for row in after.get("time_sig_changes", []) if "meter_event" in row}
        changes = []
        for n, (previous, (signature, click)) in enumerate(zip(schedule, schedule[1:]), 2):
            placement = placements.get(new.bar_start(n))
            if placement or previous != (signature, click):
                changes.append({"bar": n, "time_sig": str(signature), **({"metronome": click} if click else {}),
                                **({"meter_event": placement} if placement else {})})
    hold(after, "time_sig_changes", changes)
    if before.get("chords"):
        after["chords"] = _rebar_chords(before["chords"], old, new)
    return old, new


def _timed_bar(starts: list[tuple[str, Fraction]], beats: int, *, exact: bool = False) -> list[str]:
    if len(starts) < 2:
        return [name for name, _ in starts]
    scale = 100_000
    while True:
        offsets = [(start * scale + Fraction(1, 2)) // 1 for _, start in starts] + [beats * scale]
        if all(first < second for first, second in zip(offsets, offsets[1:])) and (not exact or all(start * scale == offset for (_, start), offset in zip(starts, offsets))):
            break
        scale *= 10
    out = []
    for (name, _), first, second in zip(starts, offsets, offsets[1:]):
        whole, part = divmod(second - first, scale)
        fraction = f"{part:0{len(str(scale)) - 1}d}".rstrip("0") if part else ""
        out.append(f"{name}:{whole}" + (f".{fraction}" if fraction else ""))
    return out


def _rebar_chords(text: str, old: Grid, new: Grid) -> str:
    intervals = []
    for bar, tokens in enumerate(chord_bars(text), 1):
        at = old.bar_start(bar)
        for name, first, last in chord_ticks(tokens, old.time_sig(bar)):
            intervals.append((name, shifted(first, 0, at), shifted(last, 0, at)))
    song = []
    for bar in range(1, shifted(new.bars_in(intervals[-1][2] - 1), 0, 1) + 1):
        start, end = new.bar_start(bar), new.bar_end(bar)
        sig = new.time_sig(bar)
        starts = [(name, Fraction(shifted(max(start, first), start, 0), sig.ticks_per_beat)) for name, first, last in intervals if first < end and last > start]
        if intervals[-1][2] < end:
            starts.append(("N.C.", Fraction(shifted(intervals[-1][2], start, 0), sig.ticks_per_beat)))
        song.append([] if len(starts) == 1 and starts[0][0] == "N.C." else _timed_bar(starts, sig.numerator))
    return chord_text(song)


def rebar(state: dict[str, Any], before: dict[str, dict[str, Any]], names: set[str], *, meters=None) -> set[tuple[str, str]]:
    """Redraw the barlines of the sections ``names``, everything written in them staying at its tick (``before``: the
    sections as they were). An entry of the song or a track that plays nowhere, past the bars its section plays or in a
    section out of the order, keeps the address it was written at and stays silent there (``KEPT_SILENT``). Gives the
    clips rewritten."""
    rewritten = set()
    for name in sorted(names):
        bars = before[name]["bars"] if name in state["structure"]["order"] else 0  # how many of its bars played (a rebar leaves the order as it is)
        section = state["structure"]["sections"][name]
        old, new = rebar_section(before[name], section, meters[name] if meters else None)
        for field in SECTION_MARKS:
            if field in section:
                section[field] = sorted([_replace_position(item, format_position(old.tick(item["bar"], *beat_and_tick(item)), new)) for item in section[field]], key=mark_key)
        for track, entries in state["clips"].items():
            if entry := entries.get(name):
                clip = rewrite_clip(entry["clip"], lambda place, position: format_position(position_ticks(position, old), new))
                if clip != entry["clip"]:
                    entry["clip"] = clip
                    rewritten.add((track, name))
        for owner, field, entries in list(positioned_lists(state)):
            keep_list(state, owner, field, [
                _rebarred(item, old, bars, new, closing=field in (TRACK_END, "file_events")) if item["section"] == section["id"] else item for item in entries])
    return rewritten


def _rebarred(item: dict[str, Any], old: Grid, bars: int, new: Grid, *, closing: bool) -> dict[str, Any]:
    if item.get(KEPT_SILENT):
        return item
    tick = place_tick(old, bars, item, closing=closing) if bars else None
    return {**item, KEPT_SILENT: True} if tick is None else _replace_position(item, format_position(tick, new))


def reopen(state: dict[str, Any], before: Layout, after: Layout) -> None:
    """Let the entries a rebar left silent play again where this change opens the address they were written at: the song
    had no such place ``before`` and has it ``after``."""
    for owner, field, entries in list(positioned_lists(state)):
        closing = field in (TRACK_END, "file_events")
        keep_list(state, owner, field, [
            written_entry(item) if item.get(KEPT_SILENT) and before.position_tick(item, closing=closing) is None
            and after.position_tick(item, closing=closing) is not None else item for item in entries])


def in_song_order(state: dict[str, Any], layout: Layout) -> None:
    """Put every list the song and its tracks place in the sections in the order the song plays them."""
    for owner, field, entries in list(positioned_lists(state)):
        keep_list(state, owner, field, layout.in_order(entries))


def tag_coverage(layout: Layout, location: dict | None) -> tuple:
    """The tick ranges a tag covers, each from the start of its section."""
    if location is None:
        return ()
    ranges = []
    for row in location["sections"]:
        found = located(layout, row)
        if found is None:
            return ()
        section, first, last = found
        ranges.append((section.id, section.grid.bar_start(first), section.grid.bar_end(last)))
    return tuple(ranges)
