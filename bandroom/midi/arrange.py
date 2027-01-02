"""Place the decoded score on a new or existing section grid. Positions move by quarter note, never by bar index."""

from bandroom.core.inputs import name_key, require_owner
from bandroom.core.layout import (
    POSITION_FIELDS, SECTION_MARKS, beat_and_tick, layout_of, mark_key, mark_tick, packed_address, position_key, song_layout,
)
from bandroom.core.state import SONG_PLACED, TRACK_END, TRACK_PLACED, clone, hold, next_track_id
from bandroom.core.structure import marks_written, rebar_import, structure_set
from bandroom.dsl.parse import PPQ, format_position, parse_position, parse_time_sig, position_at, position_ticks, tick_number
from bandroom.jsonutil import tick_value
from bandroom.errors import require
from bandroom.export.tempo import arrival_alone, effective_marks, key_events, signature_click, signature_events, tempo_before, tempo_between, tempo_events, time_map
from bandroom.spans import value_at
from bandroom.midi.numbers import TEMPO_META
from bandroom.midi.read import map_value
from bandroom.midi.score import label


def _at(section, entry):
    return section.song_tick(section.grid.tick(entry["bar"], *beat_and_tick(entry)))


def _place(layout, tick):
    section = layout.section_of[min(layout.total_bars, layout.song_grid.bars_in(tick) + 1)]
    return section, tick - section.start_tick


def _address(location, entry):
    section, local = location
    moved = {key: value for key, value in entry.items() if key not in POSITION_FIELDS}
    if "section" in entry:
        moved["section"] = section.name
    return section, {**moved, **packed_address(position_at(local, section.grid))}


def _move_entries(owner, fields, old, locate):
    def move(entry):
        section = old.by_name[entry["section"]]
        return _address(locate(section, _at(section, entry)), entry)[1]

    for field in fields:
        if field in owner:
            owner[field] = [move(e) for e in owner[field]]
    if TRACK_END in owner:
        owner[TRACK_END] = move(owner[TRACK_END])


def _clips(part, old, locate, step, aligned):
    clips = {}
    for source in part["clips"]:
        section = old.by_name[source["section"]]

        def place(pos, note=None):
            tick = position_ticks(pos, section.grid)
            if step and note:
                whole, rest = divmod(tick, step)
                later = (whole + 1) * step
                tick = later if rest * 2 >= step and later < section.ticks and later + tick_number(note["duration"]) <= section.ticks else whole * step
            start = section.song_tick(tick)
            target, local = locate(section, start)
            if note is not None and aligned:
                end = aligned(start + tick_number(note["duration"]))
                note["duration"] = tick_value(end - target.song_tick(local))
            clip = clips.setdefault(target.name, {"kind": "notes", "section": target.name, "notes": []})
            return clip, format_position(local, target.grid)

        for note in source["notes"]:
            clip, pos = place(note["position"], note)
            clip["notes"].append({**note, "position": pos})
        for field, curves in source.items():
            if field in ("kind", "section", "notes"):
                continue
            for curve in curves:
                split = {}
                for position, *values in curve["points"]:
                    clip, pos = place(position)
                    if clip["section"] not in split:
                        piece = {**curve, "points": []}
                        clip.setdefault(field, []).append(piece)
                        split[clip["section"]] = piece["points"]
                    split[clip["section"]].append([pos, *values])
    part["clips"] = list(clips.values())


def _split(state, revision, author, change, source):
    """Sections supplied in song order. Carry the source meter through each cut, including incomplete bars."""
    rows = change["sections"]
    given = {"sections": rows, "order": [row.get("name") for row in rows]}
    _, checked, _ = structure_set(state, revision, author, given)
    start = 1
    patterns = "pattern" in source.sections[0].data
    require(not patterns or len(rows) == len(source.sections), "BAD_SECTION", "Give one section per independent pattern.", where="sections")
    for index, row in enumerate(rows):
        bars = checked["sections"][row["name"]]["bars"]
        first = source.sections[index] if patterns else source.sections[0]
        if patterns:
            start = first.start_bar
            require(bars >= first.bars, "IMPORT_LENGTH", f"{first.name} needs {first.bars} bars.", where="sections")
        row.setdefault("marker", "")
        for key in ("pattern", "meter_event"):
            if key in first.data and start == first.start_bar:
                row[key] = first.data[key]
        row.setdefault("time_sig", str(source.song_grid.time_sig(start)))
        if "metronome" in first.data:
            row.setdefault("metronome", first.data["metronome"])
        # A pattern is a sequence in itself. Only a non-pattern sequence can continue into another row.
        ends_sequence = patterns or index == len(rows) - 1
        changes = []
        for change_at in first.data.get("time_sig_changes", []):
            bar = change_at["bar"] + first.start_bar - 1
            if bar <= start:
                if "metronome" in change_at:
                    row["metronome"] = change_at["metronome"]
                if bar == start:
                    row["meter_event"] = change_at["meter_event"]
            elif bar < start + bars or (ends_sequence and bar == start + bars == first.end_bar + 1):
                changes.append({**change_at, "bar": bar - start + 1})
        if changes:
            row.setdefault("time_sig_changes", changes)
        for number, length in first.data.get("partial_bars", []):
            bar = first.start_bar + number - start
            if 1 <= bar <= bars:
                row.setdefault("partial_bars", []).append([bar, length])
        if stop := first.data.get("file_stop"):
            bar = first.start_bar + stop[0] - start
            if 1 <= bar <= bars:
                row["file_stop"] = [bar, stop[1]]
        start += bars
    require(start > source.total_bars, "IMPORT_LENGTH", f"The file needs {source.total_bars} bars.", where="sections")
    _, result, _ = structure_set(state, revision, author, given, imported=True)
    return result


