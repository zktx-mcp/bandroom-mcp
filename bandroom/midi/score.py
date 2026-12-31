"""Map SMF sequences into the song's normal sections, instrument tracks and editable MIDI items."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, NamedTuple

from bandroom.core.destinations import FIRST_PORT
from bandroom.core.inputs import name_key
from bandroom.core.layout import packed_address, section_grid
from bandroom.core.state import NEW_SONG
from bandroom.dsl.parse import PPQ, format_position, parse_time_sig, position_at, ratio
from bandroom.errors import BandroomError, require
from bandroom.export.automation import TEXT_KINDS
from bandroom.export.messages import CHANNEL_DATA, mode_message, nrpn_messages, selection_soundfont
from bandroom.export.system_exclusive import gs_channel, gs_data_set, reset_system
from bandroom.export.tempo import from_elapsed
from bandroom.jsonutil import base64_text, tick_value
from bandroom.midi.numbers import (
    BANK_SELECT, BANK_SELECT_LSB, CHANNELS, DATA_ENTRY, DATA_ENTRY_LSB, DRUM_CHANNEL, MODE_CONTROLLERS, NRPN, NULL_PARAMETER, SELECTING, TEMPO_META, join_14_bit,
)
from bandroom.midi.read import MidiFile, frame_rate, map_value, paired_notes, text_of, with_ports

_TEXT = {kind: name for name, kind in TEXT_KINDS.items()}
_MODES = {number: name for name, number in MODE_CONTROLLERS.items()}


def label(name: str | None, number: int, taken: set[str]) -> str:
    base = name if name and name_key(name) else f"Track {number}"
    label = base
    n = 1
    while name_key(label) in taken:
        n += 1
        label = f"{base} {n}"
    taken.add(name_key(label))
    return label


def _clock(division, events):
    if division > 0:
        return lambda tick: ratio(tick * PPQ, division)
    rate = frame_rate(division)
    times = from_elapsed([(e.tick / rate, micros) for e in events if e.meta and e.meta[0] == TEMPO_META and (micros := map_value(*e.meta))])
    return lambda tick: times.tick(tick / rate)


def _section(name, changes, end, tick, pattern):
    """A meter change starts a new bar, even when the preceding one is short."""
    result = {"name": name, "marker": "", "time_sig": NEW_SONG["time_sig"]}
    if pattern is not None:
        result["pattern"] = pattern
    length = tick(end)
    bars, start = 0, 0
    current = parse_time_sig(result["time_sig"])
    for time in [*(t for t in changes if t < end), end]:
        stop = tick(time)
        whole, rest = divmod(stop - start, current.ticks_per_bar)
        bars += whole
        if rest:
            bars += 1
            if time in changes:
                result.setdefault("partial_bars", []).append([bars, tick_value(rest)])
            else:
                result["file_stop"] = [bars, tick_value(rest)]
        start = stop
        if time not in changes:
            break
        event = changes[time]
        current = parse_time_sig(f'{event.get("numerator")}/{event.get("denominator")}')
        meter = {"time_sig": str(current), "metronome": {"clocks_per_click": event.get("clocks_per_click"),
                 "notated_32nds_per_quarter": event.get("notated_32nd_notes_per_beat")},
                 "meter_event": {"file_track": event.track, "tick_order": event.order}}
        if bars:
            result.setdefault("time_sig_changes", []).append({"bar": bars + 1, **meter})
        else:
            result.update(meter)
    result["bars"] = bars or 1
    if not length:
        result["file_stop"] = [1, 0]
    return result


def _roles(events, ports):
    """Written rhythm assignments, independent of the actual receive channels reported by the engine."""
    roles, drums = {}, {}
    for event in events:
        port = ports[event.track, event.order] or FIRST_PORT
        if event.kind == "sysex":
            data = event.get("data")
            if reset_system(data) is not None:
                drums.clear()
            gs = gs_data_set(data)
            if gs and gs[0][0] == 0x40 and gs[0][1] >> 4 == 1 and gs[0][2] == 0x15:
                drums[port, gs_channel(gs[0][1] & 15)] = bool(gs[1][0])
            if len(data) >= 7 and data[0] == 0x43 and data[2:4] == (0x4C, 8) and data[5] == 7:
                drums[port, data[4]] = bool(data[6])
        if event.channel is not None:
            roles[event.track, event.order] = drums.get((port, event.channel), event.channel == DRUM_CHANNEL)
    return roles


def _choice(body, i, to, prefix):
    """A contiguous bank and program selection, plus any names belonging to it, in the original MTrk."""
    run = _sequence(body, i, 3)
    if not (run and run[1].get("control") == BANK_SELECT_LSB and run[2].kind == "program_change"
            and all(e.channel == to[1] for e in run)):
        return None, []
    choice = {"instrument": {"program": run[2].get("program"), "bank": run[0].get("value"),
                             "bank_lsb": run[1].get("value")}}
    # Bandroom sends FF04 just before this choice, with at most its FF08 program name in between.
    # A prefix still scopes that text even though this channel message ends the prefix.
    start = i - 2 if i and body[i - 1].kind == "program_name" else i - 1
    if (start < 0 or body[start].kind != "instrument_name" or body[start].tick != body[i].tick
            or prefix is not None and prefix[:2] != to[:2]):
        return choice, []
    if path := selection_soundfont(text_of(body[start])):
        choice["soundfont"] = path
    return choice, body[start:i]


def _groups(body, ports, roles, skipped):
    """Route one MTrk, recognizing selections in original order before separating editing parts."""
    groups = defaultdict(list)
    prefix = None
    unassigned = []
    choices = {}
    for i, event in enumerate(body):
        key = event.track, event.order
        port = ports[key] or FIRST_PORT
        if event.channel is not None:
            to = port, event.channel, roles[key]
            if event.get("control") == BANK_SELECT:
                choice, labels = _choice(body, i, to, prefix)
                if choice:
                    choices[event.order] = choice
                if labels and prefix is None:
                    # Omission of this part must not transfer its declaration to the next selection.
                    groups[to].extend(labels)
                    del unassigned[-len(labels):]
            prefix = to if event.kind == "channel_prefix" else None
        elif prefix is not None:
            to = prefix
        else:
            if key not in skipped:
                unassigned.append(event)
            continue
        if key not in skipped:
            groups[to].append(event)
    return groups, unassigned, choices


def _point(clip, field, position, value, order, **key):
    curves = clip.setdefault(field, [])
    curve = next((c for c in curves if all(c.get(k) == v for k, v in key.items())), None)
    if curve is None:
        curve = {**key, "shape": "step", "points": []}
        curves.append(curve)
    curve["points"].append([position, value, None, order])


def _mode(number, value):
    name = _MODES[number]
    mode = {"message": name}
    if name == "mono_on":
        if value > CHANNELS:
            return None
        mode["channels"] = value
    if name == "local_control":
        mode["on"] = bool(value)
    return mode if mode_message(0, mode).value == value else None


def _sequence(events, index, count):
    """Only consecutive messages at the same tick may form a single item."""
    found = events[index:index + count]
    return found if len(found) == count and all((e.tick, e.order) == (found[0].tick, found[0].order + n)
                                                 for n, e in enumerate(found)) else []


def _parameter(events, index, clip):
    """Only group NRPN controls that the existing writer expands identically, including LSB order and precision."""
    for count in (4, 3):
        run = _sequence(events, index, count)
        if not run or [e.get("control") for e in run[:2]] != list(NRPN):
            continue
        number = tuple(e.get("value") for e in run[:2])
        entry = {e.get("control"): e.get("value") for e in run[2:]}
        if number == NULL_PARAMETER or DATA_ENTRY not in entry:
            continue
        msb, lsb = entry[DATA_ENTRY], entry.get(DATA_ENTRY_LSB)
        written = nrpn_messages(run[0].channel, join_14_bit(*number), msb, lsb)
        if [(m.control, m.value) for m in written] != [(e.get("control"), e.get("value")) for e in run]:
            continue
        fine = lsb is not None
        if any(curve["nrpn"] == list(number) and curve["fine"] != fine for curve in clip.get("parameters", [])):
            return None
        return count, list(number), fine, msb + (lsb or 0) / 128
    return None


def first_program(part):
    """Report the first program and the bank bytes written before it on this part. Missing bytes remain unknown."""
    changes = part.get("instrument_changes", [])
    first = changes[0] if changes else None
    bank = {"bank": None, "bank_lsb": None}
    for item in [*part.get("channel_messages", []), *part.get("file_events", [])]:
        if first and item["tick_order"] >= first["tick_order"]:
            break
        if item.get("controller") == BANK_SELECT:
            bank["bank"] = item["value"]
        elif item.get("controller") == BANK_SELECT_LSB:
            bank["bank_lsb"] = item["value"]
        elif "program" in item or item.get("channel_message") == "program_change":
            program = item["program"] if "program" in item else item["data"][0]
            return {**bank, "program": program, "drums": part["instrument"]["drums"]}
    return first["instrument"] if first else None


def _part(part, events, section, tick, grid, ports, pairs, choices):
    song = "track" not in part
    clip = None if song else part["clips"][0]
    stop = grid.bar_end(section["bars"])
    events.sort(key=lambda e: e.order)
    skip = 0
    initial = True
    for i, event in enumerate(events):
        if skip:
            skip -= 1
            continue
        key = event.track, event.order
        at = tick(event.tick)
        position = format_position(at, grid)
        address = {"section": section["name"], **packed_address(position_at(at, grid)), "tick_order": event.order}
        kind, get = event.kind, event.get
        port = ports[key]

        def put(field, **value):
            part.setdefault(field, []).append({**address, **value})

        def point(field, value, **key):
            _point(clip, field, position, value, event.order, **key)

        if kind in ("note_on", "note_off"):
            if kind == "note_on":
                initial = False
            if key in pairs and at < stop:
                note = pairs[key]
                clip["notes"].append({"position": position, "duration": tick_value(tick(note.start + note.duration) - at),
                                      "pitch": note.pitch, "velocity": note.velocity, "release_velocity": note.release,
                                      "tick_order": note.order, "end_tick_order": note.end_order})
            else:
                put("file_events", **{kind: get("note"), "velocity": get("velocity")})
                if note := pairs.get(key):
                    # At the sequence end there is no remaining clip position, even for a zero-length pair.
                    put("file_events", note_off=note.pitch, velocity=note.release, tick_order=note.end_order)
        elif at == stop and kind in CHANNEL_DATA:
            put("file_events", channel_message=kind, data=[get(k) for k in CHANNEL_DATA[kind]])
        elif kind == "control_change":
            number, value = get("control"), get("value")
            if at == stop:
                put("file_events", controller=number, value=value)
            elif event.order in choices:
                choice = choices[event.order]
                choice["instrument"]["drums"] = part["instrument"]["drums"]
                put("instrument_changes", **choice, midi_instrument_name="")
                if initial:
                    part.update(choice)
                    initial = False
                skip = 2
            elif number in _MODES:
                mode = _mode(number, value)
                if mode is None:
                    put("file_events", controller=number, value=value)
                else:
                    put("mode_messages", **mode)
            elif number == NRPN[0] and (parameter := _parameter(events, i, clip)):
                count, nrpn, fine, value = parameter
                point("parameters", value, nrpn=nrpn, fine=fine)
                skip = count - 1
            elif number in SELECTING:
                put("channel_messages", controller=number, value=value)
            else:
                point("controllers", value, controller=number)
        elif kind == "program_change":
            # A single program change uses the channel's current bank, including one selected by another track.
            put("channel_messages", program=get("program"))
            if initial:
                part["instrument"] = first_program(part)
                initial = False
        elif kind == "pitchwheel":
            put("channel_messages", pitch_bend=get("pitch"))
        elif kind == "aftertouch":
            point("pressure", get("value"))
        elif kind == "polytouch":
            point("key_pressure", get("value"), pitch=get("note"))
        elif kind == "channel_prefix" and at < stop:
            put("channel_prefixes", channel=event.channel + 1, **({"port": port} if port is not None else {}))
        elif kind in ("sysex", "packet"):
            data = list(get("data"))
            route = {"port": port or FIRST_PORT}
            if kind == "sysex" and at < stop and len(data) >= (3 if data and data[0] == 0 else 1):
                put("system_exclusive", data=data, **route)
            else:
                put("file_events", packet=get("packet", "start"), data=data + ([247] if kind == "sysex" else []), **route)
        elif kind == "sequencer_specific" and at < stop and get("data") and (get("data")[0] or len(get("data")) >= 3):
            put("sequencer_specific", data=list(get("data")))
        elif event.meta is not None:
            meta, data = event.meta
            text = text_of(event)
            utf8 = text is not None and text.encode("utf-8") == data
            if at < stop and utf8 and kind in _TEXT and (not song or kind in ("text", "cue_marker", "marker")):
                if song:
                    put({"text": "texts", "cue_marker": "cue_points", "marker": "markers"}[kind], text=text)
                else:
                    put("texts", kind=_TEXT[kind], text=text)
            else:
                put("file_events", meta=meta, data=list(data))
        else:
            raise BandroomError("BAD_MIDI", f"Unknown file event {kind}.", where="path")


class _Part(NamedTuple):
    index: int
    track: int
    route: tuple | None
    title: str
    events: list
    starts: dict
    choices: dict


def _selection(offered, selected, tracks, conductor):
    """Keep the selected music, its paired releases and shared metadata. Preserve explicit trailing rests."""
    retained = {part.track for part in offered if part.index in selected}
    omitted_channels = {part.track for part in offered if part.index not in selected and part.route is not None}
    parts = [p for p in offered if p.index in selected or p.route is None and p.track in retained and p.events]
    kept = {(e.track, e.order) for e in conductor}
    for part in parts:
        for event in part.events:
            key = event.track, event.order
            kept.add(key)
            if note := part.starts.get(key):
                kept.add((event.track, note.end_order))
    ends = {}
    for number in retained:
        events = tracks[number]
        end = events[-1].tick
        # An End of Track coinciding with the omitted channel's last note is not an extra rest.
        if number in omitted_channels and events[-2].tick == end:
            end = max((e.tick for e in events if (number, e.order) in kept), default=0)
        ends[number] = end
    return parts, kept, ends


def score(midi: MidiFile, *, overlay=False, meter=None, selected=None) -> dict[str, Any]:
    """Convert each event once. SMF 2 patterns have independent grids even though their sections play in sequence."""
    if selected is not None:
        selected = set(selected)
    patterns = midi.format == 2
    tracks = [[] for _ in range(midi.track_count)]
    for event in midi.events:
        tracks[event.track].append(event)
    for events in tracks:
        require(events and events[-1].kind == "end_of_track" and all(e.kind != "end_of_track" for e in events[:-1]),
                "BAD_MIDI", "Expected one End of Track at the end of each track.", where="path")
    song = dict(NEW_SONG)
    count = 0
    opening, parts, sections, taken = {}, [], [], set()
    ports = {(e.track, e.order): port for e, port in with_ports(midi.events)}
    for index, sequence in enumerate(tracks if patterns else [list(midi.events)]):
        ordered = sorted(sequence, key=lambda e: (e.tick, e.track, e.order))
        end = ordered[-1].tick
        # A meter written exactly at the file end governs the next bar if the sequence grows.
        meters = {e.tick: e for e in ordered if e.kind == "time_signature" and
                  (e.tick < end or (end > 0 and not overlay))}
        skipped = {(e.track, e.order) for e in meters.values()}
        roles = _roles(ordered, ports)
        marks = []
        for event in ordered:
            key = event.track, event.order
            if overlay and event.tick == end and event.kind in ("set_tempo", "key_signature", "time_signature"):
                skipped.add(key)
            elif event.tick < end and (event.kind == "key_signature" or event.kind == "set_tempo" and event.get("tempo")):
                marks.append(event)
                skipped.add(key)
            elif not overlay and not patterns and not event.track and not event.tick:
                field = {"track_name": "title", "copyright": "copyright", "sequence_number": "sequence_number", "smpte_offset": "smpte_offset"}.get(event.kind)
                if field and field not in opening:
                    if field == "sequence_number":
                        value = event.get("number")
                    elif field == "smpte_offset":
                        value = dict(event.values)
                        value["fractional_frames"] = value.pop("sub_frames")
                    else:
                        value = text_of(event)
                        if value.encode("utf-8") != event.meta[1]:
                            continue
                    song[field], opening[field] = value, event.order
                    skipped.add(key)

        # Decide membership before assigning a duration, clock or output track to any part.
        offered = []
        conductor_data = []
        ends = {}
        for events in ([sequence] if patterns else tracks):
            number = events[0].track
            conductor = number == 0 and not patterns and not overlay
            name = next((text_of(e) for e in events if e.kind == "track_name"), None)
            paired, _ = paired_notes(events)
            starts = {(n.track, n.order): n for n in paired}
            for n in starts.values():
                skipped.add((n.track, n.end_order))
            groups, unassigned, choices = _groups(events[:-1], ports, roles, skipped)
            if conductor:
                conductor_data = unassigned
            elif overlay and not number and not groups and not unassigned and not patterns:
                continue
            elif not groups or (len(groups) > 1 and unassigned):
                groups[None] = unassigned
            elif unassigned:
                next(iter(groups.values())).extend(unassigned)
            for route, routed in groups.items():
                title = label(name if route or not name else f"{name} metadata", number + 1, taken)
                count += 1
                offered.append(_Part(count, number, route, title, routed, starts, choices))

        if selected is not None or overlay and meter == "song":
            # Only full exchange carries superseded meter declarations alongside the effective map.
            for events in [conductor_data, *(part.events for part in offered)]:
                events[:] = [e for e in events if e.kind != "time_signature"]
        if selected is not None:
            offered, kept, ends = _selection(offered, selected, tracks, conductor_data)
            if not offered:
                continue
            end = max(ends.values())
            meters = {t: event for t, event in meters.items() if t < end or t == end == ordered[-1].tick}
            # Rhythm declarations on excluded tracks cannot set up the remaining channels.
            roles = _roles((e for e in ordered if (e.track, e.order) in kept), ports)
        tick = _clock(midi.ticks_per_beat, ordered)
        section = _section(f"Pattern {index + 1}" if patterns else "A", meters, end, tick, index if patterns else None)
        sections.append(section)
        grid = section_grid(section)
        if len(sections) == 1:
            song["time_sig"] = section["time_sig"]
        for event in marks:
            if event.tick >= end:
                continue
            field, name = ("tempo_map", "bpm") if event.kind == "set_tempo" else ("key_changes", "key")
            value = 60_000_000 / event.get("tempo") if name == "bpm" else event.get("key")
            mark = {**packed_address(position_at(tick(event.tick), grid)), "tick_order": event.order, "file_track": event.track, name: value}
            section.setdefault(field, []).append(mark)

        def ending(number):
            at = tick(ends.get(number, min(end, tracks[number][-1].tick)))
            return {"section": section["name"], **packed_address(position_at(at, grid))}

        conductor = not patterns and not overlay
        if conductor:
            song["track_end"] = ending(0)
            _part(song, [e for e in conductor_data if e.tick <= end], section, tick, grid, ports, {}, {})
        positioned = set()
        for _, number, route, title, routed, starts, choices in offered:
            port, channel, drums = route or (FIRST_PORT, 0, False)
            if selected is not None and route:
                drums = next((roles[e.track, e.order] for e in routed if e.channel is not None), drums)
            part = {"track": title, "file_track": number, "port": port, "channel": channel + 1,
                    "instrument": {"program": 0, "drums": drums}, "instrument_at_start": False, "file_author": "",
                    "clips": [{"kind": "notes", "section": section["name"], "notes": []}]}
            if number not in positioned and not (conductor and number == 0):
                part["track_end"] = ending(number)
                positioned.add(number)
            _part(part, routed, section, tick, grid, ports, starts, choices)
            if not route:
                part["file_metadata"] = True
            parts.append(part)

    if selected is not None:
        require(selected and all(1 <= i <= count for i in selected), "BAD_ARGUMENT", "Choose part numbers from preview.", where="tracks")
    header = {"format": midi.format, "division": midi.ticks_per_beat, "opening": opening}
    if midi.extensions:
        header["extensions"] = {position: base64_text(data) for position, data in midi.extensions}
    return {"midi_file": header,
            "structure": {"sections": sections, "order": [row["name"] for row in sections]}, "song": song, "tracks": parts}
