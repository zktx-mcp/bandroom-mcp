"""Read views of the state: compact ones for AI callers (summary by default) and the whole-song timeline for the studio."""

from __future__ import annotations

from typing import Any

import mido

from bandroom.core.tags import brief as tag_brief
from bandroom.core.tags import listing as tag_listing
from bandroom.core.gm import DRUM_NOTES, instrument_name
from bandroom.core.state import TRACK_EXTRAS, bar_table, ordered_tracks, library_body, agents, main_agent, played_tick, section_grid, section_layout, section_room, time_sig
from bandroom.dsl.compile import clip_lyrics, compile_clip
from bandroom.dsl.parse import PPQ, format_position, parse_pitch, pitch_name
from bandroom.errors import BandroomError
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, controller_number, curve_name, parameter_description
from bandroom.export.effects import DEFAULT_TYPES
from bandroom.export.automation import track_automation
from bandroom.export.mix import SUSTAIN, track_mix
from bandroom.export.smf import track_channels
from bandroom.export.tempo import tempo_points

MAX_NOTES = 400
def song_brief(state: dict[str, Any]) -> dict[str, Any]:
    song = state["song"] or {}
    layout = section_layout(state)
    return {
        "title": song.get("title"),
        "key": song.get("key"),
        "bpm": tempo_points(state)[0][1] if state["song"] else None,
        "time_sig": song.get("time_sig"),
        "form": " ".join(f"{occurrence.name}{occurrence.bars}" for occurrence in layout) or None,
        "bar_count": sum(occurrence.bars for occurrence in layout),
        "track_count": len(state["tracks"]),
        "revision": state["revision"],
    }


def summary(state: dict[str, Any]) -> dict[str, Any]:
    library: dict[str, list[str]] = {}
    for item_id, item in sorted(state["library"].items()):
        if item["kind"] == "agent":
            continue
        latest = max(int(v) for v in item["versions"])
        library.setdefault(item["kind"], []).append(f"{item_id}@{latest}")
    structure = state.get("structure") or {}
    return {
        **song_brief(state),
        "sections": [{"name": occurrence.name, "bars": occurrence.bars, "start_bar": occurrence.start_bar} for occurrence in section_layout(state)],
        "chords": structure.get("chords") or {},
        "tempo_map": structure.get("tempo_map") or [],
        "time_sig_changes": (state["song"] or {}).get("time_sig_changes") or [],
        "key_changes": (state["song"] or {}).get("key_changes") or [],
        **{field: (state["song"] or {})[field] for field in ("copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts") if (state["song"] or {}).get(field)},
        "seconds": song_seconds(state),
        "effects": effects_view(state),
        "tracks": [
            {
                "track": track_name,
                "instrument": track["instrument"],
                "owner": track["owner"],
                "style": track["style"],
                "mix": _mix_settings(state, track),
                "bend_range": track.get("bend_range", DEFAULT_BEND_RANGE),
                **{field: track[field] for field in TRACK_EXTRAS if field in track},
                "sections": sorted(state["clips"].get(track_name, {})),
            }
            for track_name, track in ordered_tracks(state)
        ],
        "library": library,
        "agents": [{"agent_id": agent_id, "role": body["role"], "app": body["app"]} for agent_id, body in agents(state).items()],
        "tags": tag_brief(state),
    }


def song_seconds(state: dict[str, Any]) -> float | None:
    """How long the song lasts at its tempos, in seconds."""
    layout = section_layout(state)
    if not layout:
        return None
    end = sum(occurrence.ticks for occurrence in layout)
    points = [*tempo_points(state), (end, 0.0)]
    seconds = sum((after - tick) * mido.bpm2tempo(bpm) / 1_000_000 / PPQ for (tick, bpm), (after, _) in zip(points, points[1:]) if after > tick)
    return round(seconds, 1)


def effects_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song's reverb and chorus: the type in use (the default when none is chosen) and the settings made."""
    chosen = state.get("effects") or {}
    return {effect: {"type": DEFAULT_TYPES[effect], **chosen.get(effect, {})} for effect in ("reverb", "chorus")}


