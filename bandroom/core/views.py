"""Read views of the state: compact ones for AI callers (summary by default) and the whole-song timeline for the studio."""

from __future__ import annotations

from typing import Any

from bandroom.core.tags import listing as tag_listing
from bandroom.core.gm import DRUM_NOTES, instrument_name
from bandroom.core.layout import Layout, song_layout
from bandroom.core.placed import placed_notes
from bandroom.core.inputs import track_of
from bandroom.core.state import SONG_PLACED, SONG_UNSETTABLE, TRACK_EXTRAS, TRACK_PLACED, agents, is_drums, latest_version, library_body, main_agent, ordered_tracks, track_is_empty
from bandroom.dsl.compile import Compiled
from bandroom.dsl.parse import PPQ, format_position, pitch_name
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, Curve, curve_name, parameter_description
from bandroom.export.effects import DEFAULT_TYPES, EFFECTS
from bandroom.export.automation import track_automation
from bandroom.export.mix import SUSTAIN, track_mix
from bandroom.export.smf import placed_exclusive, track_channels
from bandroom.export.system_exclusive import reset_system
from bandroom.export.tempo import microseconds_per_quarter, tempo_points

def not_played(state: dict[str, Any], layout: Layout) -> list[str]:
    """What the song and its tracks keep on bars or beats the song no longer has, and so do not play: "markers[1] at
    bar 9", "Lead.mode_messages[0] at bar 5". A whole list written leaves these be; ``unset`` takes the list away."""
    return _kept_by(state["song"] or {}, SONG_PLACED, layout) + [line for name, track in ordered_tracks(state) for line in _kept_by(track, TRACK_PLACED, layout, f"{name}.")]


def _kept_by(owner: dict[str, Any], fields: tuple[str, ...], layout: Layout, prefix: str = "") -> list[str]:
    """What the song or a track (``owner``) keeps but does not play, in its lists ``fields``."""
    return [f"{prefix}{field}[{i}] at bar {item['bar']}" for field in fields for i, item in enumerate(owner.get(field) or []) if layout.kept(item)]


