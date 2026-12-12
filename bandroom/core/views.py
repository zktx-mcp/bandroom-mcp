"""Read views of the state: compact ones for AI callers (summary by default) and the whole-song timeline for the studio."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from bandroom.core.tags import describe_location, listing as tag_listing
from bandroom.core.gm import DRUM_NOTES, instrument_name
from bandroom.core.layout import OCCURRENCE_POSITIONED, Layout, Occurrence, selector_text, setting_rows, settings_occurrence, song_layout, transposed_pitch
from bandroom.core.placed import placed_notes
from bandroom.core.inputs import find_name, track_of
from bandroom.core.state import SONG_PLACED, SONG_UNSETTABLE, TRACK_EXTRAS, TRACK_PLACED, agents, is_drums, latest_version, library_body, main_agent, ordered_tracks, written_entry
from bandroom.dsl.compile import Compiled, clip_positions, part_of
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import PPQ, chord_bars, chord_places, format_position, pitch_name
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, Curve, curve_name, parameter_description
from bandroom.export.effects import DEFAULT_TYPES, EFFECTS
from bandroom.export.automation import track_automation
from bandroom.export.mix import SUSTAIN, track_mix
from bandroom.export.smf import instruments_played, placed_exclusive, track_channels
from bandroom.export.system_exclusive import reset_system
from bandroom.export.tempo import key_points, microseconds_per_quarter, tempo_points
from bandroom.jsonutil import same_value

def not_played(state: dict[str, Any], layout: Layout, *, owner: str | None = "") -> list[str]:
    """What the song keeps but does not play, one line per list entry, tempo change, section's chords or clip:
    "markers[1] at bar 9", "Lead.mode_messages[0] at bar 5",
    "tempo_map[2] at bar 9", "chords.A: bars 5-8", "Piano@A: notes[4-9], bend.points[2]", "Piano@B: all (section B is out
    of the song)". It plays again when the song has that place again. ``owner``: all of it (""), the song's own (None)
    or a track's (its name)."""
    return _lines([item for item in not_played_items(state, layout) if owner == "" or item.owner == owner], prefixed=owner == "")


