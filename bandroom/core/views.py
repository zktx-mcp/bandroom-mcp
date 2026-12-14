"""Read views of the state: compact ones for AI callers (summary by default) and the whole-song timeline for the studio."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from bandroom.core.tags import authors as tag_authors, describe_location, listing as tag_listing, live_tags, shown as tag_shown, tag_made_at
from bandroom.core.gm import DRUM_NOTES, instrument_name
from bandroom.core.layout import OCCURRENCE_POSITIONED, among, clip_label, Layout, Occurrence, entry_identity, governed, identified_selector, section_names_by_id, repeat_fits, selector_identity, selector_text, settings_by_selector, setting_rows, settings_occurrence, song_layout
from bandroom.core.inputs import find_name, in_song, track_of
from bandroom.core.matching import OneForOne
from bandroom.core.state import SONG_PLACED, SONG_UNSETTABLE, TRACK_EXTRAS, TRACK_PLACED, agents, body_drums, is_drums, latest_version, library_body, library_ref, main_agent, ordered_tracks, track_names_by_id, written_entry
from bandroom.dsl.compile import clip_positions, part_of
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import PPQ, chord_bars, chord_marks, format_position, pitch_name
from bandroom.dsl.automation import Curve, bend_range_of, curve_name
from bandroom.export.effects import EFFECTS
from bandroom.export.mix import track_mix
from bandroom.midi.numbers import DATA_BYTE_MAX, DATA_BYTES, SUSTAIN
from bandroom.export.smf import event_order, lyric_events, sending
from bandroom.core.held import Held, HeldSeries, Point, series
from bandroom.spans import from_start, starts_in, value_at
from bandroom.errors import BandroomError
from bandroom.export.tempo import key_spans, time_map
from bandroom.jsonutil import same_value

def not_played(state: dict[str, Any], layout: Layout, *, owner: str | None = "", reached: Callable[[tuple[Any, ...]], bool] | None = None) -> list[str]:
    """What the song keeps but does not play, one line per list entry, tempo change, section's chords or clip:
    "markers[1] at bar 9", "Lead.mode_messages[0] at bar 5",
    "tempo_map[2] at bar 9", "chords.A: bars 5-8", "Piano@A: notes[4-9], bend.points[2]", "Piano@B: all (section B is out
    of the song)". It plays again when the song has that place again. ``owner``: all of it (""), the song's own (None)
    or a track's (its name). ``reached``: only the things whose ``NotPlayed.key`` it accepts."""
    items = [item for item in not_played_items(state, layout) if (owner == "" or item.owner == owner) and (reached is None or reached(item.key))]
    return _lines(items, prefixed=owner == "")


