"""Read views of the state: compact ones for AI callers (summary by default) and the whole-song timeline for the studio."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from bandroom.core.tags import authors as tag_authors, describe_location, listing as tag_listing, live_tags, shown as tag_shown
from bandroom.core.gm import DRUM_NOTES, instrument_name
from bandroom.core.layout import OCCURRENCE_FORM, OCCURRENCE_POSITIONED, OCCURRENCE_WHOLE, clip_label, Layout, Occurrence, entry_identity, governed, repeat_fits, selector_identity, selector_text, setting_rows, song_layout
from bandroom.core.inputs import find_name, in_song, track_of
from bandroom.core.matching import OneForOne
from bandroom.core.state import (
    SONG_PLACED, SONG_UNSETTABLE, TRACK_EXTRAS, TRACK_PLACED, agents, body_drums, is_drums, latest_version, library_body, library_ref,
    main_agent, ordered_tracks, patch_numbers, written_entry, written_patch,
)
from bandroom.dsl.compile import clip_positions, curve_at, part_of
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import PPQ, chord_bars, chord_marks, format_position, pitch_name, shifted
from bandroom.dsl.automation import Curve, bend_range_of, curve_name
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_PRESSURE, PRESSURE
from bandroom.export.effects import EFFECTS
from bandroom.export.mix import track_mix
from bandroom.midi.numbers import CHANNELS, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTES, SUSTAIN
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


def returned_items(before: Classified, after: Classified) -> list[NotPlayed]:
    """What a change brought back: each thing the song kept but did not play before it (``before``) that plays, the
    same thing, after it (``after``), listed under the names it has now (a tag whose music is in the song again: "tag
    bridge"), with the key it had."""
    return [NotPlayed(found.owner, found.line, found.what, item.key) for item in before.kept if (found := after.find(item.key)) is not None]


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
    """Each thing the song keeps but does not play (``classified``)."""
    return classified(state, layout).kept


@dataclass(frozen=True)
class _Entry:
    """One thing of a state that plays, or that the state keeps but does not play (``classified``): where it is
    listed, with its key, and whether it plays."""

    item: NotPlayed
    plays: bool
    placed: bool | None = None  # for a clip's note or key pressure point whose place plays: whether an occurrence plays it

    @property
    def performs(self) -> bool:
        """Whether it plays as the song performs it: a clip's note or key pressure point whose place the section plays
        only where an occurrence's transposition list says it plays (``classified``); anything else where it plays."""
        return self.plays if self.placed is None else self.placed


def classified(state: dict[str, Any], layout: Layout) -> Classified:
    """Whether each thing of the song plays, decided once for both reads of it (``Classified``): list entries and tempo
    changes play on bars or beats the song has, chords and clip notes and points on bars or beats their section plays,
    a whole setting of an occurrence where it is in effect (a repeat only where it fits), a note or a key pressure in
    an occurrence while its transposition keeps it in MIDI, and a tag while its music is in the song. What does not is
    kept: also the chords and clips of sections out of the song, and the tags on music out of it ("tag bridge"; not
    those of a deleted track, which does not come back). Without bars a song plays its lists and keeps nothing."""
    out: list[_Entry] = []
    song = state["song"] or {}
    structure = state.get("structure") or {}
    sections = structure.get("sections", {})
    ids = {name: section["id"] for name, section in sections.items()}

    def listed(owner: str | None, holder: tuple[Any, ...], field: str, items: list[dict[str, Any]]) -> None:
        out.extend(_Entry(NotPlayed(owner, "", text, (*holder, field, same)), not layout.not_played(item))
                   for i, item in enumerate(items) for same, text in [_listed(field, i, item)])

    for field in SONG_PLACED:
        listed(None, ("song",), field, song.get(field) or [])
    lengths = layout.lengths()
    for row in structure.get("occurrence_settings", []) if layout.bars else []:
        selector = selector_text(row["occurrence"])
        kind, value = selector_identity(row["occurrence"], sections)
        for field in (*OCCURRENCE_FORM, *(name for name in OCCURRENCE_WHOLE if name not in OCCURRENCE_FORM)):  # its bars first
            occurrence = governed(layout, row["occurrence"], field)
            if field in row:
                plays = occurrence is not None and (field != "repeat_bars" or repeat_fits(row[field], layout.section_lengths[occurrence.section]))
                out.append(_Entry(NotPlayed(None, selector, field, ("settings", kind, value, field, _same(row[field]))), plays))
        for field in OCCURRENCE_POSITIONED:
            occurrence = governed(layout, row["occurrence"], field)
            for i, item in enumerate(row.get(field, [])):
                plays = occurrence is not None and occurrence.played_tick(item, ramp=bool(item.get("ramp"))) is not None
                out.append(_Entry(NotPlayed(None, selector, (field, i), ("settings", kind, value, field, entry_identity(item))), plays))
    for section, data in sorted(sections.items()) if layout.bars else []:
        for i, change in enumerate(data.get("time_sig_changes", [])):
            out.append(_Entry(NotPlayed(None, section, ("time_sig_changes", i), ("signature", ids[section], _same(change))), layout.holds_bar(section, change["bar"])))
        line, out_of_song = f"chords.{section}", f"all (section {section} is out of the song)"
        for n, chords in enumerate(chord_bars(data.get("chords")), start=1):
            what = out_of_song if section not in lengths else ("bar", n)
            beats = layout.grids[section].time_sig(n).numerator
            out.extend(_Entry(NotPlayed(None, line, what, ("chord", ids[section], n, start, name)), layout.holds_bar(section, n)) for name, start in chord_marks(chords, beats))
    for track_name, track in ordered_tracks(state):
        for field in TRACK_PLACED:
            listed(track_name, ("track", track["id"]), field, track.get(field) or [])
        clips = state["clips"].get(track_name, {}) if layout.bars else {}
        compiled = layout.compile_track(track_name, clips)
        drums = is_drums(state, track["instrument"])
        for section, entry in sorted(clips.items()):
            where, clip = clip_label(track_name, section), entry["clip"]
            if section not in lengths:
                out_of_song = f"all (section {section} is out of the song)"
                out += [_Entry(NotPlayed(track_name, where, out_of_song, ("clip", track["id"], ids.get(section), part_of(clip, place))), False) for place, _ in clip_positions(clip)]
                continue
            kept = [place for place, _ in compiled[section].not_played]  # in the order the clip keeps them
            held = set(kept)
            # Each occurrence's transposition list: a note at its pitch there, a key pressure curve it sends there, each
            # playing while its pitch is in MIDI. The same entries say which notes and curves an occurrence performs.
            transposed: list[tuple[Place, _Entry | None]] = []  # None: a key pressure curve the occurrence sends nothing of
            for here in (layout.standing(compiled[section], occurrence, drums=drums) for occurrence in layout.of(section)):
                line = f"{where} ({here.occurrence.id})"
                for note, pitch in here.notes:
                    place = Place("notes", note.index)
                    transposed.append((place, _Entry(NotPlayed(track_name, line, ("notes", note.index), ("transpose", track["id"], here.occurrence.id, part_of(clip, place))), pitch is not None)))
                for curve, _, outside in here.curves:
                    if curve.kind == KEY_PRESSURE:
                        transposed.append((curve.place, _Entry(NotPlayed(track_name, line, curve.place.path, ("transpose", track["id"], here.occurrence.id, _same(curve_at(clip, curve.place)))), not outside)
                                           if here.sends(curve) else None))
            placed = {place for place, _ in transposed}  # a note or key pressure curve whose performing an occurrence decides
            performed = {place for place, entry in transposed if entry is not None and entry.plays}
            out += [_Entry(NotPlayed(track_name, where, _numbered(place), ("clip", track["id"], ids.get(section), part_of(clip, place))), False) for place in kept]
            for place, _ in clip_positions(clip):
                if place not in held:
                    whole = place._replace(point=None)  # the note, or the curve of a point
                    out.append(_Entry(NotPlayed(track_name, where, _numbered(place), ("clip", track["id"], ids.get(section), part_of(clip, place))), True,
                                      whole in performed if whole in placed else None))
            out += [entry for _, entry in transposed if entry is not None]
    for name, tag in sorted(state.get("tags", {}).items()) if layout.bars else []:
        found = describe_location(state, layout, tag["location"]) if tag_shown(tag, with_deleted=False) else None
        if found and (not found.get("missing") or not found.get("missing_tracks")):  # a deleted track's tag does not come back
            out.append(_Entry(NotPlayed(None, "", f"tag {name}", ("tag", tag["revision"])), not found.get("missing")))  # known by its id, whatever its name
    return Classified(out, keeps=bool(layout.bars))


# How a thing kept before a change is found among the things after it (``Classified.find``): by its whole key (a
# chord on a beat, a tag, a whole setting of an occurrence); among the things of its holder (its key but the last
# part) that play, each taken once in their order; or in a list of the song or of a track, among all its entries with
# those still kept first, each taken once, so a thing kept still is not taken for a played one of the same value.
_DIRECT, _PLAYING, _KEPT_FIRST = "direct", "playing", "kept_first"
_MATCHES = {"song": _KEPT_FIRST, "track": _KEPT_FIRST, "signature": _PLAYING, "clip": _PLAYING, "transpose": _PLAYING, "chord": _DIRECT, "tag": _DIRECT}


def _match(key: tuple[Any, ...]) -> str:
    if key[0] == "settings":
        return _PLAYING if key[3] in OCCURRENCE_POSITIONED else _DIRECT
    return _MATCHES[key[0]]


class Classified:
    """What a state plays and keeps (``classified``): the things it keeps, in the order the answers list them
    (``kept``), and where a thing kept in an earlier state is listed in this one when it plays here (``find``)."""

    def __init__(self, entries: list[_Entry], *, keeps: bool) -> None:
        self.kept = [entry.item for entry in entries if not entry.plays] if keeps else []
        self._direct: dict[tuple[Any, ...], NotPlayed] = {}
        self._holders: dict[tuple[Any, ...], list[_Entry]] = {}
        for entry in entries:
            if _match(entry.item.key) != _DIRECT:
                self._holders.setdefault(entry.item.key[:-1], []).append(entry)
            elif entry.performs:
                self._direct.setdefault(entry.item.key, entry.item)
        self._matched: dict[tuple[Any, ...], OneForOne] = {}

    def find(self, key: tuple[Any, ...]) -> NotPlayed | None:
        """Where the thing of ``key`` is listed here when it plays here, else None (it is kept still, or is gone)."""
        rule = _match(key)
        if rule == _DIRECT:
            return self._direct.get(key)
        holder = key[:-1]
        if holder not in self._matched:
            entries = self._holders.get(holder, [])
            if rule == _KEPT_FIRST:
                candidates = [(entry.item.key[-1], entry.item if entry.performs else None) for entry in sorted(entries, key=lambda entry: entry.performs)]
            else:
                candidates = [(entry.item.key[-1], entry.item) for entry in entries if entry.performs]
            self._matched[holder] = OneForOne(candidates)
        return self._matched[holder].take(key[-1])[1]


def _same(item: dict[str, Any]) -> str:
    """A list entry as itself, whatever its index."""
    return same_value(item)


def _numbered(place: Place) -> tuple[str, int]:
    """A note or point as a numbered entry: ("notes", 4), ("controllers[0].points", 2)."""
    return (place.field, place.index or 0) if place.point is None else (f"{place._replace(point=None).path}.points", place.point)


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
    """The song whole, beside its tracks: all its song info, tempo changes, chords, effects and the library
    (``song_written``), and what it keeps but does not play."""
    layout = song_layout(state)
    return {**song_written(state, layout), **({"not_played": off} if (off := not_played(state, layout, owner=None)) else {})}


def song_written(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    """``song_view`` but what the song keeps: as it is written, with how long it lasts."""
    song = state["song"] or {}
    structure = state.get("structure") or {}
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
                # the written instrument's program, bank and bank LSB (``written_patch``), each given, a bank it leaves out
                # as 0; the track's reads give the banks only when they are not 0
                **patch_numbers(written_patch(body)),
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
                **(_held_rows(played, sent.channel, automatic=bool(sent.automation and sent.automation.pedalled_without_curve))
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
        # The channels a MIDI file carries (``CHANNELS``), which the song's tracks are given: the preview of a sound looks
        # for one of them the song leaves free.
        "channels": CHANNELS,
        # Every bar as [start tick, beats in the bar, beat note value, ticks per beat, start in seconds].
        "bars": [[bar.start, bar.numerator, bar.denominator, bar.beat_ticks, times.seconds(bar.start)] for bar in layout.bars] if times else [],
        # Where each bar's beats start and where it ends, in ticks, one row per bar as ``bars``: each beat as a song
        # address becomes a tick everywhere (``Layout.tick``; the beats a bar has: ``TimeSig.beats``), and the bar's
        # end (``Bar.end``); the studio looks them up and does not work them out.
        "bar_beats": [[*(layout.tick(bar.number, beat) for beat in range(first, last + 1)), bar.end]
                      for bar in layout.bars for first, last in [bar.time_sig.beats]] if times else [],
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
        # every tag, the deleted ones too, with whose it is as get_tags filters by author and whether get_tags shows it,
        # each without and with the deleted ones (``_studio_shown``); and each tag a memo mentions by what stays when
        # it is renamed (``_studio_memo``)
        "tags": [{**row, **_studio_shown(tag), "memos": [_studio_memo(state, memos[memo["memo"]], memo) for memo in row["memos"]],
                  "authors": tag_authors(tag, with_deleted=False),
                  "authors_with_deleted": tag_authors(tag, with_deleted=True)}
                 for row in tag_listing(state, layout, with_deleted=True) for tag in [state["tags"][row["tag"]]]
                 for memos in [{m["memo"]: m for m in tag["memos"]}]],  # each memo as the tag keeps it, by its number
    }


def _studio_shown(item: dict[str, Any]) -> dict[str, bool]:
    """Whether a tag or a memo is shown, as get_tags shows it (``tags.shown``): without the deleted ones (``shown``),
    and with them (``shown_with_deleted``). The studio shows and counts by these alone."""
    return {"shown": tag_shown(item, with_deleted=False), "shown_with_deleted": tag_shown(item, with_deleted=True)}


def _studio_memo(state: dict[str, Any], kept: dict[str, Any], memo: dict[str, Any]) -> dict[str, Any]:
    """A memo as the studio shows it: whether it is shown (``_studio_shown``, of the memo as its tag keeps it:
    ``kept``), and each tag it mentions with the revision it was made at, by which the page finds the tag the mention
    links to."""
    out = {**memo, **_studio_shown(kept)}
    if "mentions" in memo:
        out["mentions"] = [{**m, "created_at_revision": state["tags"][m["tag"]]["revision"]} for m in memo["mentions"]]
    return out


def held_series(state: dict[str, Any], held: Held) -> HeldSeries | None:
    """The engine's held values for the song, with each track's key values named as its instrument plays them (drum
    numbers on a drum track). None when there is no held state."""
    if held.unavailable is not None:
        return None
    channels = sending(state).tracks
    drums = {sent.channel: is_drums(state, state["tracks"][name]["instrument"]) for name, sent in channels.items() if sent.channel is not None}
    return series(held, drums)


# The range a lane is drawn in, where MIDI fixes it: a controller and a pressure from 0 to 127.
_MIDI_RANGE = (DATA_BYTE_MIN, DATA_BYTE_MAX)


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
    ``sounds``, the preset it plays from each tick on as [tick, sound], each with the mark the sound picker knows it by
    (``HeldSeries.mark``). ``automatic``: the track's export says its sustain pedal is added automatically and written
    by no clip (``Automation.pedalled_without_curve``), one indication for the whole lane."""
    lanes = [
        {"name": name, **_lane_range(played, channel, name, points), "points": [list(point) for point in points],
         **({"automatic": True} if automatic and name == _SUSTAIN else {})}
        for name, points in played.shown(channel).items()
    ]
    return {"lanes": lanes} if channel is None else {"lanes": lanes, "sounds": [list(point) for point in played.sounds(channel, marked=True)]}


_SUSTAIN = curve_name(CONTROLLER, SUSTAIN, drums=False)  # the sustain pedal's lane


def _lane_range(played: HeldSeries, channel: int | None, name: str, points: list[Point]) -> dict[str, Any]:
    """The range a lane is drawn in: a bend over the bend range its channel holds, a channel's controller or pressure
    over MIDI's, any other number between its lowest and highest value; none for a value that is not a number (a
    system, a list of parameters)."""
    values = [value for _, value in points]
    if channel is not None and name == curve_name(BEND, None, drums=False):
        reach = max(abs(value) for _, value in played.channels[channel]["pitchWheelRange"])
        return {"min": -reach, "max": reach}
    if channel is not None and (name.startswith((KEY_PRESSURE, PRESSURE)) or name in _CONTROLLER_NAMES):  # their names start with their kind
        return dict(zip(("min", "max"), _MIDI_RANGE))
    if all(isinstance(value, (int, float)) for value in values):
        return {"min": min(values), "max": max(values)}
    return {}


_CONTROLLER_NAMES = frozenset(curve_name(CONTROLLER, number, drums=False) for number in DATA_BYTES)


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
        bar = layout.bars[shifted(number, 1, 0)]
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