def _maps(state, layout, end, key_start, written_keys):
    """Compare effective changes, without discarding the individual file marks that produced them."""
    points = {
        "tempo": [(tick, micros) for tick, _, micros, _ in time_map(state, layout).changes],
        "meter": [(tick, str(sig), click) for tick, sig, click, _, _ in effective_marks(signature_events(state, layout))],
    }
    if key_start is not None:
        keys = [(tick, key) for tick, key, _ in effective_marks(written_keys)]
        points["key"] = [(key_start, value_at(keys, key_start)), *((t, k) for t, k in keys if t > key_start)]
    return {key: [point for i, point in enumerate(rows) if point[0] < end and (not i or point[1:] != rows[i - 1][1:])]
            for key, rows in points.items()}


def _fits(current, end):
    if end > current.end:
        bars = current.song_grid.bars_in(end)
        needed = bars + (current.song_grid.bar_start(bars + 1) < end)
        require(False, "IMPORT_LENGTH", f"The file needs {needed} bars on this grid. The song plays {current.total_bars}.",
                where="path", hint="Extend the structure first.")


def _overlay(state, revision, change, source):
    """The resulting structure and the tick from which to adopt file keys, or None to keep the song's."""
    current = song_layout(state)
    _fits(current, source.end)
    file_keys = key_events(change, source, as_written=True)
    key_start = next((at for at, _, origin in file_keys
                      if origin and origin[0] in ("key_changes", "file_events") and at < source.end), None)
    song_keys = key_events(state, current, as_written=True) if key_start is not None else []
    existing = _maps(state, current, source.end, key_start, song_keys)
    incoming = _maps(change, source, source.end, key_start, file_keys)
    units = {"tempo": "microseconds per quarter", "meter": "signature and click", "key": "written key"}
    differences = []
    for key in incoming:
        if incoming[key] != existing[key] and not change[key]:
            left, right = existing[key], incoming[key]
            i = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))
            differences.append(f"{key} (tick, {units[key]}): song {left[i:i+1]}, file {right[i:i+1]}")
    require(not differences, "IMPORT_CONFLICT", "Maps differ. " + ". ".join(differences), where="path",
            hint='Give "song" or "file" for each differing map. File replaces changes before the end of the imported passage only.')
    # Matching keys let the file supply its declarations where the song has none.
    # Only an explicit file choice may replace the song's own marks, including raw ones.
    if change["key"] == "song" or change["key"] is None and any(
        origin and origin[0] != "implicit" and key_start <= at < source.end for at, _, origin in song_keys
    ):
        key_start = None
    if change["meter"] != "file" or not incoming["meter"]:
        return clone(state["structure"]), key_start
    meters = {}
    signatures = signature_events(change, source)
    for section in current.sections:
        if section.start_tick >= source.end:
            break
        events = {}
        for at, sig, click, placement, _ in signatures:
            if at >= section.end_tick:
                break
            local = max(0, at - section.start_tick)
            events[local] = (parse_time_sig(str(sig)), click, placement if at >= section.start_tick else None)
        # Keep later written meters at their original ticks, including a change exactly at the join.
        for mark in section.data.get("time_sig_changes", []):
            local = section.grid.bar_start(mark["bar"])
            if section.song_tick(local) >= source.end:
                click = signature_click(state, section, mark)
                events[local] = parse_time_sig(mark["time_sig"]), click, mark.get("meter_event")
        meters[section.name] = events
    return rebar_import(state, revision, meters), key_start