def song_heading(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    """What every view of the song starts with: its title, key, starting tempo and time signature, length in bars
    and revision (laid out as ``layout``)."""
    song = state["song"] or {}
    return {
        "title": song.get("title"),
        "key": song.get("key"),
        "bpm": tempo_points(state, layout)[0][1] if state["song"] else None,
        "time_sig": song.get("time_sig"),
        "bar_count": layout.total_bars,
        "revision": state["revision"],
    }


def section_list(layout: Layout) -> list[dict[str, Any]]:
    """The song's sections in playing order: each name, its bars and the bar it starts at."""
    return [{"name": occurrence.name, "bars": occurrence.bars, "start_bar": occurrence.start_bar} for occurrence in layout.occurrences]


def song_brief(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    """The song in a few words: its heading, its sections and how many tracks."""
    return {**song_heading(state, layout), "sections": section_list(layout), "track_count": len(state["tracks"])}


# How to read what the summary leaves out, one level down.
READ_MORE = "More: get_state with detail='song' (chords, tempo changes), 'track' (with the sections it plays) or 'section' (its chords); tags and memos with get_tags."


def summary(state: dict[str, Any]) -> dict[str, Any]:
    """The song at a glance: where things are (its sections, and the time signature and key changes the bars and notes
    are read by), each track's instrument (and its owner when not the main agent), agents, how many tags there are, and
    how many things are kept but not played (listed by detail='song' and 'track').
    What grows with the song, chords and tempo changes, the sections each track plays and the tags, is read one level
    down (``READ_MORE``); names are never shortened."""
    song = state["song"] or {}
    layout = song_layout(state)
    return {
        **song_heading(state, layout),
        "sections": section_list(layout),
        "time_sig_changes": song.get("time_sig_changes") or [],
        "key_changes": song.get("key_changes") or [],
        "seconds": song_seconds(state, layout),
        "tracks": [_track_brief(state, track_name, track) for track_name, track in ordered_tracks(state)],
        "agents": [{"agent_id": agent_id, "role": body["role"]} for agent_id, body in agents(state).items()],
        "tag_count": sum(not tag["deleted"] for tag in state.get("tags", {}).values()),
        **({"not_played_count": len(off)} if (off := not_played(state, layout)) else {}),
        "read_more": READ_MORE,
    }


def _track_brief(state: dict[str, Any], name: str, track: dict[str, Any]) -> dict[str, Any]:
    """A track in the summary: its instrument, and its owner when that is not the main agent (every track is the
    main agent's until the person locks it, or it is given to another agent)."""
    out: dict[str, Any] = {"track": name, "instrument": track["instrument"]}
    if track["owner"] != main_agent(state):
        out["owner"] = track["owner"]
    return out


def song_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song whole, beside its tracks: all its song info, tempo changes, chords, effects and the library, and what
    it keeps but does not play."""
    song = state["song"] or {}
    structure = state.get("structure") or {}
    layout = song_layout(state)
    library: dict[str, list[str]] = {}
    for item_id, item in sorted(state["library"].items()):
        if item["kind"] != "agent":
            library.setdefault(item["kind"], []).append(f"{item_id}@{latest_version(state, item_id)}")
    return {
        **song_heading(state, layout),
        "time_sig_changes": [],  # the two the bars are read by are always shown; the other fields when set
        "key_changes": [],
        **{field: song[field] for field in (*SONG_PLACED, *SONG_UNSETTABLE) if field in song},
        "tempo_map": structure.get("tempo_map") or [],
        "chords": structure.get("chords") or {},
        "seconds": song_seconds(state, layout),
        "effects": effects_view(state),
        "library": library,
        **({"not_played": off} if (off := _kept_by(song, SONG_PLACED, layout)) else {}),
    }


def track_view(state: dict[str, Any], track: str) -> dict[str, Any]:
    """One track whole: its instrument, the mix it plays with, its settings, the sections it plays and what it keeps but
    does not play."""
    track, _ = track_of(state, track)
    off = _kept_by(state["tracks"][track], TRACK_PLACED, song_layout(state))
    return {**describe_track(state, track), "sections": sorted(state["clips"].get(track, {})), **({"not_played": off} if off else {})}


def song_seconds(state: dict[str, Any], layout: Layout) -> float | None:
    """How long the song lasts at its tempos, in seconds."""
    if not layout.occurrences:
        return None
    points = [*tempo_points(state, layout), (layout.end, 0.0)]
    seconds = sum((after - tick) * microseconds_per_quarter(bpm) / 1_000_000 / PPQ for (tick, bpm), (after, _) in zip(points, points[1:]) if after > tick)
    return round(seconds, 1)


def effects_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song's effects: for reverb, chorus and delay the type in use (the default when none is chosen), and the
    settings made, the equalizer's included."""
    chosen = state.get("effects") or {}
    return {effect: {**({"type": DEFAULT_TYPES[effect]} if effect in DEFAULT_TYPES else {}), **chosen.get(effect, {})} for effect in EFFECTS}


def describe_track(state: dict[str, Any], track_name: str) -> dict[str, Any]:
    """A track: its instrument and the mix it actually plays with (its own settings where set, the instrument's
    defaults otherwise), its bend range, tuning and the rest of its settings."""
    current = state["tracks"][track_name]
    body = library_body(state, current["instrument"])
    return {
        "track": track_name,
        "instrument": current["instrument"],
        "instrument_name": instrument_name(body),
        **({"soundfont": body["soundfont"]} if body.get("soundfont") else {}),
        "drums": bool(body.get("drums", False)),
        "owner": current["owner"],
        "style": current["style"],
        "mix": track_mix(body, current.get("mix")).settings(),
        "own_mix": sorted(current.get("mix", {})),
        **{field: body[field] for field in ("bank", "bank_lsb") if body.get(field)},
        "bend_range": current.get("bend_range", DEFAULT_BEND_RANGE),
        **{field: current[field] for field in TRACK_EXTRAS if field in current},
    }


def _reset_messages(state: dict[str, Any], layout: Layout) -> list[list[Any]]:
    """The reset messages the file sends, song's and tracks', in the order they go out: [tick, the system the studio's
    synthesizer resets to]. They change what every track plays."""
    owners = (state["song"] or {}, *(track for _, track in ordered_tracks(state)))  # in the file's order: the conductor first
    sent = sorted(((tick, message) for owner in owners for tick, _, _, message in placed_exclusive(layout, owner) if message.type == "sysex"), key=lambda sent: sent[0])
    resets, now = [], "gs"  # the studio's synthesizer starts in GS
    for tick, message in sent:
        if system := reset_system(list(message.data), now):
            resets.append([tick, system])
            now = system
    return resets


def timeline(state: dict[str, Any]) -> dict[str, Any]:
    """The whole song laid out in absolute ticks, for the studio.

    The studio only draws this; every musical decision (layout, compiling
    clips) happens here.
    """
    layout = song_layout(state)
    structure = state.get("structure") or {}
    song = state["song"] or {}
    channels = track_channels(state) if state["song"] else {}
    tracks = []
    for track_name, track in ordered_tracks(state):
        body = library_body(state, track["instrument"])
        clips = state["clips"].get(track_name, {})
        compiled = layout.compile_track(track_name, clips)
        placed = placed_notes(layout, compiled)
        notes = [[p.start, p.note.duration, p.pitch, p.note.velocity] for p in placed]
        lyrics = [[p.start, p.note.duration, p.note.lyric] for p in placed if p.note.lyric is not None]
        tracks.append(
            {
                **describe_track(state, track_name),
                "program": body["program"],
                # every soundfont the track plays from, its instrument changes included; null is the default one
                "soundfonts": sorted(
                    {library_body(state, i).get("soundfont") for i in [track["instrument"], *(c["instrument"] for c in track.get("instrument_changes", []))]},
                    key=lambda f: f or "",
                ),
                "channel": channels.get(track_name),
                # whether it plays (notes or automation): without a channel, one that plays has none left, one that does not gave its channel up
                "plays": not track_is_empty(state, track_name),
                # channel mode messages where they are sent, as [tick, message]: none without a channel
                "mode_messages_played": [[at, m["message"]] for m in track.get("mode_messages", []) if (at := layout.played_tick(m)) is not None and channels.get(track_name) is not None],
                # its system exclusive and sequencer-specific events where the file sends them, as [tick, the field they are in]
                "exclusive_played": [[at, "sequencer_specific" if message.is_meta else "system_exclusive"] for at, _, _, message in placed_exclusive(layout, track)],
                "clips": {name: {"author": e["author"], "revision": e["revision"]} for name, e in sorted(clips.items())},
                "notes": sorted(notes),
                "lyrics": sorted(lyrics),
                "automation": _track_curves(state, track_name, track, body, layout, compiled),
            }
        )
    return {
        "revision": state["revision"],
        "info": {
            **{k: song.get(k) for k in ("title", "key", "time_sig")},
            "bpm": tempo_points(state, layout)[0][1] if state["song"] else None,
            "reset_messages": _reset_messages(state, layout),
        },
        # Where the tempo changes, as [tick, microseconds per quarter note]: what the MIDI carries, so the studio keeps time with it.
        "tempo_points": [[tick, microseconds_per_quarter(bpm)] for tick, bpm in tempo_points(state, layout)] if state["song"] else [],
        "ppq": PPQ,
        # Every bar as [start tick, beats in the bar, beat note value]. The studio does all bar and beat arithmetic with this.
        "bars": [[bar.start, bar.numerator, bar.denominator] for bar in layout.bars],
        # The key from each point on, as [tick, key].
        "keys": _key_points(state, layout),
        "sections": [
            {"index": o.index, "name": o.name, "bars": o.bars, "start_bar": o.start_bar, "start_tick": o.start_tick, "ticks": o.ticks}
            for o in layout.occurrences
        ],
        "total_ticks": layout.end,
        "chords": structure.get("chords") or {},
        "tempo_map": structure.get("tempo_map") or [],
        "tracks": tracks,
        "drum_names": {str(k): v for k, v in DRUM_NOTES.items()},
        "main_agent": main_agent(state),  # who a track goes back to when the person unlocks it
        "tags": tag_listing(state, layout, with_deleted=True),
    }


def _track_curves(state: dict[str, Any], track_name: str, track: dict[str, Any], body: dict[str, Any], layout: Layout, compiled: dict[str, Compiled]) -> list[dict[str, Any]]:
    """What changes over time on a track, as the MIDI carries it: each value holds until the next point.

    Listed are the controllers the clips write, pitch bend (in semitones),
    channel pressure, key pressure by pitch, NRPN values, and the sustain pedal
    when it was added automatically.
    """
    sent = track_automation(state, track, body, layout, compiled)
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


def _key_points(state: dict[str, Any], layout: Layout) -> list[list[Any]]:
    song = state["song"]
    if not song:
        return []
    return [[0, song["key"]], *([at, change["key"]] for change in song.get("key_changes") or [] if (at := layout.played_tick(change)) is not None)]


def section_view(state: dict[str, Any], section: str) -> dict[str, Any]:
    layout = song_layout(state)
    section = layout.section(section, where="section")
    occurrences = layout.of(section)
    clips = {}
    for track_name, _ in ordered_tracks(state):
        entry = state["clips"].get(track_name, {}).get(section)
        if entry:
            clips[track_name] = {
                "kind": entry["clip"].get("kind"),
                "author": entry["author"],
                "revision": entry["revision"],
                **clip_brief(state, layout, track_name, entry["clip"]),
            }
    return {
        "section": section,
        "bars": occurrences[0].bars,
        "start_bars": [occurrence.start_bar for occurrence in occurrences],
        "chords": (state.get("structure") or {}).get("chords", {}).get(section),
        "clips": clips,
    }


def clip_brief(state: dict[str, Any], layout: Layout, track_name: str, clip: dict[str, Any]) -> dict[str, Any]:
    """What a written clip holds: how many notes, their range (drum numbers on a drum track), how many carry a lyric,
    and the automation by name."""
    compiled = layout.compile_clip(clip, where=f"{track_name}@{clip['section']}")
    drums = is_drums(state, state["tracks"][track_name]["instrument"])
    name = str if drums else pitch_name
    pitches = [note.pitch for note in compiled.notes]
    return {
        "notes": len(compiled.notes),
        "range": f"{name(min(pitches))}-{name(max(pitches))}" if pitches else None,
        "lyrics": sum(1 for note in compiled.notes if note.lyric is not None),
        "automation": curve_names(compiled.curves, drums=drums),
    }


def curve_names(curves: tuple[Curve, ...], *, drums: bool) -> list[str]:
    """Which automation a compiled clip carries, by the names the studio shows, in the order the clip lists its curves."""
    return [curve_name(curve.kind, curve.number, drums=drums) for curve in curves]


def clip_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    """The clip exactly as it was written: the thing to edit and send back to rewrite it."""
    section = song_layout(state).section(section, where="section")
    track, _ = track_of(state, track)
    entry = state["clips"].get(track, {}).get(section)
    if entry is None:
        return {"track": track, "section": section, "clip": None, "hint": f"{track} has no clip in {section} yet."}
    return {"track": track, "section": section, "clip": entry["clip"], "author": entry["author"], "revision": entry["revision"]}


def notes_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    layout = song_layout(state)
    section = layout.section(section, where="section")
    track, _ = track_of(state, track)
    entry = state["clips"].get(track, {}).get(section)
    grid = layout.grids[section]
    notes: list[list[Any]] = []
    drums = is_drums(state, state["tracks"][track]["instrument"])
    compiled = layout.compile_clip(entry["clip"], where=f"{track}@{section}") if entry else None
    if compiled:
        # Drum hits are drum numbers (36 kick, 38 snare), not pitches.
        notes = [[format_position(n.start, grid), n.pitch if drums else pitch_name(n.pitch), n.duration, n.velocity] for n in compiled.notes]
    return {
        "track": track,
        "section": section,
        "format": ["position (bar:beat:tick in the section)", "pitch (a drum number on a drum track)", "duration (ticks, PPQ 480)", "velocity"],
        "notes": notes,
        "automation": curve_names(compiled.curves, drums=drums) if compiled else [],
    }