def returned(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What a change brought back: each thing the song kept but did not play before it that plays, the same thing, after
    it, listed as ``not_played`` lists it under the names it has now (a tag whose music is in the song again: "tag
    bridge")."""
    layout = song_layout(after)
    playing = _Playing(after, layout)
    return _lines([found for item in not_played_items(before, song_layout(before)) if (found := playing.find(item.key)) is not None], prefixed=True)


@dataclass(frozen=True)
class NotPlayed:
    """One thing kept but not played: whose it is (None: the song's; or a track's name), the line it is listed on ("":
    a line of its own), what it is there (text, or a numbered entry such as ("notes", 4) that joins its neighbours),
    and what it is however names and lists around it change (``key``)."""

    owner: str | None
    line: str
    what: str | tuple[str, int]
    key: tuple[Any, ...]


def not_played_answer(state: dict[str, Any], before: dict[str, Any] | None = None) -> dict[str, Any]:
    """For the answer to a change to the song's bars or what is placed on them: what is kept on bars or beats the song
    does not have now, or in sections out of it, when there is any; and, after a change to the bars (from the song
    ``before``), what it brought back."""
    off, back = not_played(state, song_layout(state)), returned(before, state) if before else []
    return {**({"not_played": off} if off else {}), **({"returned": back} if back else {})}


def not_played_items(state: dict[str, Any], layout: Layout) -> list[NotPlayed]:
    """Each thing the song keeps but does not play: list entries and tempo changes on bars or beats the song does not
    have, chords and clip notes and points on bars or beats their section does not have, the chords and clips of
    sections out of the song, and the tags on music out of it ("tag bridge"; not those of a deleted track, which does
    not come back)."""
    out: list[NotPlayed] = []
    if not layout.bars:
        return out
    song = state["song"] or {}
    structure = state.get("structure") or {}
    sections = structure["sections"]
    ids = {name: section["id"] for name, section in sections.items()}
    for field in SONG_PLACED:
        out += [NotPlayed(None, "", f"{field}[{i}] at bar {item['bar']}", ("song", field, _same(written_entry(item)))) for i, item in enumerate(song.get(field) or []) if layout.not_played(item)]
    for row in structure["occurrence_settings"]:
        occurrence = settings_occurrence(layout, row["occurrence"])
        selector = selector_text(row["occurrence"])
        kind, value = next(iter(row["occurrence"].items()))
        if kind == "last":
            value = ids[value]
        for field in ("repeat_bars", "appended_bars", "transpose"):
            if field in row and (occurrence is None or field == "repeat_bars" and row[field]["to_bar"] > layout.section_lengths[occurrence.section]):
                out.append(NotPlayed(None, selector, field, ("settings", kind, value, field, _same(row[field]))))
        for field in OCCURRENCE_POSITIONED:
            for i, item in enumerate(row.get(field, [])):
                if occurrence is None or occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is None:
                    out.append(NotPlayed(None, selector, (field, i), ("settings", kind, value, field, _same(item))))
    lengths = layout.lengths()
    for section, data in sorted(sections.items()):
        for i, change in enumerate(data.get("time_sig_changes", [])):
            if change["bar"] > lengths.get(section, 0):
                out.append(NotPlayed(None, section, ("time_sig_changes", i), ("signature", ids[section], _same(change))))
        line, out_of_song = f"chords.{section}", f"all (section {section} is out of the song)"
        for n, chords in enumerate(chord_bars(data.get("chords")), start=1):
            if n > lengths.get(section, 0):
                what = out_of_song if section not in lengths else ("bar", n)
                out.extend(NotPlayed(None, line, what, ("chord", ids[section], n, start, chord)) for chord, start in zip(chords, chord_places(chords)))
    for track_name, track in ordered_tracks(state):
        for field in TRACK_PLACED:
            out += [
                NotPlayed(track_name, "", f"{field}[{i}] at bar {item['bar']}", ("track", track["id"], field, _same(written_entry(item))))
                for i, item in enumerate(track.get(field) or [])
                if layout.not_played(item)
            ]
        compiled = layout.compile_track(track_name, state["clips"].get(track_name, {}))
        for section, entry in sorted(state["clips"].get(track_name, {}).items()):
            where = f"{track_name}@{section}"
            if section in lengths:
                places = [place for place, _ in compiled[section].not_played]
                out += [NotPlayed(track_name, where, _numbered(place), ("clip", track["id"], ids.get(section), part_of(entry["clip"], place))) for place in places]
                drums = is_drums(state, track["instrument"])
                for occurrence in layout.of(section):
                    line = f"{where} ({occurrence.id})"
                    for note in compiled[section].notes:
                        if transposed_pitch(note.pitch, occurrence, drums=drums) is None:
                            out.append(NotPlayed(track_name, line, ("notes", note.index), ("transpose", track["id"], occurrence.id, part_of(entry["clip"], Place("notes", note.index)))))
                    for curve in compiled[section].curves:
                        if curve.kind == "key_pressure" and transposed_pitch(curve.number, occurrence, drums=drums) is None and layout.sends(curve, occurrence):
                            out.append(NotPlayed(track_name, line, curve.place.path, ("transpose", track["id"], occurrence.id, _same(entry["clip"]["key_pressure"][curve.place.index]))))
            else:
                out_of_song = f"all (section {section} is out of the song)"
                out += [NotPlayed(track_name, where, out_of_song, ("clip", track["id"], ids.get(section), part_of(entry["clip"], place))) for place, _ in clip_positions(entry["clip"])]
    for name, tag in sorted(state.get("tags", {}).items()):
        found = None if tag["deleted"] else describe_location(state, layout, tag["location"])
        if found and found.get("missing") and not found.get("missing_tracks"):
            out.append(NotPlayed(None, "", f"tag {name}", ("tag", name)))
    return out


def _same(item: dict[str, Any]) -> str:
    """A list entry as itself, whatever its index."""
    return same_value(item)


def _numbered(place: Place) -> tuple[str, int]:
    """A note or point as a numbered entry: ("notes", 4), ("controllers[0].points", 2)."""
    return (place.field, place.index or 0) if place.point is None else (f"{place._replace(point=None).path}.points", place.point)


class _Playing:
    """Finds, in a song as a change left it, a thing by its ``NotPlayed.key``: where it is listed when it plays there,
    else None (it is kept still, or is gone)."""

    def __init__(self, state: dict[str, Any], layout: Layout) -> None:
        self.state, self.layout = state, layout
        structure = state.get("structure") or {}
        self.sections = {section["id"]: name for name, section in structure.get("sections", {}).items()}
        self.tracks = {track["id"]: name for name, track in state["tracks"].items()}
        self.played: dict[tuple[Any, ...], dict[Any, list[Any]]] = {}  # a list's or a clip's played things by what each is

    def find(self, key: tuple[Any, ...]) -> tuple[str | None, str, str | tuple[str, int]] | None:
        kind, *rest = key
        if kind == "song":
            return self._entry(None, self.state["song"], *rest)
        if kind == "track":
            track_id, field, same = rest
            name = self.tracks.get(track_id)
            return self._entry(name, self.state["tracks"][name], field, same) if name else None
        if kind == "settings":
            scope, value, field, same = rest
            if scope == "last":
                value = self.sections.get(value)
            selector = {scope: value}
            occurrence = settings_occurrence(self.layout, selector)
            if occurrence is None:
                return None
            rows = self.state["structure"]["occurrence_settings"]
            row = next((row for row in rows if row["occurrence"] == selector), {})
            if field in OCCURRENCE_POSITIONED:
                return self._take(("settings", scope, value, field), same, lambda: (
                    (_same(item), (None, selector_text(selector), (field, i))) for i, item in enumerate(row.get(field, []))
                    if occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is not None
                ))
            if field in row and _same(row[field]) == same and (field != "repeat_bars" or row[field]["to_bar"] <= self.layout.section_lengths[occurrence.section]):
                return None, selector_text(selector), field
            return None
        if kind == "tag":
            tag = self.state.get("tags", {}).get(rest[0])
            found = None if tag is None or tag["deleted"] else describe_location(self.state, self.layout, tag["location"])
            return (None, "", f"tag {rest[0]}") if found and not found.get("missing") else None
        if kind == "transpose":
            track_id, id_, part = rest
            name = self.tracks.get(track_id)
            occurrence = settings_occurrence(self.layout, {"id": id_})
            if name is None or occurrence is None:
                return None
            entry = self.state["clips"].get(name, {}).get(occurrence.section)
            if entry is None:
                return None
            clip = entry["clip"]
            where = f"{name}@{occurrence.section} ({id_})"
            compiled = self.layout.compile_clip(clip, where=where)
            drums = is_drums(self.state, self.state["tracks"][name]["instrument"])
            def played():
                for note in compiled.notes:
                    if transposed_pitch(note.pitch, occurrence, drums=drums) is not None:
                        yield part_of(clip, Place("notes", note.index)), (name, where, ("notes", note.index))
                for curve in compiled.curves:
                    if curve.kind == "key_pressure" and self.layout.curve_plays(curve, occurrence, drums=drums):
                        yield _same(clip["key_pressure"][curve.place.index]), (name, where, curve.place.path)
            return self._take(("transpose", name, id_), part, played)
        section = self.sections.get(rest[1] if kind == "clip" else rest[0])
        if section is None or section not in self.layout.lengths():
            return None
        if kind == "signature":
            data = self.state["structure"]["sections"][section]
            return self._take(("signature", section), rest[1], lambda: (
                (_same(change), (None, section, ("time_sig_changes", i))) for i, change in enumerate(data.get("time_sig_changes", []))
                if change["bar"] <= self.layout.section_lengths[section]
            ))
        if kind == "chord":
            _, n, start, chord = rest  # the same chord: on the same beat of the same bar
            chords = chord_bars(self.state["structure"]["sections"][section].get("chords"))
            if n > self.layout.lengths()[section] or n > len(chords):
                return None
            bar = chords[n - 1]
            return (None, f"chords.{section}", ("bar", n)) if (chord, start) in zip(bar, chord_places(bar)) else None
        track_id, _, part = rest  # the same note or point (``part_of``), wherever it is in the clip now
        track = self.tracks.get(track_id)
        entry = self.state["clips"].get(track, {}).get(section) if track else None
        if entry is None:
            return None
        where = f"{track}@{section}"
        clip = entry["clip"]

        def played() -> Iterable[tuple[Any, Any]]:
            kept = {found for found, _ in self.layout.compile_clip(clip, where=where).not_played}
            return ((part_of(clip, place), (track, where, _numbered(place))) for place, _ in clip_positions(clip) if place not in kept)

        return self._take(("clip", track, section), part, played)

    def _entry(self, owner: str | None, holder: dict[str, Any], field: str, same: str) -> tuple[str | None, str, str] | None:
        def matches() -> Iterable[tuple[Any, Any]]:
            items = [
                (_same(written_entry(item)), None if self.layout.not_played(item) else (owner, "", f"{field}[{i}] at bar {item['bar']}"))
                for i, item in enumerate(holder.get(field) or [])
            ]
            # Match entries that are still kept before a played entry with the same value.
            return sorted(items, key=lambda pair: pair[1] is not None)

        return self._take(("list", owner, field), same, matches)

    def _take(self, holder: tuple[Any, ...], thing: Any, matches: Callable[[], Iterable[tuple[Any, Any]]]) -> Any:
        """Find the first equal entry in the match order, consuming it once.

        A matching entry maps to its listing or to None if it is still kept.
        """
        if holder not in self.played:
            index: dict[Any, list[Any]] = {}
            for same, found in reversed(list(matches())):  # each list ends with the first
                index.setdefault(same, []).append(found)
            self.played[holder] = index
        found = self.played[holder].get(thing)
        return found.pop() if found else None


def _lines(items: Iterable[NotPlayed | tuple[str | None, str, str | tuple[str, int]]], *, prefixed: bool) -> list[str]:
    """Things kept but not played as lines: those of one line joined, with runs of neighbouring entries ("notes[4]",
    "notes[5]"; bar 5, bar 6) written as one ("notes[4-5]", "bars 5-6"), and the same text once. ``prefixed``: a track's
    entries on lines of their own carry its name ("Lead.mode_messages[0] at bar 5")."""
    groups: list[tuple[str, list[str | tuple[str, int]]]] = []
    by_line: dict[str, list[str | tuple[str, int]]] = {}
    for item in items:
        owner, line, what = (item.owner, item.line, item.what) if isinstance(item, NotPlayed) else item
        if not line:
            groups.append(("", [f"{owner}.{what}" if prefixed and owner else what]))
        elif line in by_line:
            by_line[line].append(what)
        else:
            groups.append((line, by_line.setdefault(line, [what])))
    out = []
    for line, whats in groups:
        if not line:
            out.append(str(whats[0]))
            continue
        out.append(f"{line}: {_joined(whats)}")
    return out


def _joined(whats: list[str | tuple[str, int]]) -> str:
    """The things of one line joined, with runs of neighbouring entries written as one: "notes[4-5], bend.points[2]"."""
    runs: list[list[Any]] = []  # [prefix, first, last] or [text]
    for what in whats:
        if isinstance(what, tuple) and runs and len(runs[-1]) == 3 and runs[-1][0] == what[0] and runs[-1][2] in (what[1] - 1, what[1]):
            runs[-1][2] = what[1]
        elif isinstance(what, tuple):
            runs.append([what[0], what[1], what[1]])
        elif not runs or runs[-1] != [what]:
            runs.append([what])
    return ", ".join(_run(run) for run in runs)


def _run(run: list[Any]) -> str:
    if len(run) == 1:
        return run[0]
    prefix, first, last = run
    if prefix == "bar":
        return f"bars {first}-{last}" if last > first else f"bar {first}"
    return f"{prefix}[{first}-{last}]" if last > first else f"{prefix}[{first}]"


def song_heading(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    """What every view of the song starts with: its title, key, starting tempo and time signature, length in bars
    and revision (laid out as ``layout``)."""
    song = state["song"] or {}
    return {
        "title": song.get("title"),
        "key": key_points(state, layout)[0][1] if song else None,
        "bpm": next(bpm for tick, bpm in reversed(tempo_points(state, layout)) if tick == 0) if song else None,
        "time_sig": str(layout.bars[0].time_sig) if layout.bars else song.get("time_sig"),
        "bar_count": layout.total_bars,
        "revision": state["revision"],
    }


def occurrence_list(occurrences: Iterable[Occurrence]) -> list[dict[str, Any]]:
    """Occurrences in playing order, with their performed bar ranges."""
    return [{"id": o.id, "section": o.section, "start_bar": o.start_bar, "bars": o.bars} for o in occurrences]


def song_brief(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    return {**song_heading(state, layout), "occurrences": occurrence_list(layout.occurrences), "track_count": len(state["tracks"])}


READ_MORE = "get_state detail: 'song' (info, chords), 'section' (settings), 'track'. get_tags for tags and memos."


def summary(state: dict[str, Any]) -> dict[str, Any]:
    """The opening, order, tracks and counts, with links to detailed reads."""
    layout = song_layout(state)
    return {
        **song_heading(state, layout),
        "occurrences": occurrence_list(layout.occurrences),
        "seconds": song_seconds(state, layout),
        "tracks": [_track_brief(state, track_name, track) for track_name, track in ordered_tracks(state)],
        "agents": [{"agent_id": agent_id, "role": body["role"]} for agent_id, body in agents(state).items()],
        "tag_count": sum(not tag["deleted"] for tag in state.get("tags", {}).values()),
        **({"not_played_count": len(off)} if (off := not_played_items(state, layout)) else {}),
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
        "starting_values": {key: song.get(key) for key in ("time_sig", "bpm", "key")},
        **{field: [written_entry(item) for item in song[field]] for field in SONG_PLACED if field in song},
        **{field: song[field] for field in SONG_UNSETTABLE if field in song},
        "sections": sorted(structure.get("sections", {})),
        "chords": _chord_charts(structure),
        "seconds": song_seconds(state, layout),
        "effects": effects_view(state),
        "library": library,
        **({"not_played": off} if (off := not_played(state, layout, owner=None)) else {}),
    }


def track_view(state: dict[str, Any], track: str) -> dict[str, Any]:
    """One track whole: its instrument, the mix it plays with, its settings, the sections it plays and what it keeps but
    does not play."""
    track, _ = track_of(state, track)
    layout = song_layout(state)
    off = not_played(state, layout, owner=track)
    return {**describe_track(state, track), "sections": sorted(s for s in state["clips"].get(track, {}) if s in layout.lengths()), **({"not_played": off} if off else {})}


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
        **{field: [written_entry(item) for item in current[field]] for field in TRACK_PLACED if field in current},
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


def _chord_charts(structure: dict[str, Any]) -> dict[str, str]:
    return {name: section["chords"] for name, section in structure.get("sections", {}).items() if "chords" in section}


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
        placed = placed_notes(layout, compiled, drums=bool(body.get("drums")))
        notes = [[p.start, p.note.duration, p.pitch, p.note.velocity] for p in placed]
        lyrics = [[p.start, p.note.duration, p.note.lyric] for p in placed if p.note.lyric is not None]
        tracks.append(
            {
                **describe_track(state, track_name),
                "program": body["program"],
                # every soundfont the track's channel plays from (none without one); null is the default one
                "soundfonts": sorted({body.get("soundfont") for _, body in instruments_played(state, layout, track, channels.get(track_name))}, key=lambda f: f or ""),
                "channel": channels.get(track_name),
                # whether it plays (notes or automation): without a channel, one that plays has none left, one that does not gave its channel up
                "plays": layout.plays(track_name, clips, drums=bool(body.get("drums"))),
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
    heading = song_heading(state, layout)
    return {
        "revision": state["revision"],
        "info": {
            **{k: heading[k] for k in ("title", "key", "time_sig", "bpm")},
            "reset_messages": _reset_messages(state, layout),
        },
        # Where the tempo changes, as [tick, microseconds per quarter note]: what the MIDI carries, so the studio keeps time with it.
        "tempo_points": [[tick, microseconds_per_quarter(bpm)] for tick, bpm in tempo_points(state, layout)] if state["song"] else [],
        "ppq": PPQ,
        # Every bar as [start tick, beats in the bar, beat note value]. The studio does all bar and beat arithmetic with this.
        "bars": [[bar.start, bar.numerator, bar.denominator] for bar in layout.bars],
        # The key from each point on, as [tick, key].
        "keys": [list(point) for point in key_points(state, layout)] if song else [],
        "occurrences": [
            {**row, "start_tick": occurrence.start_tick, "ticks": occurrence.ticks}
            for row, occurrence in zip(occurrence_list(layout.occurrences), layout.occurrences)
        ],
        "total_ticks": layout.end,
        "chords": _chord_charts(structure),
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


def section_view(state: dict[str, Any], section: str) -> dict[str, Any]:
    layout = song_layout(state)
    section = layout.section(section, where="section", retained=True)
    data = state["structure"]["sections"][section]
    occurrences = layout.of(section)
    clips = {}
    for track_name, _ in ordered_tracks(state):
        entry = state["clips"].get(track_name, {}).get(section)
        if entry and occurrences:
            clips[track_name] = {
                "kind": entry["clip"].get("kind"),
                "author": entry["author"],
                "revision": entry["revision"],
                **clip_brief(state, layout, track_name, entry["clip"]),
            }
    return {
        "section": section,
        "bars": data["bars"],
        **({"written_bars": data["written_bars"]} if "written_bars" in data else {}),
        "time_sig": data["time_sig"],
        "time_sig_changes": data.get("time_sig_changes", []),
        "chords": data.get("chords"),
        **{key: data[key] for key in ("bpm", "key", "pedal_lifts") if key in data},
        "occurrences": occurrence_list(occurrences),
        "occurrence_settings": setting_rows(state["structure"], section),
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
        "automation": curve_names(layout, clip["section"], compiled.curves, drums=drums),
    }


def curve_names(layout: Layout, section: str, curves: tuple[Curve, ...], *, drums: bool) -> list[str]:
    """Which automation a compiled clip plays, by the names the studio shows, in the order the clip lists its curves:
    those that send something where the section plays (``Layout.curve_plays``)."""
    return [curve_name(curve.kind, curve.number, drums=drums) for curve in curves if any(layout.curve_plays(curve, o, drums=drums) for o in layout.of(section))]


def clip_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    """The clip exactly as it was written: the thing to edit and send back to rewrite it, with what it keeps but does not
    play, which a rewrite leaves as it is. A section taken out of the song keeps its clips, and they can be read too."""
    layout = song_layout(state)
    track, _ = track_of(state, track)
    section = layout.section(section, where="section", retained=True)
    entry = state["clips"].get(track, {}).get(section)
    if entry is None:
        return {"track": track, "section": section, "clip": None, "hint": f"{track} has no clip in {section} yet."}
    off = [item.what for item in not_played_items(state, layout) if item.owner == track and item.line == f"{track}@{section}"]
    return {"track": track, "section": section, "clip": entry["clip"], "author": entry["author"], "revision": entry["revision"], **({"not_played": _joined(off)} if off else {})}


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
        "automation": curve_names(layout, section, compiled.curves, drums=drums) if compiled else [],
    }