def _mix_settings(state: dict[str, Any], track: dict[str, Any]) -> dict[str, int]:
    """The mix settings a track actually plays with: its own where set, the instrument's defaults otherwise."""
    mix = track_mix(library_body(state, track["instrument"]), track.get("mix"))
    return {"volume": mix.volume, "pan": mix.pan, "reverb": mix.reverb, "chorus": mix.chorus or 0}


def timeline(state: dict[str, Any]) -> dict[str, Any]:
    """The whole song laid out in absolute ticks, for the studio.

    The studio only draws this; every musical decision (layout, compiling
    clips) happens here.
    """
    layout = section_layout(state)
    structure = state.get("structure") or {}
    song = state["song"] or {}
    ts = time_sig(state) if state["song"] else None
    compiled_cache: dict[tuple[str, str], list[tuple[int, int, int, int]]] = {}
    channels = track_channels(state) if state["song"] else {}
    bars = bar_table(state)
    tracks = []
    for track_name, track in ordered_tracks(state):
        body = library_body(state, track["instrument"])
        clips = state["clips"].get(track_name, {})
        notes: list[list[int]] = []
        lyrics: list[list[Any]] = []
        for occurrence in layout:
            entry = clips.get(occurrence.name)
            if entry is None or ts is None:
                continue
            key = (track_name, occurrence.name)
            if key not in compiled_cache:
                compiled_cache[key], _ = compile_clip(
                    entry["clip"], section_grid(state, occurrence.name), occurrence.ticks, room=section_room(state, occurrence.name), where=f"{track_name}@{occurrence.name}"
                )
            notes += [[occurrence.start_tick + start, dur, pitch, vel] for start, dur, pitch, vel in compiled_cache[key]]
            lyrics += [[occurrence.start_tick + start, dur, text] for start, dur, text in clip_lyrics(entry["clip"], section_grid(state, occurrence.name), where=f"{track_name}@{occurrence.name}")]
        tracks.append(
            {
                "track": track_name,
                "instrument": track["instrument"],
                "instrument_name": instrument_name(body),
                "program": body["program"],
                "bank": body.get("bank", 0),
                "bank_lsb": body.get("bank_lsb", 0),
                "soundfont": body.get("soundfont"),
                # every soundfont the track plays from, its instrument changes included; null is the default one
                "soundfonts": sorted(
                    {library_body(state, i).get("soundfont") for i in [track["instrument"], *(c["instrument"] for c in track.get("instrument_changes", []))]},
                    key=lambda f: f or "",
                ),
                "drums": bool(body.get("drums", False)),
                "channel": channels.get(track_name),
                "mix": _mix_settings(state, track),
                "bend_range": track.get("bend_range", DEFAULT_BEND_RANGE),
                **{field: track[field] for field in ("fine_tuning", "coarse_tuning", "modulation_depth_range") if field in track},
                # channel mode messages where they are sent, as [tick, message]
                "mode_messages": [[at, m["message"]] for m in track.get("mode_messages", []) if (at := played_tick(bars, m)) is not None],
                "owner": track["owner"],
                "style": track["style"],
                "clips": {name: {"author": e["author"], "revision": e["revision"]} for name, e in sorted(clips.items())},
                "notes": sorted(notes),
                "lyrics": sorted(lyrics),
                "automation": _track_curves(state, track_name, track, body, layout) if ts else [],
            }
        )
    return {
        "revision": state["revision"],
        "info": {**{k: song.get(k) for k in ("title", "key", "time_sig")}, "bpm": tempo_points(state)[0][1] if state["song"] else None},
        # Where the tempo changes, as [tick, microseconds per quarter note]: what the MIDI carries, so the studio keeps time with it.
        "tempo_points": [[tick, mido.bpm2tempo(bpm)] for tick, bpm in tempo_points(state)] if state["song"] else [],
        "ppq": PPQ,
        # Every bar as [start tick, beats in the bar, beat note value]. The studio does all bar and beat arithmetic with this.
        "bars": [[bar.start, bar.numerator, bar.denominator] for bar in bar_table(state)],
        # The key from each point on, as [tick, key].
        "keys": _key_points(state),
        "sections": [
            {"index": i.index, "name": i.name, "bars": i.bars, "start_bar": i.start_bar, "start_tick": i.start_tick, "ticks": i.ticks}
            for i in layout
        ],
        "total_ticks": sum(i.ticks for i in layout),
        "chords": structure.get("chords") or {},
        "tempo_map": structure.get("tempo_map") or [],
        "tracks": tracks,
        "drum_names": {str(k): v for k, v in DRUM_NOTES.items()},
        "main_agent": main_agent(state),  # who a track goes back to when the person unlocks it
        "tags": tag_listing(state, with_deleted=True),
    }


