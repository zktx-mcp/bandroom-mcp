"""Compare written addresses on proposed grids, and rewrite them at fixed ticks on rebar."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from bandroom.core.layout import OCCURRENCE_POSITIONED, Layout, address_tick, occurrence_position_key, section_grid, selector_text, setting_rows, song_position_key, written_bars
from bandroom.core.state import SONG_PLACED, TRACK_PLACED, written_entry
from bandroom.dsl.automation import CURVE_KEYS
from bandroom.dsl.compile import clip_positions
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import Grid, TimeSig, chord_bars, chord_beats, chord_intervals, chord_text, format_position, parse_position, parse_time_sig, position_ticks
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
    bar, beat, tick = map(int, position.split(":"))
    return {"bar": bar, **({"beat": beat} if beat != 1 else {}), **({"tick": tick} if tick else {})}


def _replace_position(item: dict[str, Any], position: str) -> dict[str, Any]:
    address = position_parts(position)
    return {**{key: val for key, val in item.items() if key not in ("bar", "beat", "tick")}, **address}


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
                        found.append(Loss(name, f"{track}@{name}: {place.path} at {position}", place.field, place.index, track, place))
        for bar, chords in enumerate(chord_bars(structure["sections"][name].get("chords")), 1):
            if len(chords) < 2 or chord_beats(chords[0]) is None:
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
                    first, second = before.time_sig(item["bar"]), after.time_sig(item["bar"])
                    if address_tick(0, first, item) is not None and address_tick(0, second, item) is None:
                        found.append(Loss(name, f"{selector_text(selector)}: {field}[{i}] at bar {item['bar']}", field, i, selector=next(iter(selector.items()))))

    if not old.bars:
        return found
    old_grid, new_grid = old.song_grid(), proposed.song_grid()
    sections = {bar.number: occurrence.section for occurrence in proposed.occurrences for bar in occurrence.rows}
    for track, field, entries in positioned_lists(state):
        for i, item in enumerate(entries):
            if item.get("not_played"):
                continue
            bar = item["bar"]
            name = sections.get(bar, proposed.occurrences[-1].section)
            if name in changed and address_tick(0, old_grid.time_sig(bar), item) is not None and address_tick(0, new_grid.time_sig(bar), item) is None:
                path = f"{track}." if track else ""
                found.append(Loss(name, f"{path}{field}[{i}] at bar {bar}", field, i, track))
    return found


def rewrite_clip(clip: dict[str, Any], transform) -> dict[str, Any]:
    """Map note and curve point positions, dropping any selected items and empty curves."""
    def notes():
        for i, note in enumerate(clip["notes"]):
            position = transform(Place("notes", i), note["position"])
            if position is not None:
                yield note if position == note["position"] else {**note, "position": position}

    def curve(field, index, source):
        points = []
        for i, (position, *value) in enumerate(source["points"]):
            at = transform(Place(field, index, i), position)
            if at is not None:
                points.append([at, *value])
        return {**source, "points": points} if points else None

    out = {**clip, "notes": list(notes())}
    for field in CURVE_KEYS:
        if field in clip:
            curves = [changed for i, source in enumerate(clip[field]) if (changed := curve(field, i, source))]
            if curves or not clip[field]:
                out[field] = curves
            else:
                out.pop(field)
    for field in ("bend", "pressure"):
        if clip.get(field) is not None:
            changed = curve(field, None, clip[field])
            if changed:
                out[field] = changed
            else:
                out.pop(field)
    return out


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
            entries = [item for i, item in enumerate(fields[field]) if i not in removed]
            if entries:
                fields[field] = entries
            else:
                fields.pop(field)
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
        if len(tokens) < 2 or chord_beats(tokens[0]) is None or before.time_sig(bar).numerator == beats:
            continue
        intervals = chord_intervals(tokens, before.time_sig(bar).numerator)
        kept = [(name, start) for i, (name, start, _) in enumerate(intervals) if i not in removed.get(bar, ())]
        chart[bar - 1] = _timed_bar(kept, beats, exact=True)
    section["chords"] = chord_text(chart)


def _short_bars(ticks: int, requested: TimeSig) -> list[TimeSig]:
    """Represent a remainder in the requested beat unit or in exact shorter units."""
    beat = requested.ticks_per_beat
    if ticks % beat == 0:
        return [TimeSig(ticks // beat, requested.denominator)]
    for denominator in (1, 2, 4, 8, 16, 32, 64, 128):
        unit = TimeSig(1, denominator).ticks_per_beat
        if ticks % unit == 0 and ticks // unit <= 255:
            return [TimeSig(ticks // unit, denominator)]
    whole, fraction = divmod(ticks, beat)
    return [TimeSig(whole, requested.denominator), *_short_bars(fraction, requested)]


def rebar_section(before: dict, after: dict, repeats: list[dict]) -> tuple[Grid, Grid]:
    """Redraw the source grid, pinning signature changes, end and repeat edges."""
    old = section_grid(before)
    end = old.bar_start(before["bars"] + 1)
    written_end = old.bar_start(written_bars(before) + 1)
    desired = {0: parse_time_sig(after["time_sig"])}
    desired.update({old.bar_start(row["bar"]): parse_time_sig(row["time_sig"]) for row in after.get("time_sig_changes", [])})
    pins = {end, written_end, *desired}
    for repeat in repeats:
        pins.update((old.bar_start(repeat["from_bar"]), old.bar_start(repeat["to_bar"] + 1)))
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
    after["bars"] = new.bars_in(end)
    after.pop("written_bars", None)
    if written_end > end:
        after["written_bars"] = new.bars_in(written_end)
    after["time_sig"] = str(schedule[0])
    changes = [{"bar": n, "time_sig": str(second)} for n, (first, second) in enumerate(zip(schedule, schedule[1:]), 2) if first != second]
    if changes:
        after["time_sig_changes"] = changes
    else:
        after.pop("time_sig_changes", None)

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
        signature = old.time_sig(bar)
        at, unit = old.bar_start(bar), signature.ticks_per_beat
        for name, first, last in chord_intervals(tokens, signature.numerator):
            intervals.append((name, at + first * unit, at + last * unit))
    song = []
    for bar in range(1, new.bars_in(intervals[-1][2] - 1) + 2):
        start, end = new.bar_start(bar), new.bar_start(bar + 1)
        sig = new.time_sig(bar)
        starts = [(name, Fraction(max(start, first) - start, sig.ticks_per_beat)) for name, first, last in intervals if first < end and last > start]
        if intervals[-1][2] < end:
            starts.append(("N.C.", Fraction(intervals[-1][2] - start, sig.ticks_per_beat)))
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
            fields = settings[next(iter(row["occurrence"].items()))]
            if "repeat_bars" in fields:
                repeat = fields["repeat_bars"]
                fields["repeat_bars"] = {**repeat, "from_bar": new.bars_in(old.bar_start(repeat["from_bar"])) + 1,
                                         "to_bar": new.bars_in(old.bar_start(repeat["to_bar"] + 1))}
            for field in OCCURRENCE_POSITIONED:
                if field in fields:
                    fields[field] = sorted([
                        _replace_position(item, format_position(old.bar_start(item["bar"]) + (item.get("beat", 1) - 1) * old.time_sig(item["bar"]).ticks_per_beat + item.get("tick", 0), new))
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
    new_grid = after.song_grid()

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
    sections = {section["id"]: name for name, section in state["structure"]["sections"].items()}
    ranges = []
    for row in location["sections"]:
        occurrences = layout.of(sections.get(row["id"]))
        if row["occurrence"] > len(occurrences):
            return ()
        occurrence = occurrences[row["occurrence"] - 1]
        if row["from_bar"] > occurrence.bars:
            return ()
        start = occurrence.rows[row["from_bar"] - 1].start
        end = occurrence.rows[min(row["to_bar"], occurrence.bars) - 1].end
        ranges.append((row["id"], row["occurrence"], start - occurrence.start_tick, end - occurrence.start_tick))
    return tuple(ranges)
