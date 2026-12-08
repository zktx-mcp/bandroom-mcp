"""Compact read views of the state, sized for AI callers (summary by default)."""

from __future__ import annotations

from typing import Any

import mido

from bandroom.core.gm import DRUM_NOTES, PROGRAMS, instrument_name
from bandroom.core.state import bar_table, ordered_tracks, palette_body, performers, section_grid, section_layout, section_room, time_sig
from bandroom.dsl.compile import clip_lyrics, compile_clip
from bandroom.dsl.parse import PPQ, format_position
from bandroom.errors import BandroomError
from bandroom.dsl.curves import CONTROL_NAMES, DEFAULT_BEND_RANGE
from bandroom.export.effects import DEFAULT_TYPES
from bandroom.export.automation import track_automation
from bandroom.export.mix import SUSTAIN, track_mix
from bandroom.export.smf import track_channels
from bandroom.export.tempo import tempo_points

MAX_NOTES = 400
_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(number: int) -> str:
    return f"{_NAMES[number % 12]}{number // 12 - 1}"


def project_brief(state: dict[str, Any]) -> dict[str, Any]:
    project = state["project"] or {}
    layout = section_layout(state)
    return {
        "title": project.get("title"),
        "key": project.get("key"),
        "bpm": tempo_points(state)[0][1] if state["project"] else None,
        "time_sig": project.get("time_sig"),
        "form": " ".join(f"{inst.name}{inst.bars}" for inst in layout) or None,
        "bars": sum(inst.bars for inst in layout),
        "tracks": len(state["tracks"]),
        "seq": state["seq"],
    }


def summary(state: dict[str, Any]) -> dict[str, Any]:
    palette: dict[str, list[str]] = {}
    for item_id, item in sorted(state["palette"].items()):
        if item["kind"] == "performer":
            continue
        latest = max(int(v) for v in item["versions"])
        palette.setdefault(item["kind"], []).append(f"{item_id}@{latest}")
    skeleton = state.get("skeleton") or {}
    return {
        **project_brief(state),
        "sections": [{"name": inst.name, "bars": inst.bars, "starts_at_bar": inst.start_bar} for inst in section_layout(state)],
        "harmony": skeleton.get("harmony") or {},
        "tempo_map": skeleton.get("tempo_map") or [],
        "meter_changes": (state["project"] or {}).get("meter_changes") or [],
        "key_changes": (state["project"] or {}).get("key_changes") or [],
        "seconds": song_seconds(state),
        "effects": effects_view(state),
        "tracks": [
            {
                "id": track_id,
                "instrument": track["instrument"],
                "owner": track["owner"],
                "persona": track["persona"],
                "mix": _mix_levels(state, track),
                "bend_range": track.get("bend_range", DEFAULT_BEND_RANGE),
                "sections": sorted(state["clips"].get(track_id, {})),
            }
            for track_id, track in ordered_tracks(state)
        ],
        "palette": palette,
        "resources": [{"id": rid, "role": body["role"], "app": body["app"]} for rid, body in performers(state).items()],
    }


def song_seconds(state: dict[str, Any]) -> float | None:
    """How long the song lasts at its tempos, in seconds."""
    layout = section_layout(state)
    if not layout:
        return None
    end = sum(inst.ticks for inst in layout)
    points = [*tempo_points(state), (end, 0.0)]
    seconds = sum((after - tick) * mido.bpm2tempo(bpm) / 1_000_000 / PPQ for (tick, bpm), (after, _) in zip(points, points[1:]) if after > tick)
    return round(seconds, 1)


def effects_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song's reverb and chorus: the type in use (the default when none is chosen) and the settings made."""
    chosen = state.get("effects") or {}
    return {effect: {"type": DEFAULT_TYPES[effect], **chosen.get(effect, {})} for effect in ("reverb", "chorus")}


def _mix_levels(state: dict[str, Any], track: dict[str, Any]) -> dict[str, int]:
    """The levels a track actually plays with: its own where set, the instrument's defaults otherwise."""
    mix = track_mix(palette_body(state, track["instrument"]), track.get("mix"))
    return {"volume": mix.volume, "pan": mix.pan, "reverb": mix.reverb, "chorus": mix.chorus or 0}