def _replace_span(state, section, field, start, end):
    """Remove only the song instructions in the adopted span. Later instructions stay at their original ticks."""
    data = section.data
    if start <= section.start_tick < end:
        data.pop("bpm" if field == "tempo_map" else "key", None)
    kept = []
    for mark in data.get(field, []):
        local = mark_tick(section.grid, section.bars, mark)
        if local is None or not start <= section.song_tick(local) < end:
            kept.append(mark)
    if field == "tempo_map" and section.start_tick < end < section.end_tick and any(m.get("ramp") or "from" in m for m in data.get(field, [])):
        # A ramp crossing the boundary keeps its old continuation, without reaching back into the imported passage.
        old = song_layout(state)
        before = old.by_name[section.name]
        local = end - section.start_tick
        _, later = tempo_between(before, tempo_before(state, old, section.name), local, before.ticks)
        kept = [m for m in kept if mark_tick(section.grid, section.bars, m) is None]
        for at, mark in later:
            if at == 0 and mark.get("ramp") and "from" not in mark:
                mark = {**mark, **arrival_alone(mark)}
            kept.append({**packed_address(position_at(local + at, section.grid)), **mark})
    hold(data, field, kept)


def _overlay_file_marks(state, change, structure, source, target, key_start, author):
    """Apply the same map choice to raw declarations, respecting the owner of any existing list it edits."""
    def replaced(entry, layout, incoming):
        kind = entry.get("meta")
        if map_value(kind, entry.get("data", ())) is None:
            return False
        at = layout.played_tick(entry, closing=True)
        if at is None:
            return False
        if at >= source.end:
            return incoming
        if kind == TEMPO_META:
            return (change["tempo"] == "file") != incoming
        return (key_start is not None and at >= key_start) != incoming

    for part in change["tracks"]:
        if "file_events" in part:
            hold(part, "file_events", [e for e in part["file_events"] if not replaced(e, source, True)])
    for name, owner in [(None, state["song"]), *state["tracks"].items()]:
        if "file_events" not in owner:
            continue
        update = structure.get("song_positions", {}) if name is None else structure.get("track_positions", {}).get(name, {})
        entries = update.get("file_events", owner["file_events"]) or []
        kept = [e for e in entries if not replaced(e, target, False)]
        if len(kept) != len(entries):
            if name is not None:
                require_owner(author, name, owner, person_may=True)
                update = structure.setdefault("track_positions", {}).setdefault(name, {})
            else:
                update = structure.setdefault("song_positions", {})
            update["file_events"] = kept or None


def _marks(state, change, source, structure, target, overlay, key_start, locate):
    for field in SECTION_MARKS:
        is_tempo = field == "tempo_map"
        start = 0 if is_tempo else key_start
        if overlay and (start is None or is_tempo and change["tempo"] != "file"):
            continue
        rows = {}
        for section in source.sections:
            for mark in section.data.get(field, []):
                dest, moved = _address(locate(section, _at(section, mark)), mark)
                rows.setdefault(dest.name, []).append(moved)
        if overlay:
            events = tempo_events if is_tempo else key_events
            for at, value, origin in events(change, source):
                if origin and origin[0] == "implicit" and at and start <= at < source.end:
                    dest, moved = _address(_place(target, at), {"bpm" if is_tempo else "key": value})
                    rows.setdefault(dest.name, []).append(moved)
        for section in target.sections:
            data = structure["sections"][section.name]
            given = rows.get(section.name, [])
            if overlay and section.start_tick < source.end and section.end_tick > start:
                _replace_span(state, section, field, start, source.end)
            if given:
                imported = marks_written(section.name, data, field, given, [], set(), where=field)
                data[field] = sorted([*data.get(field, []), *imported], key=mark_key)


def arrange_parts(state, change, selected):
    """A composed file has only the retained track groups. Common maps never create instrument tracks."""
    overlay = bool(state["structure"])
    independent = not overlay and change["midi_file"]["format"] == 2
    # Only the song's own track shares group zero. Each other MTrk creates at least one
    # editing track, so the new groups fit within the IDs this import consumes.
    numbers = {} if overlay or independent else {0: 0}
    following = next_track_id(state)
    for part in change["tracks"]:
        source = part["file_track"]
        if source not in numbers:
            numbers[source] = following
            following += 1
        part["file_track"] = numbers[source]
    for row in change["structure"]["sections"]:
        if independent:
            row["pattern"] = numbers[row["pattern"]]
        conductor = row["pattern"] if independent else 0
        for entry in [row, *row.get("time_sig_changes", [])]:
            if mark := entry.get("meter_event"):
                mark["file_track"] = conductor if selected is not None else numbers.get(mark["file_track"], conductor)
        for field in SECTION_MARKS:
            marks = row.get(field, [])
            if selected is not None and not independent and marks:
                # A selection adopts the effective common value at each tick. The complete occurrences
                # of excluded parts remain in the original file.
                marks = effective_marks(marks, position_key)
                row[field] = marks
            move_tempo = field == "tempo_map" and (overlay or selected is not None)
            previous = {}
            for mark in marks:
                number = conductor if move_tempo else numbers.get(mark["file_track"], conductor)
                mark["file_track"] = number
                # Full overlays retain every event even when several tracks contribute to the conductor.
                key = number, position_key(mark)
                if key in previous:
                    mark["tick_order"] = max(mark["tick_order"], previous[key] + 1)
                previous[key] = mark["tick_order"]
    if extra := change["midi_file"].get("extensions"):
        change["midi_file"]["extensions"] = {str(numbers[int(k)]) if k.isdigit() else k: v for k, v in extra.items()
                                              if not k.isdigit() or int(k) in numbers}