def returned(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What a change brought back, as lines (``returned_items``)."""
    return lines(returned_items(before, after))


def returned_items(before: dict[str, Any], after: dict[str, Any]) -> list[NotPlayed]:
    """What a change brought back: each thing the song kept but did not play before it that plays, the same thing, after
    it, under the names it has now (a tag whose music is in the song again: "tag bridge"), with the key it had."""
    layout = song_layout(after)
    playing = _Playing(after, layout)
    return [NotPlayed(*found, item.key) for item in not_played_items(before, song_layout(before)) if (found := playing.find(item.key)) is not None]


def lines(items: Iterable[NotPlayed]) -> list[str]:
    """Things kept but not played, or brought back, as the answers list them: one line per list entry, tempo change,
    section's chords or clip, a track's own entries carrying its name."""
    return _lines(items, prefixed=True)


@dataclass(frozen=True)
class NotPlayed:
    """One thing kept but not played: whose it is (None: the song's; or a track's name), the line it is listed on ("":
    a line of its own), what it is there (text, or a numbered entry such as ("notes", 4) that joins its neighbours),
    and what it is however names and lists around it change (``key``)."""

    owner: str | None
    line: str
    what: str | tuple[str, int]
    key: tuple[Any, ...]


def _listed(field: str, i: int, item: dict[str, Any]) -> tuple[str, str]:
    """A positioned list entry as the kept-and-played reads know it: what it is (``entry_identity`` of it as written),
    and how a line names it ("tempo_changes[2] at bar 9")."""
    return entry_identity(written_entry(item)), f"{field}[{i}] at bar {item['bar']}"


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
        out += [NotPlayed(None, "", text, ("song", field, same)) for i, item in enumerate(song.get(field) or []) if layout.not_played(item) for same, text in [_listed(field, i, item)]]
    for row in structure["occurrence_settings"]:
        selector = selector_text(row["occurrence"])
        kind, value = selector_identity(row["occurrence"], sections)
        for field in ("repeat_bars", "appended_bars", "transpose"):
            occurrence = governed(layout, row["occurrence"], field)
            if field in row and (occurrence is None or field == "repeat_bars" and not repeat_fits(row[field], layout.section_lengths[occurrence.section])):
                out.append(NotPlayed(None, selector, field, ("settings", kind, value, field, _same(row[field]))))
        for field in OCCURRENCE_POSITIONED:
            occurrence = governed(layout, row["occurrence"], field)
            for i, item in enumerate(row.get(field, [])):
                if occurrence is None or occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is None:
                    out.append(NotPlayed(None, selector, (field, i), ("settings", kind, value, field, entry_identity(item))))
    lengths = layout.lengths()
    for section, data in sorted(sections.items()):
        for i, change in enumerate(data.get("time_sig_changes", [])):
            if not layout.holds_bar(section, change["bar"]):
                out.append(NotPlayed(None, section, ("time_sig_changes", i), ("signature", ids[section], _same(change))))
        line, out_of_song = f"chords.{section}", f"all (section {section} is out of the song)"
        for n, chords in enumerate(chord_bars(data.get("chords")), start=1):
            if not layout.holds_bar(section, n):
                what = out_of_song if section not in lengths else ("bar", n)
                beats = layout.grids[section].time_sig(n).numerator
                out.extend(NotPlayed(None, line, what, ("chord", ids[section], n, start, name)) for name, start in chord_marks(chords, beats))
    for track_name, track in ordered_tracks(state):
        for field in TRACK_PLACED:
            out += [
                NotPlayed(track_name, "", text, ("track", track["id"], field, same))
                for i, item in enumerate(track.get(field) or [])
                if layout.not_played(item)
                for same, text in [_listed(field, i, item)]
            ]
        compiled = layout.compile_track(track_name, state["clips"].get(track_name, {}))
        for section, entry in sorted(state["clips"].get(track_name, {}).items()):
            where = clip_label(track_name, section)
            if section in lengths:
                places = [place for place, _ in compiled[section].not_played]
                out += [NotPlayed(track_name, where, _numbered(place), ("clip", track["id"], ids.get(section), part_of(entry["clip"], place))) for place in places]
                drums = is_drums(state, track["instrument"])
                for occurrence in layout.of(section):
                    line = f"{where} ({occurrence.id})"
                    here = layout.standing(compiled[section], occurrence, drums=drums)
                    for note, pitch in here.notes:
                        if pitch is None:
                            out.append(NotPlayed(track_name, line, ("notes", note.index), ("transpose", track["id"], occurrence.id, part_of(entry["clip"], Place("notes", note.index)))))
                    for curve, _, outside in here.curves:
                        if outside and here.sends(curve):
                            out.append(NotPlayed(track_name, line, curve.place.path, ("transpose", track["id"], occurrence.id, _same(entry["clip"]["key_pressure"][curve.place.index]))))
            else:
                out_of_song = f"all (section {section} is out of the song)"
                out += [NotPlayed(track_name, where, out_of_song, ("clip", track["id"], ids.get(section), part_of(entry["clip"], place))) for place, _ in clip_positions(entry["clip"])]
    for name, tag in sorted(state.get("tags", {}).items()):
        found = describe_location(state, layout, tag["location"]) if tag_shown(tag, with_deleted=False) else None
        if found and found.get("missing") and not found.get("missing_tracks"):
            out.append(NotPlayed(None, "", f"tag {name}", ("tag", tag["revision"])))  # known by its id, whatever its name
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
        self.sections = section_names_by_id(structure.get("sections", {}))
        self.tracks = track_names_by_id(state)
        self.played: dict[tuple[Any, ...], OneForOne] = {}  # a list's or a clip's played things by what each is

    def find(self, key: tuple[Any, ...]) -> tuple[str | None, str, str | tuple[str, int]] | None:
        kind, *rest = key
        if kind == "song":
            return self._entry(None, self.state["song"], *rest)
        if kind == "track":
            track_id, field, same = rest
            name = self.tracks.get(track_id)
            return self._entry(name, self.state["tracks"][name], field, same) if name else None
        if kind == "settings":
            scope, identity, field, same = rest
            selector = identified_selector((scope, identity), self.sections)
            value = selector[scope]
            occurrence = governed(self.layout, selector, field)
            if occurrence is None:
                return None
            row = settings_by_selector(self.state["structure"]["occurrence_settings"]).get((scope, value), {})
            if field in OCCURRENCE_POSITIONED:
                return self._take(("settings", scope, value, field), same, lambda: (
                    (entry_identity(item), (None, selector_text(selector), (field, i))) for i, item in enumerate(row.get(field, []))
                    if occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is not None
                ))
            if field in row and _same(row[field]) == same and (field != "repeat_bars" or repeat_fits(row[field], self.layout.section_lengths[occurrence.section])):
                return None, selector_text(selector), field
            return None
        if kind == "tag":
            name = tag_made_at(self.state, rest[0])
            tag = None if name is None else self.state["tags"][name]
            found = describe_location(self.state, self.layout, tag["location"]) if tag is not None and tag_shown(tag, with_deleted=False) else None
            return (None, "", f"tag {name}") if found and not found.get("missing") else None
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
            where = f"{clip_label(name, occurrence.section)} ({id_})"
            compiled = self.layout.compile_clip(clip, where=where)
            drums = is_drums(self.state, self.state["tracks"][name]["instrument"])
            here = self.layout.standing(compiled, occurrence, drums=drums)

            def played():
                for note, pitch in here.notes:
                    if pitch is not None:
                        yield part_of(clip, Place("notes", note.index)), (name, where, ("notes", note.index))
                for curve, _, _ in here.curves:
                    if curve.kind == "key_pressure" and here.plays(curve):
                        yield _same(clip["key_pressure"][curve.place.index]), (name, where, curve.place.path)
            return self._take(("transpose", name, id_), part, played)
        section = self.sections.get(rest[1] if kind == "clip" else rest[0])
        if section is None or section not in self.layout.lengths():
            return None
        if kind == "signature":
            data = self.state["structure"]["sections"][section]
            return self._take(("signature", section), rest[1], lambda: (
                (_same(change), (None, section, ("time_sig_changes", i))) for i, change in enumerate(data.get("time_sig_changes", []))
                if self.layout.holds_bar(section, change["bar"], in_order=False)
            ))
        if kind == "chord":
            _, n, start, name = rest  # the same chord: its name, on the same beat of the same bar
            chords = chord_bars(self.state["structure"]["sections"][section].get("chords"))
            if not self.layout.holds_bar(section, n) or not among(len(chords), n):
                return None
            beats = self.layout.grids[section].time_sig(n).numerator
            return (None, f"chords.{section}", ("bar", n)) if (name, start) in chord_marks(chords[n - 1], beats) else None
        track_id, _, part = rest  # the same note or point (``part_of``), wherever it is in the clip now
        track = self.tracks.get(track_id)
        entry = self.state["clips"].get(track, {}).get(section) if track else None
        if entry is None:
            return None
        where = clip_label(track, section)
        clip = entry["clip"]

        def played() -> Iterable[tuple[Any, Any]]:
            kept = {found for found, _ in self.layout.compile_clip(clip, where=where).not_played}
            return ((part_of(clip, place), (track, where, _numbered(place))) for place, _ in clip_positions(clip) if place not in kept)

        return self._take(("clip", track, section), part, played)

    def _entry(self, owner: str | None, holder: dict[str, Any], field: str, same: str) -> tuple[str | None, str, str] | None:
        def matches() -> Iterable[tuple[Any, Any]]:
            items = [
                (same, None if self.layout.not_played(item) else (owner, "", text))
                for i, item in enumerate(holder.get(field) or [])
                for same, text in [_listed(field, i, item)]
            ]
            # Match entries that are still kept before a played entry with the same value.
            return sorted(items, key=lambda pair: pair[1] is not None)

        return self._take(("list", owner, field), same, matches)

    def _take(self, holder: tuple[Any, ...], thing: Any, matches: Callable[[], Iterable[tuple[Any, Any]]]) -> Any:
        """Find the first equal entry in the match order, consuming it once.

        A matching entry maps to its listing or to None if it is still kept.
        """
        if holder not in self.played:
            self.played[holder] = OneForOne(matches())
        return self.played[holder].take(thing)[1]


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
        "key": key_spans(state, layout)[0][1] if song else None,
        "bpm": time_map(state, layout).bpm(0) if song else None,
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
        "tag_count": len(live_tags(state)),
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
            library.setdefault(item["kind"], []).append(library_ref(item_id, latest_version(state, item_id)))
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
    """One track whole: its instrument, its mix settings, its other settings, the sections it plays and what it keeps
    but does not play."""
    track, _ = track_of(state, track)
    decided = sending(state)
    layout = decided.layout
    off = not_played(state, layout, owner=track)
    drums = is_drums(state, state["tracks"][track]["instrument"])
    # the sections where the song plays some of its clip, as the build decides what plays (``Layout.plays``)
    sections = sorted(name for name, compiled in decided.tracks[track].compiled.items() if layout.plays({name: compiled}, drums=drums))
    return {**describe_track(state, track), "sections": sections, **({"not_played": off} if off else {})}


def song_seconds(state: dict[str, Any], layout: Layout) -> float | None:
    """How long the song lasts at its tempos, in seconds (from the time map)."""
    return round(time_map(state, layout).length, 1) if layout.occurrences else None


def effects_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song's effects as written: for reverb, chorus, delay and the equalizer the settings made (an effect with none
    made is sent nothing). What the synthesizer plays them with is the performed read's."""
    chosen = state.get("effects") or {}
    return {effect: chosen.get(effect, {}) for effect in EFFECTS}


def describe_track(state: dict[str, Any], track_name: str) -> dict[str, Any]:
    """A track as written: its instrument, its mix settings (``track_mix``: its own where set, the instrument's defaults
    otherwise), its bend range, tuning and the rest of its settings. The messages the song sends are the build's, and
    what the synthesizer holds at a bar is the performed read's."""
    current = state["tracks"][track_name]
    body = library_body(state, current["instrument"])
    return {
        "track": track_name,
        "instrument": current["instrument"],
        "instrument_name": instrument_name(body),
        **({"soundfont": body["soundfont"]} if body.get("soundfont") else {}),
        "drums": body_drums(body),
        "owner": current["owner"],
        "style": current["style"],
        "mix": track_mix(body, current.get("mix")).settings(),
        "own_mix": sorted(current.get("mix", {})),
        **{field: body[field] for field in ("bank", "bank_lsb") if body.get(field)},
        "bend_range": bend_range_of(current),
        **{field: current[field] for field in TRACK_EXTRAS if field in current},
        **{field: [written_entry(item) for item in current[field]] for field in TRACK_PLACED if field in current},
    }


def _chord_charts(structure: dict[str, Any]) -> dict[str, str]:
    return {name: section["chords"] for name, section in structure.get("sections", {}).items() if "chords" in section}


def timeline(state: dict[str, Any], held: Held) -> dict[str, Any]:
    """The whole song laid out in absolute ticks, for the studio.

    The studio only draws this; every musical decision (layout, compiling clips) happens here, and what the
    synthesizer holds (each track's values and the sound it plays, the system it plays in) is the engine's, from
    ``held`` for the song as the studio performs it.
    """
    decided = sending(state)  # what the song sends: the rows read it and decide none of it again
    layout = decided.layout
    structure = state.get("structure") or {}
    song = state["song"] or {}
    played = held_series(state, held)
    tracks = []
    for track_name, track in ordered_tracks(state):
        body = library_body(state, track["instrument"])
        sent = decided.tracks[track_name]
        clips = state["clips"].get(track_name, {})
        notes = [[p.start, p.note.duration, p.pitch, p.note.velocity] for p in sent.placed]
        # the syllables in the order the file sends them (``event_order``), which the page keeps
        lyrics = [[p.start, p.note.duration, p.note.lyric] for *_, p in sorted(lyric_events(sent), key=event_order)]
        tracks.append(
            {
                "id": track["id"],  # what the studio holds the track by, from the row to the edit
                **describe_track(state, track_name),
                "program": body["program"],
                # every soundfont the track's channel plays from (none without one); null is the default one
                "soundfonts": sorted({body.get("soundfont") for _, body in sent.instruments}, key=lambda f: f or ""),
                "channel": sent.channel,
                # whether it plays (notes or automation): without a channel, one that plays has none left, one that does not gave its channel up
                "plays": sent.plays,
                # the channel mode messages sent, as a series (``bandroom.spans``): [tick, the messages sent there] from
                # each tick they are sent at, [0, null] before the first; empty without a channel
                "mode_messages_played": _mode_spans(sent.mode) if sent.channel is not None else [],
                # its system exclusive and sequencer-specific events where the file sends them, as [tick, the field they are in]
                "exclusive_played": [[at, "sequencer_specific" if message.is_meta else "system_exclusive"] for at, _, _, message in sent.exclusive],
                "clips": {name: {"author": e["author"], "revision": e["revision"]} for name, e in sorted(clips.items())},
                "notes": sorted(notes),
                "lyrics": lyrics,
                # what the synthesizer holds on its channel over the song, the values the performed read shows
                # (``HeldSeries.shown``), each as a lane; and the sound it plays
                **(_held_rows(played, sent.channel, automatic=bool(sent.automation and sent.automation.pedalled and SUSTAIN not in sent.automation.written))
                   if played is not None and sent.channel is not None else {"lanes": [], "sounds": []}),
            }
        )
    heading = song_heading(state, layout)
    times = time_map(state, layout) if song else None
    return {
        "revision": state["revision"],
        # why the song cannot be sent, and so not played (a track that plays found no channel); null when it can be
        "sending_error": decided.refused.to_dict() if decided.refused else None,
        # the performance the held values are of, and why there are none when there are none
        "performance": held.performance,
        "held_unavailable": held.unavailable,
        # the system the synthesizer plays in ("gm", "gm2", "gs" or "xg"), as [tick, system] where it changes
        "systems": [list(point) for point in played.song["system"]] if played is not None else [],
        # what the synthesizer holds for the whole song, the values the performed read shows (``HeldSeries.shown``),
        # each as a lane
        "synthesizer": _held_rows(played, None) if played is not None else {"lanes": []},
        "info": {k: heading[k] for k in ("title", "key", "time_sig", "bpm")},
        # The song's time map, as [tick, seconds, BPM from there on] at every tempo change and at the end. The studio
        # turns ticks into seconds and back only by interpolating between two of these, and shows the tempo from them.
        "time_map": [list(row) for row in times.breakpoints()] if times else [],
        # Ticks per quarter note: the scale the studio draws at, never used for time.
        "ppq": PPQ,
        # Every bar as [start tick, beats in the bar, beat note value, ticks per beat, start in seconds]. The studio
        # does all bar and beat arithmetic with this.
        "bars": [[bar.start, bar.numerator, bar.denominator, bar.beat_ticks, times.seconds(bar.start)] for bar in layout.bars] if times else [],
        # The key from each point on, as [tick, key].
        "keys": [list(point) for point in key_spans(state, layout)] if song else [],
        "occurrences": [
            {**row, "start_tick": occurrence.start_tick, "ticks": occurrence.ticks}
            for row, occurrence in zip(occurrence_list(layout.occurrences), layout.occurrences)
        ],
        "total_ticks": layout.end,
        "chords": _chord_charts(structure),
        "tracks": tracks,
        "drum_names": {str(k): v for k, v in DRUM_NOTES.items()},
        "pitch_names": [pitch_name(number) for number in DATA_BYTES],  # the name of each MIDI note number, as the reads give it
        "main_agent": main_agent(state),  # who a track goes back to when the person unlocks it
        # every tag, the deleted ones too, with whose it is as get_tags filters by author: with and without deleted memos
        "tags": [{**row, "authors": tag_authors(state["tags"][row["tag"]], with_deleted=False),
                  "authors_with_deleted": tag_authors(state["tags"][row["tag"]], with_deleted=True)}
                 for row in tag_listing(state, layout, with_deleted=True)],
    }


def held_series(state: dict[str, Any], held: Held) -> HeldSeries | None:
    """The engine's held values for the song, with each track's key values named as its instrument plays them (drum
    numbers on a drum track). None when there is no held state."""
    if held.unavailable is not None:
        return None
    channels = sending(state).tracks
    drums = {sent.channel: is_drums(state, state["tracks"][name]["instrument"]) for name, sent in channels.items() if sent.channel is not None}
    return series(held, drums)


# The range a lane is drawn in, where MIDI fixes it: a controller and a pressure from 0 to 127.
_MIDI_RANGE = (0, DATA_BYTE_MAX)


def _mode_spans(mode: list[tuple[int, dict[str, Any]]]) -> list[list[Any]]:
    """Channel mode messages as a series: the messages sent at each tick, in the order sent, and nothing before the
    first."""
    sent: dict[int, list[str]] = {}
    for at, entry in mode:
        sent.setdefault(at, []).append(entry["message"])
    return [list(span) for span in from_start(sorted(sent.items()), None)]


def _held_rows(played: HeldSeries, channel: int | None, *, automatic: bool = False) -> dict[str, Any]:
    """What the synthesizer holds on a track's channel, or for the whole song (``channel`` None), the values the reads
    show (``HeldSeries.shown``): ``lanes``, each as {name, min, max, points: [tick, value]} (no min and max for a value
    that is not a number), one that holds the same over the whole song with its one point; and of a channel
    ``sounds``, the preset it plays from each tick on as [tick, sound]. ``automatic``: the song adds the sustain pedal on
    its own."""
    lanes = [
        {"name": name, **_lane_range(played, channel, name, points), "points": [list(point) for point in points],
         **({"automatic": True} if automatic and name == "sustain" else {})}
        for name, points in played.shown(channel).items()
    ]
    return {"lanes": lanes} if channel is None else {"lanes": lanes, "sounds": [list(point) for point in played.sounds(channel)]}


def _lane_range(played: HeldSeries, channel: int | None, name: str, points: list[Point]) -> dict[str, Any]:
    """The range a lane is drawn in: a bend over the bend range its channel holds, a channel's controller or pressure
    over MIDI's, any other number between its lowest and highest value; none for a value that is not a number (a
    system, a list of parameters)."""
    values = [value for _, value in points]
    if channel is not None and name == "bend":
        reach = max(abs(value) for _, value in played.channels[channel]["pitchWheelRange"])
        return {"min": -reach, "max": reach}
    if channel is not None and (name.startswith(("key_pressure", "pressure")) or name in _CONTROLLER_NAMES):
        return dict(zip(("min", "max"), _MIDI_RANGE))
    if all(isinstance(value, (int, float)) for value in values):
        return {"min": min(values), "max": max(values)}
    return {}


_CONTROLLER_NAMES = frozenset(curve_name("controller", number, drums=False) for number in DATA_BYTES)


def performed_view(state: dict[str, Any], held: Held, bars: str) -> dict[str, Any]:
    """What plays, bar by bar, over the song bars ``bars`` ("9" or "9-12"). For each bar: its written address
    (occurrence, section, the section's bar and pass, or appended), whether a transition begins it, its time signature,
    start in seconds, tempo and key, and what the synthesizer holds, song-wide and on each track's channel (its sound
    and values). The first bar gives every value; a later bar only what differs from where the bar before it ends. A
    value that changes inside a bar is listed as [position, value] from the bar's start and at each change. Time,
    tempo and key are the time map's; held values are the engine's for the song as the studio performs it."""
    layout = song_layout(state)
    first, last = _bar_range(bars, layout.total_bars)
    times = time_map(state, layout)
    keys = key_spans(state, layout)
    transitions = layout.transitions()
    played = held_series(state, held)
    decided = sending(state)
    grid = layout.song_grid
    tempo = [(tick, round(bpm, 3)) for tick, _, bpm in times.breakpoints()]
    said: dict[tuple[str | None, str], Any] = {}  # what the read has said each value is where the bar before ends (owner None: the song)

    def over_bar(owner: str | None, name: str, points: list[Point], start: int, end: int) -> Any:
        """A value over one bar, as the read gives it: None when it says nothing new."""
        moves = starts_in(points, start, end)
        opening = value_at(points, start)
        closing = moves[-1][1] if moves else opening
        before = said.get((owner, name), _UNSAID)
        said[(owner, name)] = closing
        if moves:
            return [[format_position(start, grid), opening], *([format_position(at, grid), value] for at, value in moves)]
        return None if before == opening else opening

    rows = []
    for number in range(first, last + 1):
        bar = layout.bars[number - 1]
        occurrence = layout.occurrence_of[number]
        row: dict[str, Any] = {
            "bar": number,
            "occurrence": occurrence.id,
            "section": occurrence.section,
            **({"section_bar": bar.source_bar, "pass": bar.pass_} if bar.pass_ is not None else {"appended": True}),
            **({"transition": True} if number in transitions else {}),
            "time_sig": str(bar.time_sig),
            "seconds": round(times.seconds(bar.start), 3),
        }
        for name, points in (("tempo", tempo), ("key", keys)):
            if (value := over_bar(None, name, points, bar.start, bar.end)) is not None:
                row[name] = value
        if played is not None:
            song_values = {}
            for name, points in played.shown().items():
                if (value := over_bar(None, name, points, bar.start, bar.end)) is not None:
                    song_values[name] = value
            if song_values:
                row["synthesizer"] = song_values
            tracks: dict[str, Any] = {}
            for track_name, sent in decided.tracks.items():
                if sent.channel is None:
                    continue
                values: dict[str, Any] = {}
                if (sound_now := over_bar(track_name, "sound", played.sounds(sent.channel), bar.start, bar.end)) is not None:
                    values["sound"] = sound_now
                for name, points in played.shown(sent.channel).items():
                    if (value := over_bar(track_name, name, points, bar.start, bar.end)) is not None:
                        values[name] = value
                if values:
                    tracks[track_name] = values
            if tracks:
                row["tracks"] = tracks
        rows.append(row)
    out: dict[str, Any] = {"revision": state["revision"], "bars": rows}
    if played is None:
        # no held values: why, and what is written stays readable with the other details
        out["held_unavailable"] = held.unavailable
    silent = [name for name, sent in decided.tracks.items() if sent.channel is None]
    if silent:
        out["no_channel"] = silent  # tracks the song sends nothing for
    return out


_UNSAID = object()


def _bar_range(bars: Any, total: int) -> tuple[int, int]:
    """Song bars given as "9" or "9-12": the first and last, within the song."""
    first, _, last = str(bars).partition("-")
    try:
        first_bar, last_bar = int(first), int(last or first)
    except ValueError:
        first_bar = last_bar = 0
    if not (isinstance(bars, (str, int)) and in_song(total, first_bar, last_bar)):
        raise BandroomError("BAD_ARGUMENT", f"bars must be a song bar or two joined by '-', from 1 to {total}", where="bars",
                            hint=f"For example bars='1' or bars='1-{min(total, 4)}'." if total else "The song has no bars yet.")
    return first_bar, last_bar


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
    compiled = layout.compile_clip(clip, where=clip_label(track_name, clip["section"]))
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
    clip_key = ("clip", state["tracks"][track]["id"], state["structure"]["sections"][section]["id"])
    off = [item.what for item in not_played_items(state, layout) if item.key[:3] == clip_key]
    return {"track": track, "section": section, "clip": entry["clip"], "author": entry["author"], "revision": entry["revision"], **({"not_played": _joined(off)} if off else {})}


def notes_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    layout = song_layout(state)
    section = layout.section(section, where="section")
    track, _ = track_of(state, track)
    entry = state["clips"].get(track, {}).get(section)
    grid = layout.grids[section]
    notes: list[list[Any]] = []
    drums = is_drums(state, state["tracks"][track]["instrument"])
    compiled = layout.compile_clip(entry["clip"], where=clip_label(track, section)) if entry else None
    if compiled:
        # Drum hits are drum numbers (36 kick, 38 snare), not pitches.
        notes = [[format_position(n.start, grid), n.pitch if drums else pitch_name(n.pitch), n.duration, n.velocity] for n in compiled.notes]
    return {
        "track": track,
        "section": section,
        "format": ["position (bar:beat:tick in the section)", "pitch (a drum number on a drum track)", f"duration (ticks, PPQ {PPQ})", "velocity"],
        "notes": notes,
        "automation": curve_names(layout, section, compiled.curves, drums=drums) if compiled else [],
    }