def timeline(state: dict[str, Any]) -> dict[str, Any]:
    """The whole song laid out in absolute ticks, for the track screen.

    The screen only draws this; every musical decision (layout, compiling
    clips) happens here.
    """
    layout = section_layout(state)
    skeleton = state.get("skeleton") or {}
    project = state["project"] or {}
    ts = time_sig(state) if state["project"] else None
    compiled_cache: dict[tuple[str, str], list[tuple[int, int, int, int]]] = {}
    channels = track_channels(state) if state["project"] else {}
    tracks = []
    for track_id, track in ordered_tracks(state):
        body = palette_body(state, track["instrument"])
        clips = state["clips"].get(track_id, {})
        notes: list[list[int]] = []
        lyrics: list[list[Any]] = []
        for inst in layout:
            entry = clips.get(inst.name)
            if entry is None or ts is None:
                continue
            key = (track_id, inst.name)
            if key not in compiled_cache:
                compiled_cache[key], _ = compile_clip(
                    entry["clip"], section_grid(state, inst.name), inst.ticks, room=section_room(state, inst.name), where=f"{track_id}@{inst.name}"
                )
            notes += [[inst.start_tick + start, dur, pitch, vel] for start, dur, pitch, vel in compiled_cache[key]]
            lyrics += [[inst.start_tick + start, dur, text] for start, dur, text in clip_lyrics(entry["clip"], section_grid(state, inst.name), where=f"{track_id}@{inst.name}")]
        tracks.append(
            {
                "id": track_id,
                "instrument": track["instrument"],
                "instrument_name": instrument_name(body),
                "program": body["program"],
                "drums": bool(body.get("drums", False)),
                "channel": channels.get(track_id),
                "mix": _mix_levels(state, track),
                "bend_range": track.get("bend_range", DEFAULT_BEND_RANGE),
                "owner": track["owner"],
                "persona": track["persona"],
                "clips": {name: {"written_by": e["written_by"], "seq": e["seq"]} for name, e in sorted(clips.items())},
                "notes": sorted(notes),
                "lyrics": sorted(lyrics),
                "curves": _track_curves(state, track_id, track, body, layout) if ts else [],
            }
        )
    return {
        "seq": state["seq"],
        "project": {**{k: project.get(k) for k in ("title", "key", "time_sig")}, "bpm": tempo_points(state)[0][1] if state["project"] else None},
        # Where the tempo changes, as [tick, microseconds per quarter note]: what the MIDI carries, so the screen keeps time with it.
        "tempo_points": [[tick, mido.bpm2tempo(bpm)] for tick, bpm in tempo_points(state)] if state["project"] else [],
        "ppq": PPQ,
        # Every bar as [start tick, beats in the bar, beat note value]. The screen does all bar and beat arithmetic with this.
        "bars": [[bar.start, bar.numerator, bar.denominator] for bar in bar_table(state)],
        # The key from each point on, as [tick, key].
        "keys": _key_points(state),
        "sections": [
            {"index": i.index, "name": i.name, "bars": i.bars, "start_bar": i.start_bar, "start_tick": i.start_tick, "ticks": i.ticks}
            for i in layout
        ],
        "total_ticks": sum(i.ticks for i in layout),
        "harmony": skeleton.get("harmony") or {},
        "tempo_map": skeleton.get("tempo_map") or [],
        "tracks": tracks,
        "drum_names": {str(k): v for k, v in DRUM_NOTES.items()},
        "programs": list(PROGRAMS),
    }


def _track_curves(state: dict[str, Any], track_id: str, track: dict[str, Any], body: dict[str, Any], layout: list[Any]) -> list[dict[str, Any]]:
    """What changes over time on a track, as the MIDI carries it: each value holds until the next point.

    Listed are the controllers the clips write, pitch bend (in semitones),
    channel pressure, and the sustain pedal when it was added automatically.
    """
    sent = track_automation(state, track_id, track, body, layout)
    names = {number: name for name, number in CONTROL_NAMES.items()}
    out: list[dict[str, Any]] = []
    numbers = set(sent.written) | ({SUSTAIN} if sent.pedalled else set())
    for number in sorted(numbers):
        points = sorted([tick, value] for (tick, n), value in sent.controls.items() if n == number)
        row: dict[str, Any] = {"name": names.get(number, f"cc {number}"), "kind": "control", "number": number, "min": 0, "max": 127, "points": points}
        if number == SUSTAIN and number not in sent.written:
            row["automatic"] = True
        out.append(row)
    if sent.bends:
        points = sorted([tick, round(value / 8192 * sent.bend_range, 3)] for tick, value in sent.bends.items())
        out.append({"name": "bend", "kind": "bend", "min": -sent.bend_range, "max": sent.bend_range, "unit": "semitones", "points": points})
    if sent.pressures:
        out.append({"name": "pressure", "kind": "pressure", "min": 0, "max": 127, "points": sorted([tick, value] for tick, value in sent.pressures.items())})
    return out