def _track_curves(state: dict[str, Any], track_name: str, track: dict[str, Any], body: dict[str, Any], layout: list[Any]) -> list[dict[str, Any]]:
    """What changes over time on a track, as the MIDI carries it: each value holds until the next point.

    Listed are the controllers the clips write, pitch bend (in semitones),
    channel pressure, key pressure by pitch, NRPN values, and the sustain pedal
    when it was added automatically.
    """
    sent = track_automation(state, track_name, track, body, layout)
    drums = bool(body.get("drums"))
    out: list[dict[str, Any]] = []
    numbers = set(sent.written) | ({SUSTAIN} if sent.pedalled else set())
    for number in sorted(numbers):
        points = sorted([tick, value] for (tick, n), value in sent.controllers.items() if n == number)
        row: dict[str, Any] = {"name": curve_name("controller", number, drums=drums), "kind": "controller", "number": number, "min": 0, "max": 127, "points": points}
        if number == SUSTAIN and number not in sent.written:
            row["automatic"] = True
        out.append(row)
    if sent.bends:
        points = sorted([tick, round(value / 8192 * sent.bend_range, 3)] for tick, value in sent.bends.items())
        out.append({"name": "bend", "kind": "bend", "min": -sent.bend_range, "max": sent.bend_range, "unit": "semitones", "points": points})
    if sent.pressures:
        out.append({"name": "pressure", "kind": "pressure", "min": 0, "max": 127, "points": sorted([tick, value] for tick, value in sent.pressures.items())})
    for pitch in sorted({pitch for _, pitch in sent.key_pressures}):
        points = sorted([tick, value] for (tick, p), value in sent.key_pressures.items() if p == pitch)
        out.append({"name": curve_name("key_pressure", pitch, drums=drums), "kind": "key_pressure", "pitch": pitch, "min": 0, "max": 127, "points": points})
    for number in sorted({number for _, number in sent.parameters}):
        # the value as data entry MSB, with the LSB as a fraction
        points = sorted([tick, msb + (lsb or 0) / 128] for (tick, n), (msb, lsb) in sent.parameters.items() if n == number)
        row = {"name": curve_name("parameter", number, drums=drums), "kind": "parameter", "nrpn": [number >> 7, number & 127], "min": 0, "max": 127, "points": points}
        if description := parameter_description(number):
            row["description"] = description
        out.append(row)
    return out


def _key_points(state: dict[str, Any]) -> list[list[Any]]:
    song = state["song"]
    if not song:
        return []
    bars = bar_table(state)
    points = [[0, song["key"]]]
    for change in song.get("key_changes") or []:
        if change["bar"] <= len(bars):
            points.append([bars[change["bar"] - 1].start, change["key"]])
    return points