def source_layout(change):
    rows = change["structure"]["sections"]
    return layout_of({"sections": {r["name"]: {**r, "id": r["name"]} for r in rows}, "order": change["structure"]["order"]})


def _alignment(state, change, source, origin):
    """Only a declared transcription has an elapsed-time origin. Convert absolute positions before locating sections."""
    current = song_layout(state)
    start = parse_position(origin, current.song_grid, where="transcription_origin")
    require(start < current.end, "BAD_POSITION", "Choose a position in the song.", where="transcription_origin")
    song = time_map(state, current)
    incoming = time_map(change, source)
    zero = song.exact_seconds(start)

    def aligned(tick):
        return round(song.tick(zero + incoming.exact_seconds(tick)))

    _fits(current, aligned(source.end))
    change.setdefault("warnings", []).append(
        f"Transcription placed at song {origin} ({float(zero):.9g} seconds). Each position was rounded to the nearest "
        f"whole score tick ({PPQ} per quarter), including note starts and ends separately. The song keeps its maps.")
    return aligned


def arrange(state, revision, author, change):
    overlay = bool(state["structure"])
    require(not overlay or change["sections"] is None, "IMPORT_CONFLICT", "The current song already has sections.", where="sections")
    source = source_layout(change)
    key_start = None
    aligned = None
    if overlay:
        if change.get("transcription_origin") is not None:
            aligned = _alignment(state, change, source, change["transcription_origin"])
            structure = clone(state["structure"])
        else:
            structure, key_start = _overlay(state, revision, change, source)
        incoming = change.pop("midi_file")
        header = state["song"].get("midi_file", {})
        if "chunks" in incoming and "chunks" not in header:
            change["midi_file"] = {**header, **{k: incoming[k] for k in ("chunks", "embedded") if k in incoming}}
    elif change["sections"] is not None:
        structure = _split(state, revision, author, change, source)
    else:
        _, structure, _ = structure_set(state, revision, author, change["structure"], imported=True)
    destination = layout_of(structure)
    # A longer independent pattern changes the next pattern's song start, never its local clock.
    patterns = {} if overlay else destination.patterns

    def locate(section, tick):
        if patterns:
            return patterns[section.data["pattern"]], tick - section.start_tick
        return _place(destination, aligned(tick) if aligned else tick)

    if overlay:
        _overlay_file_marks(state, change, structure, source, destination, key_start, author)
    remap = overlay or change["sections"] is not None
    if remap and not aligned:
        require(destination.end >= source.end, "IMPORT_LENGTH", f"The sections must cover {source.end} score ticks.", where="sections")
        _marks(state, change, source, structure, destination, overlay, key_start, locate)
        _move_entries(change["song"], SONG_PLACED, source, locate)
    if overlay:
        change["song"] = {"bpm": change["song"]["bpm"]} if change["tempo"] == "file" else {}
    names = {name_key(name) for name in state["tracks"]}
    for i, part in enumerate(change["tracks"], 1):
        part["track"] = label(part["track"], i, names)
        if remap:
            _move_entries(part, TRACK_PLACED, source, locate)
        if remap or change["quantize"]:
            _clips(part, source, locate, change["quantize"], aligned)
    if aligned:
        # The SMF reader's order is the ordinal across the entire source track, including releases.
        # Keep it when distinct instants land on one tick, even for a note lasting zero ticks.
        zero = sum(n["duration"] == 0 for part in change["tracks"] for clip in part["clips"] for n in clip["notes"])
        if zero:
            change["warnings"].append(f"{zero} note(s) last zero ticks after placement. Their starts and ends are retained.")
    if structure.get("warnings"):
        change.setdefault("warnings", []).extend(structure["warnings"])
    return structure