def _key_points(state: dict[str, Any]) -> list[list[Any]]:
    project = state["project"]
    if not project:
        return []
    bars = bar_table(state)
    points = [[0, project["key"]]]
    for change in project.get("key_changes") or []:
        if change["bar"] <= len(bars):
            points.append([bars[change["bar"] - 1].start, change["key"]])
    return points


def section_view(state: dict[str, Any], section: str) -> dict[str, Any]:
    instances = [inst for inst in section_layout(state) if inst.name == section]
    if not instances:
        raise BandroomError("SECTION_MISSING", f"Unknown section {section!r}", where="section", hint=_sections_hint(state))
    clips = {}
    for track_id, _ in ordered_tracks(state):
        entry = state["clips"].get(track_id, {}).get(section)
        if entry:
            clips[track_id] = {
                "kind": entry["clip"].get("kind"),
                "written_by": entry["written_by"],
                "seq": entry["seq"],
                "notes": len(entry["clip"].get("notes", [])) if entry["clip"].get("kind") == "notes" else None,
                "curves": curve_names(entry["clip"]),
            }
    return {
        "section": section,
        "bars": instances[0].bars,
        "starts_at_bars": [inst.start_bar for inst in instances],
        "harmony": (state.get("skeleton") or {}).get("harmony", {}).get(section),
        "clips": clips,
    }


def curve_names(clip: dict[str, Any]) -> list[str]:
    """Which curves a clip carries, by name: its controllers, then bend and pressure."""
    names = [str(c.get("control")) for c in clip.get("controls") or [] if isinstance(c, dict)]
    return names + [kind for kind in ("bend", "pressure") if clip.get(kind)]


def clip_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    """The clip exactly as it was written: the thing to edit and send back to rewrite it."""
    if not any(inst.name == section for inst in section_layout(state)):
        raise BandroomError("SECTION_MISSING", f"Unknown section {section!r}", where="section", hint=_sections_hint(state))
    if track not in state["tracks"]:
        raise BandroomError(
            "TRACK_MISSING", f"Track {track!r} does not exist", where="track", hint=f"Tracks: {', '.join(sorted(state['tracks'])) or 'none'}."
        )
    entry = state["clips"].get(track, {}).get(section)
    if entry is None:
        return {"track": track, "section": section, "clip": None, "hint": f"{track} has no clip in {section} yet."}
    return {"track": track, "section": section, "clip": entry["clip"], "written_by": entry["written_by"], "seq": entry["seq"]}


def notes_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    instances = [inst for inst in section_layout(state) if inst.name == section]
    if not instances:
        raise BandroomError("SECTION_MISSING", f"Unknown section {section!r}", where="section", hint=_sections_hint(state))
    if track not in state["tracks"]:
        raise BandroomError(
            "TRACK_MISSING", f"Track {track!r} does not exist", where="track", hint=f"Tracks: {', '.join(sorted(state['tracks'])) or 'none'}."
        )
    entry = state["clips"].get(track, {}).get(section)
    grid = section_grid(state, section)
    notes: list[list[Any]] = []
    if entry:
        compiled, _ = compile_clip(entry["clip"], grid, instances[0].ticks, room=section_room(state, section), where=f"{track}@{section}")
        drums = bool(palette_body(state, state["tracks"][track]["instrument"]).get("drums", False))
        # Drum hits are drum numbers (36 kick, 38 snare), not pitches.
        notes = [[format_position(start, grid), pitch if drums else pitch_name(pitch), duration, velocity] for start, duration, pitch, velocity in compiled]
    return {
        "track": track,
        "section": section,
        "format": ["at (bar:beat:tick in the section)", "pitch (a drum number on a drum track)", "duration ticks (PPQ 480)", "velocity"],
        "notes": notes[:MAX_NOTES],
        "truncated": len(notes) > MAX_NOTES,
        "curves": curve_names(entry["clip"]) if entry else [],
    }


def _sections_hint(state: dict[str, Any]) -> str:
    names = sorted({inst.name for inst in section_layout(state)})
    return f"Sections: {', '.join(names)}." if names else "The song has no sections yet."
