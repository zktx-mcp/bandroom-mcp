"""Compare written addresses on proposed grids, and rewrite them at fixed ticks on rebar."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from bandroom.core.layout import OCCURRENCE_POSITIONED, POSITION_FIELDS, beat_and_tick, clip_label, Layout, occurrence_position_key, packed_address, section_grid, selector_key, selector_text, set_form, setting_rows, signature_schedule, song_position_key, written_of
from bandroom.core.state import SONG_PLACED, TRACK_PLACED, hold, written_entry
from bandroom.core.tags import located
from bandroom.dsl.compile import clip_positions, rewrite_clip
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import Grid, TimeSig, chord_bars, chord_intervals, chord_text, chord_ticks, chords_timed, format_position, parse_position, position_numbers, position_ticks, shifted
from bandroom.errors import NotPlayedError
from bandroom.export.mix import section_lifts


@dataclass(frozen=True)
class Loss:
    section: str
    path: str
    field: str
    index: int
    track: str | None = None
    place: Place | None = None
    selector: tuple[str, str] | None = None


def position_parts(position: str) -> dict[str, int]:
    """A "bar:beat:tick" position as a stored address."""
    return packed_address(position_numbers(position))


def _replace_position(item: dict[str, Any], position: str) -> dict[str, Any]:
    address = position_parts(position)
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


def positioned_lists(state: dict[str, Any], payload: dict[str, Any] | None = None):
    payload = payload or {}
    for field in SONG_PLACED:
        if field in state["song"]:
            yield None, field, payload.get("song_positions", {}).get(field, state["song"][field])
    for track, data in sorted(state["tracks"].items()):
        for field in TRACK_PLACED:
            if field in data:
                yield track, field, payload.get("track_positions", {}).get(track, {}).get(field, data[field])


def find_losses(state: dict[str, Any], old: Layout, proposed: Layout, structure: dict, changed: set[str], copies: dict) -> list[Loss]:
    """Only grid differences count; both comparisons use the proposed lengths and order."""
    found = []
    for name in sorted(changed):
        before, after = old.grids[name], proposed.grids[name]
        for track, clips in sorted(state["clips"].items()):
            if entry := clips.get(copies.get(name, name)):
                for place, position in clip_positions(entry["clip"]):
                    if _position_valid(position, before) and not _position_valid(position, after):
                        found.append(Loss(name, f"{clip_label(track, name)}: {place.path} at {position}", place.field, place.index, track, place))
        for bar, chords in enumerate(chord_bars(structure["sections"][name].get("chords")), 1):
            if not chords_timed(chords):
                continue
            intervals = chord_intervals(chords, before.time_sig(bar).numerator)
            for i, (chord, start, _) in enumerate(intervals):
                if start >= after.time_sig(bar).numerator:
                    found.append(Loss(name, f"chords.{name}: bar {bar} chord[{i}] {chord}", "chords", i, place=Place("chords", bar)))
        for row in setting_rows(structure, name):
            selector = row["occurrence"]
            for field in OCCURRENCE_POSITIONED:
                for i, item in enumerate(row.get(field, [])):
                    if "bar" not in item:
                        continue
                    if grid_loses(before, after, item):
                        found.append(Loss(name, f"{selector_text(selector)}: {field}[{i}] at bar {item['bar']}", field, i, selector=selector_key(selector)))

    if not old.bars:
        return found
    old_grid, new_grid = old.song_grid, proposed.song_grid
    for track, field, entries in positioned_lists(state):
        for i, item in enumerate(entries):
            if item.get("not_played"):
                continue
            bar = item["bar"]
            name = proposed.occurrence_of.get(bar, proposed.occurrences[-1]).section
            if name in changed and grid_loses(old_grid, new_grid, item):
                path = f"{track}." if track else ""
                found.append(Loss(name, f"{path}{field}[{i}] at bar {bar}", field, i, track))
    return found


def delete_losses(state: dict, payload: dict, losses: list[Loss], settings: dict) -> dict:
    clip_places = defaultdict(set)
    indexes = defaultdict(set)
    for loss in losses:
        if loss.field == "chords":
            continue
        if loss.place is not None:
            clip_places[loss.track, loss.section].add(loss.place)
        else:
            indexes[loss.track, loss.selector, loss.field].add(loss.index)
    for track, field, entries in positioned_lists(state):
        if removed := indexes.get((track, None, field)):
            _record_positions(payload, track, field, [item for i, item in enumerate(entries) if i not in removed])
    for (_, selector, field), removed in indexes.items():
        if selector is not None:
            fields = settings[selector]
            hold(fields, field, [item for i, item in enumerate(fields[field]) if i not in removed])
    clips = {}
    for (track, section), places in clip_places.items():
        source = payload.get("copy_of", {}).get(section, section)
        clip = {**state["clips"][track][source]["clip"], "section": section}
        clips[track, section] = rewrite_clip(clip, lambda place, position: None if place in places else position)
    return clips


def _record_positions(payload: dict, track: str | None, field: str, entries: list) -> None:
    if track is None:
        payload.setdefault("song_positions", {})[field] = entries
    else:
        payload.setdefault("track_positions", {}).setdefault(track, {})[field] = entries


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
    whole, fraction = divmod(ticks, beat)
    return [TimeSig(whole, requested.denominator), *_short_bars(fraction, requested)]


def rebar_section(before: dict, after: dict, repeats: list[dict]) -> tuple[Grid, Grid]:
    """Redraw the source grid, pinning signature changes, end and repeat edges."""
    old = section_grid(before)
    end = old.bar_end(before["bars"])
    written_end = old.bar_end(written_of(before))
    desired = {old.bar_start(bar): time_sig for bar, time_sig in signature_schedule(after).items()}
    pins = {end, written_end, *desired}
    for repeat in repeats:
        pins.update((old.bar_start(repeat["from_bar"]), old.bar_end(repeat["to_bar"])))
    schedule: list[TimeSig] = []
    start, current = 0, desired[0]
    for pin in sorted(pins):
        whole, rest = divmod(pin - start, current.ticks_per_bar)
        schedule.extend([current] * whole)
        if rest:
            schedule.extend(_short_bars(rest, current))
        current = desired.get(pin, current)
        start = pin
    schedule.append(current)  # resume the requested signature after the last pin
    new = Grid(tuple(schedule))
    set_form(after, "bars", new.bars_in(end), new.bars_in(written_end))
    after["time_sig"] = str(schedule[0])
    changes = [{"bar": n, "time_sig": str(second)} for n, (first, second) in enumerate(zip(schedule, schedule[1:]), 2) if first != second]
    hold(after, "time_sig_changes", changes)

    saved = before.get("pedal_lifts", {})
    after["pedal_lifts"] = {
        "lift_ticks": sorted(set(saved.get("lift_ticks", [])) | set(section_lifts(before, old))),
        "end_tick": max(end, saved.get("end_tick", 0)),
    }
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


def rebar(state: dict, payload: dict, settings: dict, names: set[str]) -> dict:
    previous = state["structure"]["sections"]
    clips = {}
    for name in sorted(names):
        section = payload["sections"][name]
        rows = setting_rows(payload, name)
        repeats = [row["repeat_bars"] for row in rows if "repeat_bars" in row]
        old, new = rebar_section(previous[name], section, repeats)
        for row in rows:
            fields = settings[selector_key(row["occurrence"])]
            if "repeat_bars" in fields:
                repeat = fields["repeat_bars"]
                fields["repeat_bars"] = {**repeat, "from_bar": shifted(new.bars_in(old.bar_start(repeat["from_bar"])), 0, 1),
                                         "to_bar": new.bars_in(old.bar_end(repeat["to_bar"]))}
            for field in OCCURRENCE_POSITIONED:
                if field in fields:
                    fields[field] = sorted([
                        _replace_position(item, format_position(old.tick(item["bar"], *beat_and_tick(item)), new))
                        if "bar" in item else item for item in fields[field]
                    ], key=occurrence_position_key)
        for track, entries in state["clips"].items():
            if entry := entries.get(name):
                clip = entry["clip"]
                rewritten = rewrite_clip(clip, lambda place, position: format_position(position_ticks(position, old), new))
                if clip != rewritten:
                    clips[track, name] = rewritten

    return clips


def remap_song_positions(state: dict, payload: dict, before: Layout, after: Layout) -> None:
    """Keep played ticks and keep every silent entry at its written song address."""
    new_grid = after.song_grid

    for track, field, entries in positioned_lists(state):
        remapped = [
            {**item, "not_played": True} if (tick := before.played_tick(item)) is None
            else _replace_position(item, format_position(tick, new_grid))
            for item in entries
        ]
        remapped.sort(key=lambda item: (song_position_key(item), item.get("not_played", False)))
        if remapped != entries:
            _record_positions(payload, track, field, remapped)


def return_song_positions(state: dict, payload: dict, before: Layout, after: Layout) -> None:
    """Release entries kept by rebar when an ordinary edit reopens their written address."""
    for track, field, entries in positioned_lists(state, payload):
        if not any(item.get("not_played") for item in entries):
            continue
        # An instrument change can return only to a slot it has to itself.
        counts = Counter(map(song_position_key, entries)) if field == "instrument_changes" else {}
        updated = [
            written_entry(item)
            if item.get("not_played") and before.position_tick(item) is None and after.position_tick(item) is not None
            and counts.get(song_position_key(item), 1) == 1
            else item
            for item in entries
        ]
        if updated != entries:
            _record_positions(payload, track, field, updated)


def tag_coverage(state: dict, layout: Layout, location: dict | None) -> tuple:
    """The tick ranges of a tag relative to each written occurrence."""
    if location is None:
        return ()
    ranges = []
    for row in location["sections"]:
        found = located(state, layout, row)
        if found is None:
            return ()
        occurrence, first, last = found
        start = occurrence.rows[shifted(first, 1, 0)].start
        end = occurrence.rows[shifted(last, 1, 0)].end
        ranges.append((row["id"], row["occurrence"], shifted(start, occurrence.start_tick, 0), shifted(end, occurrence.start_tick, 0)))
    return tuple(ranges)