def section_view(state: dict[str, Any], section: str) -> dict[str, Any]:
    occurrences = [occurrence for occurrence in section_layout(state) if occurrence.name == section]
    if not occurrences:
        raise BandroomError("SECTION_MISSING", f"Unknown section {section!r}", where="section", hint=_sections_hint(state))
    clips = {}
    for track_name, _ in ordered_tracks(state):
        entry = state["clips"].get(track_name, {}).get(section)
        if entry:
            clips[track_name] = {
                "kind": entry["clip"].get("kind"),
                "author": entry["author"],
                "revision": entry["revision"],
                "notes": len(entry["clip"].get("notes", [])) if entry["clip"].get("kind") == "notes" else None,
                "automation": curve_names(entry["clip"], drums=bool(library_body(state, state["tracks"][track_name]["instrument"]).get("drums"))),
            }
    return {
        "section": section,
        "bars": occurrences[0].bars,
        "start_bars": [occurrence.start_bar for occurrence in occurrences],
        "chords": (state.get("structure") or {}).get("chords", {}).get(section),
        "clips": clips,
    }


def curve_names(clip: dict[str, Any], *, drums: bool) -> list[str]:
    """Which automation a written clip carries, by the names the studio shows: its controllers, then bend and
    pressure, key pressure by pitch and NRPNs."""
    names = [curve_name("controller", controller_number(c["controller"], where="controller"), drums=drums) for c in clip.get("controllers") or []]
    names += [kind for kind in ("bend", "pressure") if clip.get(kind)]
    names += [curve_name("key_pressure", parse_pitch(c["pitch"], where="pitch"), drums=drums) for c in clip.get("key_pressure") or []]
    return names + [curve_name("parameter", c["nrpn"][0] * 128 + c["nrpn"][1], drums=drums) for c in clip.get("parameters") or []]


def clip_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    """The clip exactly as it was written: the thing to edit and send back to rewrite it."""
    if not any(occurrence.name == section for occurrence in section_layout(state)):
        raise BandroomError("SECTION_MISSING", f"Unknown section {section!r}", where="section", hint=_sections_hint(state))
    if track not in state["tracks"]:
        raise BandroomError(
            "TRACK_MISSING", f"Track {track!r} does not exist", where="track", hint=f"Tracks: {', '.join(sorted(state['tracks'])) or 'none'}."
        )
    entry = state["clips"].get(track, {}).get(section)
    if entry is None:
        return {"track": track, "section": section, "clip": None, "hint": f"{track} has no clip in {section} yet."}
    return {"track": track, "section": section, "clip": entry["clip"], "author": entry["author"], "revision": entry["revision"]}


def notes_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    occurrences = [occurrence for occurrence in section_layout(state) if occurrence.name == section]
    if not occurrences:
        raise BandroomError("SECTION_MISSING", f"Unknown section {section!r}", where="section", hint=_sections_hint(state))
    if track not in state["tracks"]:
        raise BandroomError(
            "TRACK_MISSING", f"Track {track!r} does not exist", where="track", hint=f"Tracks: {', '.join(sorted(state['tracks'])) or 'none'}."
        )
    entry = state["clips"].get(track, {}).get(section)
    grid = section_grid(state, section)
    notes: list[list[Any]] = []
    if entry:
        compiled, _ = compile_clip(entry["clip"], grid, occurrences[0].ticks, room=section_room(state, section), where=f"{track}@{section}")
        drums = bool(library_body(state, state["tracks"][track]["instrument"]).get("drums", False))
        # Drum hits are drum numbers (36 kick, 38 snare), not pitches.
        notes = [[format_position(start, grid), pitch if drums else pitch_name(pitch), duration, velocity] for start, duration, pitch, velocity in compiled]
    return {
        "track": track,
        "section": section,
        "format": ["at (bar:beat:tick in the section)", "pitch (a drum number on a drum track)", "duration ticks (PPQ 480)", "velocity"],
        "notes": notes[:MAX_NOTES],
        "truncated": len(notes) > MAX_NOTES,
        "automation": curve_names(entry["clip"], drums=drums) if entry else [],
    }


def _sections_hint(state: dict[str, Any]) -> str:
    names = sorted({occurrence.name for occurrence in section_layout(state)})
    return f"Sections: {', '.join(names)}." if names else "The song has no sections yet."
