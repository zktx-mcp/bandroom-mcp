"""Read views of the state: compact ones for AI callers (summary by default) and the whole-song timeline for the studio."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from functools import cache
from typing import Any

from bandroom.core.tags import authors as tag_authors, describe_location, listing as tag_listing, live_tags, shown as tag_shown
from bandroom.core.destinations import Destination, own_destination, setup_destinations, users
from bandroom.core.gm import DRUM_NOTES, instrument_name
from bandroom.core.layout import (
    SECTION_MARKS, Layout, beyond_bars, clip_label, closing_meter, entry_identity, mark_tick, named_entry, section_names_by_id, song_layout,
)
from bandroom.core.inputs import bar_range, require_kind, track_of
from bandroom.core.matching import OneForOne
from bandroom.core.midi_items import NOTES, Item, targets, written_items
from bandroom.core.signature import entry_label
from bandroom.core.state import (
    INSTRUMENT_AT_START, SETUP_CHANNELS, SONG_PLACED, SONG_UNSETTABLE, TRACK_END, TRACK_EXTRAS, TRACK_PLACED, VOCAL, VOCAL_SETTINGS, agents, body_drums, instrument_tracks, is_drums, is_vocal,
    latest_version, library_body, library_ref, main_agent, ordered_tracks, patch_numbers, track_names_by_id, vocal_tracks, written_entry, written_patch,
)
from bandroom.core.sound_settings import shown_effects, shown_entry
from bandroom.dsl.compile import Compiled, clip_positions, curve_at, part_of
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import PPQ, chord_bars, chord_marks, format_position, pitch_name, shifted
from bandroom.dsl.automation import curve_name, named_route
from bandroom.dsl.clip_fields import BEND, CONTROLLER, CURVE_FIELDS, KEY_BEND, KEY_PRESSURE, KEYED, PRESSURE
from bandroom.export.automation import CARRIED, SETTING, Sent, file_number
from bandroom.export.effects import EFFECTS
from bandroom.export.exclusive_entries import DRUM_KEY, USER_DRUM_SETS, drum_maps, shared_address, written_drum_map
from bandroom.export.messages import in_file
from bandroom.export.mix import MIX_LEVELS, sends_default_mix, track_mix
from bandroom.export.synthesizer import PART_SYNTHESIZER
from bandroom.midi.numbers import DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTES
from bandroom.midi.read import TEXT_FIELDS, message_event, text_of
from bandroom.export.smf import (
    LYRICS, NOTE_LYRIC, Beside, KeyBend, Scheduled, Sending, SynthesizerChange, TrackSending, bends_beyond, bends_beyond_range, beyond_places, last_build, lyric_events, sending, sends_exclusive_data, unmet_ends,
)
from bandroom.core.lyrics import (
    CURRENT, FIRST_NOTE, STALE, SUNG_BY, WRITTEN, Fitted, fitted, melody_identity, pieces, sung_on, vocal_mix, vocal_named, with_line_ends,
)
from bandroom.core.expression import controls_of, directed, standing, told
from bandroom.core.resources import chosen
from bandroom.core.vocals import UNREADABLE, Work, muted, told_given, unready, vocals
from bandroom.core.held import BEND_RANGE, LIMIT, SEND_REACHES, SYNTHESIZER, Held, HeldSeries, Point, Stretch, owned, series
from bandroom.spans import from_start, starts_in, value_at
from bandroom.errors import BandroomError, require
from bandroom.export.tempo import key_spans, time_map
from bandroom.jsonutil import same_value


def not_played(state: dict[str, Any], layout: Layout, *, owner: str | None = "") -> list[str]:
    """What the song keeps but does not play, one line per list entry, section's marks, section's chords or clip:
    "markers[1] at bar 9 of A", "Lead.mode_messages[0] at bar 5 of B", "A: tempo_map[2]", "chords.A: bars 5-8",
    "Piano@A: notes[4-9], bend.points[2]", "Piano@B: all (section B is out of the song)". It plays again when the song has
    that place again. ``owner``: all of it (""), the song's own (None) or a track's (its name)."""
    items = [item for item in not_played_items(state, layout) if owner == "" or item.owner == owner]
    return _lines(items, prefixed=owner == "")


def carried(state: dict[str, Any], layout: Layout, reached: Callable[[tuple[Any, ...]], bool]) -> list[NotPlayed]:
    """What the song keeps but does not play that a write of its whole list, chart or clip keeps in place when it
    leaves it out (``Classified.carried``), of the things whose ``NotPlayed.key`` ``reached`` accepts."""
    return [item for item in classified(state, layout).carried if reached(item.key)]


def returned_items(before: Classified, after: Classified) -> list[NotPlayed]:
    """What a change brought back: each thing the song kept but did not play before it (``before``) that plays, the
    same thing, after it (``after``), listed under the names it has now (a tag whose music is in the song again: "tag
    bridge"), with the key it had."""
    return [NotPlayed(found.owner, found.line, found.what, item.key, found.holder) for item in before.kept if (found := after.find(item.key)) is not None]


def lines(items: Iterable[NotPlayed]) -> list[str]:
    """Things kept but not played, or brought back, as the answers list them: one line per list entry, section's marks,
    section's chords or clip, a track's own entries carrying its name."""
    return _lines(items, prefixed=True)


@dataclass(frozen=True)
class NotPlayed:
    """One thing kept but not played: whose it is (None: the song's; or a track's name), the line it is listed on ("":
    a line of its own), what it is there (text, or a numbered entry such as ("notes", 4) that joins its neighbours),
    what it is however names and lists around it change (``key``), and what its line is of however it is named
    (``holder``: a clip, a clip as its section's transposition plays it, a section's chords, a section's marks), so
    things of two holders whose lines read alike are never listed as one."""

    owner: str | None
    line: str
    what: str | tuple[str, int]
    key: tuple[Any, ...]
    holder: tuple[Any, ...] = ()


def not_played_items(state: dict[str, Any], layout: Layout) -> list[NotPlayed]:
    """Each thing the song keeps but does not play (``classified``)."""
    return classified(state, layout).kept


@dataclass(frozen=True)
class _Entry:
    """One thing of a state that plays, or that the state keeps but does not play (``classified``): where it is
    listed, with its key, and whether it plays."""

    item: NotPlayed
    plays: bool
    placed: bool | None = None  # for a clip's note or point of a key's curve (``KEYED``) whose place plays: whether the transposition leaves it in MIDI
    # for one that does not play: whether a write of its whole list, chart or clip that leaves it out keeps it in place,
    # by the rule that write applies (``rules._with_not_played``, ``rules._with_not_played_parts``,
    # ``structure._signature_changes``, ``structure._chords``, ``structure.marks_written``)
    carried: bool = False

    @property
    def performs(self) -> bool:
        """Whether it plays as the song performs it: a clip's note or point of a key's curve whose place the section plays
        only where the section's transposition keeps it in MIDI (``classified``); anything else where it plays."""
        return self.plays if self.placed is None else self.placed


def _clip_holder(track: dict[str, Any], section_id: str | None) -> tuple[Any, ...]:
    return ("clip", track["id"], section_id)


def classified(state: dict[str, Any], layout: Layout, *, clip_reached: Callable[[tuple[Any, ...]], bool] | None = None) -> Classified:
    """Whether each thing of the song plays, decided once for both reads of it (``Classified``): what the song and its
    tracks place in the sections, a section's marks, chords, and clip notes and points play on bars and beats their
    section plays, a note or a key's curve while the section's transposition keeps it in MIDI, and a tag while its music is
    in the song. What does not is kept: also everything written in the sections out of the song, and the tags on music out
    of it ("tag bridge"; not those of a deleted track, which does not come back). Without bars a song plays its lists and
    keeps nothing. With ``clip_reached``, classify only the named clips and their transpositions. Lists, charts
    and tags are independent of this choice."""
    out: list[_Entry] = []
    song = state["song"] or {}
    sections = (state.get("structure") or {}).get("sections", {})
    ids = {name: section["id"] for name, section in sections.items()}

    def listed(owner: str | None, holder: tuple[Any, ...], held: dict[str, Any], fields: tuple[str, ...]) -> None:
        # a list written whole keeps what it holds that does not play, at an address the song has or not (an entry a
        # rebar left silent stays so, ``Layout.not_played``; ``rules._with_not_played``); a track end is no list
        for field in (*fields, TRACK_END):
            ends = field == TRACK_END
            for i, item in enumerate([held[field]] if ends and field in held else held.get(field) or []):
                kept = layout.not_played(item, closing=ends or field == "file_events")
                out.append(_Entry(NotPlayed(owner, "", entry_label(None, field, i, item, layout.names[item["section"]]), (*holder, field, entry_identity(written_entry(item)))),
                                  not kept, carried=kept and not ends))

    listed(None, ("song",), song, SONG_PLACED)
    for section, data in sorted(sections.items()) if layout.bars else []:
        out_of_song = None if section in layout.by_name else f"all (section {section} is out of the song)"
        # a written list keeps what is past the bars the section plays, whether it is in the song or not
        for i, change in enumerate(data.get("time_sig_changes", [])):
            out.append(_Entry(NotPlayed(None, section, out_of_song or ("time_sig_changes", i), ("signature", ids[section], _same(change)), ("section", ids[section])),
                              out_of_song is None and (change["bar"] <= data["bars"] or closing_meter(data, change)),
                              carried=beyond_bars(data, change["bar"])))
        for field in SECTION_MARKS:
            for i, item in enumerate(data.get(field, [])):
                placed = mark_tick(layout.grids[section], data["bars"], item) is not None
                out.append(_Entry(NotPlayed(None, section, out_of_song or (field, i), (field, ids[section], entry_identity(item)), ("section", ids[section])),
                                  placed and out_of_song is None, carried=not placed))
        for n, chords in enumerate(chord_bars(data.get("chords")), start=1):
            beats = layout.grids[section].time_sig(n).numerator
            # a chart written keeps the bars past those its section plays; a section out of the song takes its chart
            # only as read (``structure._chords``)
            carry = out_of_song is None and beyond_bars(data, n)
            out.extend(_Entry(NotPlayed(None, f"chords.{section}", out_of_song or ("bar", n), ("chord", ids[section], n, start, name), ("chord", ids[section])),
                              layout.holds_bar(section, n), carried=carry)
                       for name, start in chord_marks(chords, beats))
    for track_name, track in instrument_tracks(state):  # a vocal track places nothing in the sections
        listed(track_name, ("track", track["id"]), track, TRACK_PLACED)
        clips = state["clips"].get(track_name, {}) if layout.bars else {}
        if clip_reached is not None:
            clips = {name: entry for name, entry in clips.items() if clip_reached(_clip_holder(track, ids.get(name)))}
            if not clips:
                continue
        compiled = layout.compile_track(track_name, clips)
        drums = is_drums(state, track["instrument"])
        for section, entry in sorted(clips.items()):
            where, clip = clip_label(track_name, section), entry["clip"]
            holder = _clip_holder(track, ids.get(section))
            if section not in layout.by_name:
                out_of_song = f"all (section {section} is out of the song)"
                out += [_Entry(NotPlayed(track_name, where, out_of_song, (*holder, part_of(clip, place)), holder), False) for place, _ in clip_positions(clip)]
                continue
            kept = [place for place, _ in compiled[section].not_played]  # in the order the clip keeps them
            held = set(kept)
            # What the section's transposition does: a note at its pitch there, a key's curve it sends there, each playing
            # while its pitch is in MIDI. The same entries say which notes and curves the section performs.
            transposed: list[tuple[Place, _Entry | None]] = []  # None: a key's curve the section sends nothing of
            for here in layout.standing({section: compiled[section]}, drums=drums):
                line, played_as = f"{where} (transposed)", ("transpose", track["id"], ids[section])
                for note, pitch in here.notes:
                    place = Place("notes", note.index)
                    transposed.append((place, _Entry(NotPlayed(track_name, line, ("notes", note.index), (*played_as, part_of(clip, place)), played_as), pitch is not None)))
                for curve, _, outside in here.curves:
                    if curve.kind in KEYED:  # it moves with its key
                        transposed.append((curve.place, _Entry(NotPlayed(track_name, line, curve.place.path, (*played_as, _same(curve_at(clip, curve.place))), played_as), not outside)
                                           if here.sends(curve) else None))
            placed = {place for place, _ in transposed}  # a note or a key's curve whose performing the transposition decides
            performed = {place for place, entry in transposed if entry is not None and entry.plays}
            # a clip written whole keeps these where they are (``rules._with_not_played_parts``)
            out += [_Entry(NotPlayed(track_name, where, _numbered(place), (*holder, part_of(clip, place)), holder), False, carried=True) for place in kept]
            for place, _ in clip_positions(clip):
                if place not in held:
                    whole = place._replace(point=None)  # the note, or the curve of a point
                    out.append(_Entry(NotPlayed(track_name, where, _numbered(place), (*holder, part_of(clip, place)), holder), True,
                                      whole in performed if whole in placed else None))
            out += [entry for _, entry in transposed if entry is not None]
    for name, tag in sorted(state.get("tags", {}).items()) if layout.bars else []:
        found = describe_location(state, layout, tag["location"]) if tag_shown(tag, with_deleted=False) else None
        if found and (not found.get("missing") or not found.get("missing_tracks")):  # a deleted track's tag does not come back
            out.append(_Entry(NotPlayed(None, "", f"tag {name}", ("tag", tag["revision"])), not found.get("missing")))  # known by its id, whatever its name
    return Classified(out, keeps=bool(layout.bars))


# How a thing kept before a change is found among the things after it (``Classified.find``): by its whole key (a
# chord on a beat, a tag); among the things of its key but the last part that play, each taken once in their order; or
# in a list of the song or of a track, among all its entries with those still kept first, each taken once, so a thing kept
# still is not taken for a played one of the same value.
_DIRECT, _PLAYING, _KEPT_FIRST = "direct", "playing", "kept_first"
_MATCHES = {"song": _KEPT_FIRST, "track": _KEPT_FIRST, "signature": _PLAYING, **dict.fromkeys(SECTION_MARKS, _PLAYING), "clip": _PLAYING, "transpose": _PLAYING,
            "chord": _DIRECT, "tag": _DIRECT}


class Classified:
    """What a state plays and keeps (``classified``): the things it keeps, in the order the answers list them
    (``kept``), those of them a whole write leaving them out keeps in place (``carried``), and where a thing kept in an
    earlier state is listed in this one when it plays here (``find``)."""

    def __init__(self, entries: list[_Entry], *, keeps: bool) -> None:
        self.kept = [entry.item for entry in entries if not entry.plays] if keeps else []
        # of those, what a write of its whole list, chart or clip that leaves it out keeps in place (``_Entry.carried``)
        self.carried = [entry.item for entry in entries if not entry.plays and entry.carried] if keeps else []
        self._direct: dict[tuple[Any, ...], NotPlayed] = {}
        self._holders: dict[tuple[Any, ...], list[_Entry]] = {}
        for entry in entries:
            if _MATCHES[entry.item.key[0]] != _DIRECT:
                self._holders.setdefault(entry.item.key[:-1], []).append(entry)
            elif entry.performs:
                self._direct.setdefault(entry.item.key, entry.item)
        self._matched: dict[tuple[Any, ...], OneForOne] = {}

    def find(self, key: tuple[Any, ...]) -> NotPlayed | None:
        """Where the thing of ``key`` is listed here when it plays here, else None (it is kept still, or is gone)."""
        rule = _MATCHES[key[0]]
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
    return (place.field, place.index) if place.point is None else (f"{place._replace(point=None).path}.points", place.point)


def _lines(items: Iterable[NotPlayed], *, prefixed: bool) -> list[str]:
    """Things kept but not played as lines: those of one line of one holder (``NotPlayed.holder``) joined, with runs of
    neighbouring entries ("notes[4]", "notes[5]"; bar 5, bar 6) written as one ("notes[4-5]", "bars 5-6"), and the same
    text once. Lines of two holders that read alike (a track Keys@Bridge's section A and a track Keys's section
    Bridge@A) each say whose they are: "Keys@Bridge@A (track Keys): notes[0]", "(song)" for the song's. ``prefixed``: a
    track's entries on lines of their own carry its name ("Lead.mode_messages[0] at bar 5 of B")."""
    groups: list[tuple[str, str | None, list[str | tuple[str, int]]]] = []
    by_holder: dict[tuple[str, tuple[Any, ...]], list[str | tuple[str, int]]] = {}
    for item in items:
        owner, line, what = item.owner, item.line, item.what
        if not line:
            groups.append(("", owner, [f"{owner}.{what}" if prefixed and owner else what]))
        elif (line, item.holder) in by_holder:
            by_holder[line, item.holder].append(what)
        else:
            groups.append((line, owner, by_holder.setdefault((line, item.holder), [what])))
    alike = Counter(line for line, _, _ in groups if line)
    out = []
    for line, owner, whats in groups:
        if not line:
            out.append(str(whats[0]))
            continue
        whose = f" ({'song' if owner is None else f'track {owner}'})" if alike[line] > 1 else ""
        out.append(f"{line}{whose}: {_joined(whats)}")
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
        "key": value_at(key_spans(state, layout), 0) if song else None,
        "bpm": time_map(state, layout).bpm(0) if song else None,
        "time_sig": str(layout.bars[0].time_sig) if layout.bars else song.get("time_sig"),
        "bar_count": layout.total_bars,
        "revision": state["revision"],
    }


def section_list(layout: Layout) -> list[dict[str, Any]]:
    """The sections in the order the song plays them, each by its name and its id, which stays through a rename and which no
    other section gets, with the song bar it starts at and how many it plays."""
    return [{"section": section.name, "id": section.id, "start_bar": section.start_bar, "bars": section.bars} for section in layout.sections]


def _set_aside(state: dict[str, Any], layout: Layout) -> dict[str, list[str]]:
    """The sections kept out of the song's order, when there are some."""
    names = sorted(name for name in (state.get("structure") or {}).get("sections", {}) if name not in layout.by_name)
    return {"set_aside": names} if names else {}


def song_brief(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    return {**song_heading(state, layout), "sections": section_list(layout), "track_count": len(state["tracks"])}


READ_MORE = "get_state detail: 'song', 'section', 'track', 'lyrics', 'melody'. get_tags for memos."


def summary(state: dict[str, Any]) -> dict[str, Any]:
    """The opening, order, tracks and counts, with links to detailed reads."""
    layout = song_layout(state)
    return {
        **song_heading(state, layout),
        "sections": section_list(layout),
        **_set_aside(state, layout),
        "seconds": song_seconds(state, layout),
        "tracks": [_track_brief(state, track_name, track) for track_name, track in ordered_tracks(state)],
        "agents": [{"agent_id": agent_id, "role": body["role"]} for agent_id, body in agents(state).items()],
        "tag_count": len(live_tags(state)),
        **({"not_played_count": len(off)} if (off := not_played_items(state, layout)) else {}),
        "read_more": READ_MORE,
    }


def _sung_by(lyrics: Fitted) -> dict[str, Any]:
    """The voice and vocoder a vocal track names, as written; each only when chosen, whether or not it is there."""
    return {key: lyrics.record[key] for key, _ in SUNG_BY if key in lyrics.record}


def _fit_track(lyrics: Fitted) -> dict[str, Any]:
    """The instrument track a vocal track's lyrics are fitted to (its guide), by its name now, or null when it is gone
    (no track name is null); nothing without a fit."""
    return {"guide": lyrics.track} if "fit" in lyrics.record else {}


def _lyrics_row(lyrics: Fitted) -> dict[str, Any]:
    """A vocal track's lyrics in a line: the track, how its fit stands (``lyrics.fitted``), its guide, and its voice
    and vocoder."""
    return {"track": lyrics.name, "state": lyrics.state, **_fit_track(lyrics), **_sung_by(lyrics)}


def lyrics_written(state: dict[str, Any], name: str) -> dict[str, Any]:
    """What a write of a vocal track's words or expression answers: its lyrics in a line (``_lyrics_row``) and, fitted,
    how many syllables the fit has and how many of them are sung. Words cleared stand as no fit. With expression kept on
    the track, how many notes sung now have some, and each note some is kept for that is not
    (``core.expression.standing``): a fit moved to other notes leaves theirs there."""
    decided = sending(state)
    found = next(item for item in fitted(state, decided) if item.name == name)
    counts = {"syllable_count": len(found.syllables), "sung_count": len(found.sung)} if found.state == CURRENT else {}
    held = standing(found, decided, track_names_by_id(state))
    return {**_lyrics_row(found), **counts, **({"expression": held} if held else {})}


def vocal_changes(before: dict[str, Any], after: dict[str, Any], *, structure: bool) -> tuple[list[str], dict[str, int]]:
    """Newly stale fits and, after a structure write, all notes with expression kept but not sung, by vocal track.
    A section put in another's place can keep the melody and fit while leaving the expression of the notes before it
    behind."""
    if not any("fit" in record or (structure and "expression" in record) for _, record in vocal_tracks(after)):
        return [], {}
    now = fitted(after, sending(after))
    stale = [lyrics.name for lyrics in now if lyrics.state == STALE]
    if stale:
        sung_before = {lyrics.name for lyrics in fitted(before, sending(before)) if lyrics.state == CURRENT}
        stale = [name for name in stale if name in sung_before]
    unsung = {lyrics.name: len(kept) for lyrics in now if structure and (kept := directed(lyrics)[1])}
    return stale, unsung


def lyrics_view(state: dict[str, Any], track: str, resources: Callable[[list[str]], dict[str, Any]] | None = None,
                work: Work | BandroomError | None = None, evidence: Callable[[int], dict[str, Any]] | None = None, bars: str | None = None) -> dict[str, Any]:
    """A vocal track whole, or with ``bars`` ("9" or "9-12", of the song as it is now) its syllables, its expression and
    the sounds of its render that start in those bars alone, everything else as it is: its words, language, marks, voice, vocoder and lexicons as written, its owner and mix
    (``mix``, what is heard; ``own_mix``, what the track sets), how its fit stands and its syllables. Only a current fit
    gives where each syllable is sung, and the identity of what a render is made from (``input``,
    ``core.phrases.line_input``); a stale one gives its pieces of the text, to fit again. Its expression as it is written
    now (``expression``: ``core.expression.told``) is told whatever its render, and with ``resources`` what of it the
    voice named does not take (``not_taken``: a render is refused for it, unless its value asks for what the voice does
    without it). With a voice or vocoder named
    and ``resources`` (what reads ``resources/``, asked about those folders, called only then), what is known of them
    (``core.resources.chosen``), or why ``resources/`` could not be read at all (``resources_unavailable``): the words
    and their fit are told either way. With ``work`` (one read of the work at this very state's revision, or why it
    could not be read), how its line stands (``line``: ``core.vocals``), the render it plays (``current``), what it
    needs before it can be rendered (``needs``), and its newest sing request with how it stands (``request``); with
    ``evidence`` too (what reads a render's evidence by its id), what that render's models were given
    (``current.given``), or why that could not be read (``current.given_unavailable``): ``core.vocals.told_given``."""
    name, _ = vocal_named(state, track)
    decided = sending(state)
    found = next(item for item in fitted(state, decided) if item.name == name)
    record = found.record
    within, heard = None, None  # the ticks and the seconds of the bars asked about
    if bars is not None:
        first, last = bar_range(bars, decided.layout.total_bars)
        within = decided.layout.bars[shifted(first, 1, 0)].start, decided.layout.bars[shifted(last, 1, 0)].end
        times = time_map(state, decided.layout)
        heard = times.seconds(within[0]), times.seconds(within[1])
    # the track as the song plays it (``core.vocals``), with what it is rendered from now (``input``) whether or not
    # the work could be read, as the studio's song read has it (``timeline``)
    part = next(part for part in vocals(state, decided, work if isinstance(work, Work) else None) if part.name == name)
    out: dict[str, Any] = {"track": name, "kind": VOCAL, "owner": record["owner"], **{key: record[key] for key in WRITTEN if key in record},
                           "mix": vocal_mix(record), "own_mix": sorted(record.get("mix", {})), "state": found.state, **_fit_track(found)}
    if isinstance(work, BandroomError):
        out.update({"line": UNREADABLE, "work_unavailable": work.to_dict()})
    elif work is not None:
        out.update({key: value for key, value in part.summary().items() if key in ("line", "needs", "current", "request")})
        if part.current is not None and evidence is not None:
            out["current"].update(told_given(part.current, evidence, heard))
    if found.state == CURRENT:
        out.update({**lyrics_syllables(decided, found, within), "input": part.input})
    elif "fit" in record:
        out["pieces"] = [piece for piece, _ in pieces(record)]
        out["hint"] = (f"The melody it was fitted to changed: until a fit is written again (get_state(detail='melody', track='{found.track}') "
                       "gives the melody, write_lyrics the fit), its words are not sent or shown in time and the track cannot be rendered. "
                       "No render is changed by this: line says whether the track has one."
                       if found.track is not None else
                       "The track it was fitted to is gone: until a fit to an instrument track's melody is written (get_state(detail='melody', track), "
                       "write_lyrics), its words are not sent or shown in time and the track cannot be rendered. No render is changed by this: "
                       "line says whether the track has one. Which melody it follows is the person's choice unless they left it to the AI.")
    if expression := told(found, decided, track_names_by_id(state), within):
        out["expression"] = expression
    if resources is not None and (named := _sung_by(found)):
        try:
            out["resources"] = known = chosen(record, resources(list(named.values())))
            written = controls_of(directed(found)[0].values())
            if off := {control: why for control, why in known.get("voice", {}).get("expression", {}).get("not_taken", {}).items() if control in written}:
                out["expression"]["not_taken"] = off  # written for notes sung now
        except BandroomError as exc:
            out["resources_unavailable"] = exc.to_dict()
    return out


def expression_now(state: dict[str, Any], track_id: int) -> dict[str, Any]:
    """The expression the vocal track ``track_id`` has now, as ``lyrics_view`` gives it, for the studio."""
    decided = sending(state)
    return next((told(found, decided, track_names_by_id(state)) for found in fitted(state, decided) if found.record["id"] == track_id), {})


def lyrics_syllables(decided: Sending, lyrics: Fitted, within: tuple[int, int] | None = None) -> dict[str, Any]:
    """The syllables of current lyrics, each with the notes that sing it and, when sung, where it starts and ends;
    ``within``: only those sung from one of those song ticks."""
    grid = decided.layout.song_grid
    there = [s for s in lyrics.syllables if within is None or s.notes and within[0] <= s.start < within[1]]
    return {
        "format": ["piece of the text", "performed note numbers (onset first; none: not sung)", "start (bar:beat:tick over the song)", "end"],
        "syllables": [[s.text, list(s.numbers), *([format_position(s.start, grid), format_position(s.end, grid)] if s.notes else [])] for s in there],
    }


def melody_view(state: dict[str, Any], track: str) -> dict[str, Any]:
    """An instrument track's melody as lyrics are fitted to it: every note it plays, numbered in the order it plays
    them with its velocity, the identity of that melody a fit is written with, and what the vocal tracks that follow it now
    sing on those notes."""
    track, current = track_of(state, track)
    require_kind(track, current, vocal=False, doing="has a melody to fit lyrics to")
    decided = sending(state)
    placed = decided.tracks[track].placed
    grid = decided.layout.song_grid
    name = str if is_drums(state, current["instrument"]) else pitch_name
    on_track = [lyrics for lyrics in fitted(state, decided) if lyrics.track == track]
    sung = {lyrics.name: [[s.text, list(s.numbers)] for s in lyrics.syllables] for lyrics in on_track if lyrics.state == CURRENT}
    stale = [lyrics.name for lyrics in on_track if lyrics.state != CURRENT]
    return {
        "track": track,
        "melody": melody_identity(current["id"], placed),
        "format": ["performed note number", "start (bar:beat:tick over the song)", "section", "pitch", f"duration (ticks, PPQ {PPQ})", "velocity"],
        "notes": [[n, format_position(p.start, grid), p.section.name, name(p.pitch), p.note.duration, p.note.velocity]
                  for n, p in enumerate(placed, FIRST_NOTE)],
        **({"sung": sung} if sung else {}),
        **({"stale": stale} if stale else {}),
    }


def _track_brief(state: dict[str, Any], name: str, track: dict[str, Any]) -> dict[str, Any]:
    """A track in the summary: its instrument (a vocal track: its kind), and its owner when that is not the main agent
    (every track is the main agent's until the person locks it, or it is given to another agent)."""
    out: dict[str, Any] = {"track": name, **({"kind": VOCAL} if is_vocal(track) else {"instrument": track["instrument"]})}
    if track["owner"] != main_agent(state):
        out["owner"] = track["owner"]
    return out


def song_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song whole, beside its tracks: all its song info, sections, chords, effects and the library
    (``song_written``), every vocal track's lyrics in a line (``_lyrics_row``), and what it keeps but does not play."""
    layout = song_layout(state)
    return {
        **song_written(state, layout),
        **({"lyrics": [_lyrics_row(lyrics) for lyrics in fitted(state, sending(state))]} if vocal_tracks(state) else {}),
        **({"not_played": off} if (off := not_played(state, layout, owner=None)) else {}),
    }


def song_written(state: dict[str, Any], layout: Layout) -> dict[str, Any]:
    """``song_view`` but what the song keeps: as it is written, with how long it lasts. An entry a rebar left silent says
    so (``state.KEPT_SILENT``)."""
    song = state["song"] or {}
    structure = state.get("structure") or {}
    library: dict[str, list[str]] = {}
    for item_id, item in sorted(state["library"].items()):
        if item["kind"] != "agent":
            library.setdefault(item["kind"], []).append(library_ref(item_id, latest_version(state, item_id)))
    names = track_names_by_id(state)
    return {
        **song_heading(state, layout),
        **({"midi_file": {k: v for k, v in song["midi_file"].items() if k not in ("chunks", "extensions")}} if "midi_file" in song else {}),
        "starting_values": {key: song.get(key) for key in ("time_sig", "bpm", "key")},
        **{field: [shown_entry(item, names, layout.names) for item in song[field]] for field in SONG_PLACED if field in song},
        **{field: named_entry(song[field], layout.names) if field == TRACK_END else song[field] for field in SONG_UNSETTABLE if field in song},
        **_end_unmet(state, None),
        **_shared_addresses(state, song),
        "sections": section_list(layout),
        **_set_aside(state, layout),
        "chords": _chord_charts(structure),
        "seconds": song_seconds(state, layout),
        "effects": effects_view(state),
        "library": library,
    }


def _end_unmet(state: dict[str, Any], name: str | None, decided: Sending | None = None) -> dict[str, Any]:
    """Where a track (None: the song's conductor track) ends in the file when that is not where its ``track_end`` says:
    with its last event, which comes later (``smf.unmet_ends``)."""
    if TRACK_END not in (state["song"] or {} if name is None else state["tracks"][name]):
        return {}
    found = unmet_ends(decided or sending(state), state).get(name)
    return {"track_end_unmet": found} if found else {}


def track_ends_unmet(state: dict[str, Any]) -> dict[str | None, dict[str, Any]]:
    """The same of the song (None) and every track, by name."""
    owners = [state["song"] or {}, *state["tracks"].values()]
    return unmet_ends(sending(state), state) if any(TRACK_END in owner for owner in owners) else {}


def track_view(state: dict[str, Any], track: str) -> dict[str, Any]:
    """One track whole: its instrument, its mix settings, its other settings, each instrument it names as written
    (``instruments``), the sections it plays and what it keeps but does not play. A vocal track: as written
    (``describe_track``), its words and render read apart (``lyrics_view``)."""
    track, held = track_of(state, track)
    if is_vocal(held):
        return {**describe_track(state, track), "read_more": "get_state(detail='lyrics', track) gives its words, fit, render and sing request."}
    decided = sending(state)
    layout = decided.layout
    off = not_played(state, layout, owner=track)
    current = state["tracks"][track]
    drums = is_drums(state, current["instrument"])
    # the sections where the song plays some of its clip, as the build decides what plays (``Layout.plays``)
    sections = sorted(name for name, compiled in decided.tracks[track].compiled.items() if layout.plays({name: compiled}, drums=drums))
    # the track's own instrument and each of its instrument changes, kept but not played ones too, by reference
    named = dict.fromkeys([current["instrument"], *(change["instrument"] for change in current.get("instrument_changes", []))])
    instruments = {ref: instrument_written(state, ref) for ref in named}
    beyond = bends_beyond_range(decided)
    return {**describe_track(state, track, decided), **({"bends_beyond_range": beyond[track]} if track in beyond else {}),
            "instruments": instruments, "sections": sections, **({"not_played": off} if off else {})}


def instrument_written(state: dict[str, Any], ref: str) -> dict[str, Any]:
    """A library instrument as the song writes it, by the reference that pins its version (``library_body``): its name,
    the numbers the file sends for it (program, bank and bank LSB, each given: ``written_patch``), whether it is a drum
    kit, the soundfont it names (null: chosen from the default one), and the soundfont it plays from (``resource``: its
    path and SHA-256 as it was chosen; left out for one chosen while no soundfont could be read, which plays nothing),
    with ``general_midi`` where that was a General MIDI one when it was chosen, and ``preset``, the name that file gives
    the sound, where the instrument goes by General MIDI's.
    What a synthesizer selects for them is the performed read's."""
    body = library_body(state, ref)
    return {"instrument_name": instrument_name(body), **patch_numbers(written_patch(body)), "drums": body_drums(body), "soundfont": body.get("soundfont"),
            **{field: body[field] for field in ("preset", "resource", "general_midi") if field in body}}


def _kept_soundfont(state: dict[str, Any], ref: str) -> str | None:
    """The soundfont an instrument plays from, as it keeps it (``resource``); None for one that keeps none."""
    kept = library_body(state, ref).get("resource")
    return None if kept is None else kept["soundfont"]


def song_seconds(state: dict[str, Any], layout: Layout) -> float | None:
    """How long the song lasts at its tempos, in seconds (from the time map)."""
    return round(time_map(state, layout).length, 1) if layout.sections else None


def effects_view(state: dict[str, Any]) -> dict[str, Any]:
    """The song's effects as written: for every effect the settings made (an effect with none made is sent nothing), the
    track one plays on by its name (``shown_effects``). What the synthesizer plays them with, and which of them its
    system runs, is the performed read's."""
    chosen = shown_effects(state.get("effects") or {}, track_names_by_id(state))
    return {effect: chosen.get(effect, {}) for effect in EFFECTS}


def _goes_to(track_name: str, track: dict[str, Any], named: dict[Destination, list[str]]) -> dict[str, Any]:
    """Where a track goes, as it is written (``named``: ``destinations.users``): its port and channel; the further channels
    it sets up at its start, each as it is held, so one that names no port still says that it follows the track's; every
    other channel something it holds names (``other_channels``); and the other tracks that name a channel it does
    (``shares_channel``, by the channel), whose messages go to the same channel as its own."""
    own, setup = own_destination(track), setup_destinations(track)
    mine = sorted(to for to, names in named.items() if track_name in names)
    others = [to.shown for to in mine if to not in setup]
    shared = {str(to): rest for to in mine if (rest := [name for name in named[to] if name != track_name])}
    return {
        **own.shown,
        **({SETUP_CHANNELS: track[SETUP_CHANNELS]} if SETUP_CHANNELS in track else {}),
        **({"other_channels": others} if others else {}),
        **({"shares_channel": shared} if shared else {}),
    }


def describe_track(state: dict[str, Any], track_name: str, decided: Sending | None = None, named: dict[Destination, list[str]] | None = None) -> dict[str, Any]:
    """A track as written: its instrument, where it goes (``_goes_to``), its mix settings (``track_mix``: its own where set,
    the instrument's defaults otherwise; a track that leaves its instrument out at its start sends its own alone, and lists
    the rest: ``unsent_mix``), and the rest of its settings, each only where it gives it (``TRACK_EXTRAS``). The messages the song sends are the
    build's (``decided``, and the channels its tracks name, ``named``, each given by a caller that has it), and what the
    synthesizer holds at a bar is the performed read's. A vocal track: its kind, owner, mix and what sings it."""
    current = state["tracks"][track_name]
    if is_vocal(current):
        return {"track": track_name, "kind": VOCAL, "owner": current["owner"], "mix": vocal_mix(current), "own_mix": sorted(current.get("mix", {})),
                **{key: current[key] for key in VOCAL_SETTINGS if key in current}}
    body = library_body(state, current["instrument"])
    names = section_names_by_id((state.get("structure") or {}).get("sections", {}))
    return {
        "track": track_name,
        "instrument": current["instrument"],
        "instrument_name": instrument_name(body),
        **({"soundfont": body["soundfont"]} if body.get("soundfont") else {}),
        # the file's own name for a sound that goes by General MIDI's; the soundfont the instrument plays from, as it was
        # chosen (path and SHA-256); none kept: it plays nothing; and whether that was a General MIDI one then
        **{field: body[field] for field in ("preset", "resource", "general_midi") if field in body},
        "drums": body_drums(body),
        **_goes_to(track_name, current, users(state) if named is None else named),
        "owner": current["owner"],
        "style": current["style"],
        "mix": track_mix(body, current.get("mix")).settings(),
        "own_mix": sorted(current.get("mix", {})),
        **{key: current[key] for key in ("file_track", INSTRUMENT_AT_START) if key in current},
        **({} if sends_default_mix(current) else {"unsent_mix": sorted(MIX_LEVELS.keys() - current.get("mix", {}).keys())}),
        **{field: body[field] for field in ("bank", "bank_lsb") if body.get(field)},
        **{field: current[field] for field in TRACK_EXTRAS if field in current},
        **{field: [named_entry(item, names) for item in current[field]] for field in TRACK_PLACED if field in current},
        **({TRACK_END: named_entry(current[TRACK_END], names), **_end_unmet(state, track_name, decided)} if TRACK_END in current else {}),
        **_shared_addresses(state, current, decided),
    }


def beyond_range(state: dict[str, Any], layout: Layout) -> dict[str, dict[str, Any]]:
    """What ``smf.bends_beyond_range`` tells of the tracks, where the song is not built whole: each track's bends beyond
    (``smf.bends_beyond``)."""
    return {name: beyond_places(found, layout) for name, found in bends_beyond(state).items()}


def _shared_addresses(state: dict[str, Any], owner: dict[str, Any], decided: Sending | None = None) -> dict[str, dict[str, list[str]]]:
    """What the named ``system_exclusive`` entries of the song or a track write that any number of tracks can play from
    (``shared_address``), each with the tracks that can play from it as the song is written: by their drum map or
    setup, the one a drum track has without choosing included (``drum_maps``), or by a user drum set or a program among
    their instruments and the program changes of their ``channel_messages``. Nothing when no entry writes one. Messages
    given as bytes and what a reset leaves are not read here: which parts play from it is the synthesizer's, at each moment
    of the song, and the performed read tells it."""
    addresses = dict.fromkeys(address for entry in owner.get("system_exclusive", []) if (address := shared_address(entry)) is not None)
    if not addresses:
        return {}
    decided = decided or sending(state)
    xg_on = any(entry.get("message") == "xg_on" for held in (state["song"] or {}, *(track for _, track in instrument_tracks(state)))
                for entry in held.get("system_exclusive", []))

    def plays_from(name: str, track: dict[str, Any], kind: str, number: int) -> bool:
        if kind in DRUM_KEY:
            channels = {to.channel for to in decided.tracks[name].reaches}
            return is_drums(state, track["instrument"]) and written_drum_map(kind, number) in drum_maps(channels, track, xg_on=xg_on)
        if kind == "user_drum_set" and not is_drums(state, track["instrument"]):  # a track changes only to instruments of its own kind
            return False
        program = USER_DRUM_SETS[number] if kind == "user_drum_set" else number
        refs = (track["instrument"], *(change["instrument"] for change in track.get("instrument_changes", [])))
        return program in (*(written_patch(library_body(state, ref))[0] for ref in refs), *(entry.get("program") for entry in track.get("channel_messages", [])))

    return {"shared_addresses": {f"{kind} {number}": [name for name, track in instrument_tracks(state) if plays_from(name, track, kind, number)]
                                 for kind, number in addresses}}


def _chord_charts(structure: dict[str, Any]) -> dict[str, str]:
    return {name: section["chords"] for name, section in structure.get("sections", {}).items() if "chords" in section}


def _soundfont_differences(state, layout, held, start=0, end=None):
    """A changed or unconfirmed source at a selection, in song order. A later choice at the same tick cannot hide it."""
    if not held.soundfont_differences:
        return []
    names = track_names_by_id(state)
    schedule = last_build(state).schedule
    result = []
    for row in held.soundfont_differences:
        message = schedule[row["index"]]
        if message.tick >= start and (end is None or message.tick < end or message.tick == end == layout.end):
            result.append({"track": names[message.origin], "at": format_position(message.tick, layout.song_grid) if layout.bars else None,
                           **{key: value for key, value in row.items() if key != "index"}})
    return result


def timeline(state: dict[str, Any], held: Held, work: Work | BandroomError | None = None) -> dict[str, Any]:
    """The whole song laid out in absolute ticks, for the studio.

    The studio only draws this; every musical decision (layout, compiling clips) happens here, and what the
    synthesizer holds (each track's values and the sound it plays, the system it plays in) is the engine's, from
    ``held`` for the song as the studio performs it. What the work keeps (``work``: one read of it at this very state's
    revision, or why it could not be read) gives each vocal track's line and the mutes (``core.vocals``). The song's
    tracks, instrument and vocal, are ``order`` (their ids in track order, ``state.ordered_tracks``): what the studio
    lays out, Play asks of and mutes all; the instrument tracks' rows (``tracks``) and the vocal tracks' (``vocals``)
    are each in that order.
    """
    decided = sending(state)  # what the song sends: the rows read it and decide none of it again
    layout = decided.layout
    structure = state.get("structure") or {}
    song = state["song"] or {}
    played = held_series(held)
    settings = _settings_held(held, decided)
    singing = sung_on(state, decided)
    beyond = bends_beyond_range(decided)
    named = users(state)
    tracks = []
    for track_name, track in instrument_tracks(state):
        body = library_body(state, track["instrument"])
        sent = decided.tracks[track_name]
        clips = state["clips"].get(track_name, {})
        notes = [[p.start, p.note.duration, p.pitch, p.note.velocity] for p in sent.placed]
        # the lyric events the file sends, in its order (``LyricEvent.key``), which the page keeps: each source apart
        sung = singing.get(track_name, [])
        sent_lyrics = sorted(lyric_events(sent, sung), key=lambda event: event.key)
        # what the synthesizer holds for the track over the song (``track_held``): the parts that receive a channel it
        # sends to, and on each, where it receives one, the values the performed read shows, each as a lane, and the
        # sound it plays; beside them the sounds that cannot be played which it selects or its notes need (``lacking``)
        if played is not None:
            held_rows = _track_rows(played, decided, sent)
            # beside the lanes, what the performed read gives beside its bars, by its names there
            held_rows |= {"synthesizer_settings": settings["tracks"].get(track_name, {}), "user_drum_keys": _key_lanes(played, track["id"])}
        else:
            held_rows = {"receivers": [], "lanes": [], "sounds": []}
        if lacking := held.lacking_of(track["id"]):
            held_rows["lacking"] = lacking
        tracks.append(
            {
                "id": track["id"],  # what the studio holds the track by, from the row to the edit
                **describe_track(state, track_name, decided, named),
                **({"bends_beyond_range": beyond[track_name]} if track_name in beyond else {}),
                # the written instrument's program, bank and bank LSB (``written_patch``), each given, a bank it leaves out
                # as 0; the track's reads give the banks only when they are not 0
                **patch_numbers(written_patch(body)),
                # every soundfont the track's instrument uses play from, as each keeps it (``resource``: its path); null for
                # a use that keeps none, which plays nothing
                "soundfonts": sorted({_kept_soundfont(state, row.use.instrument) for row in sent.rows if row.use is not None}, key=lambda f: f or ""),
                "plays": sent.plays,  # whether it plays: notes, automation or channel messages
                # the channel mode messages sent, as a series (``bandroom.spans``): [tick, the messages sent there] from
                # each tick they are sent at, [0, null] before the first
                "mode_messages_played": _mode_spans(track, sent.rows),
                # its system exclusive and sequencer-specific entries where the file sends them (one may send several
                # messages), as [tick, the field each is in]
                "exclusive_played": [[at, source[0]] for source, at in _first_sent(sent.rows, ("system_exclusive", "sequencer_specific")).items()],
                "clips": {name: {"author": e["author"], "revision": e["revision"]} for name, e in sorted(clips.items())},
                "notes": sorted(notes),
                # its note lyrics, and the syllables of each vocal track it guides (by its name and id), each as
                # [tick, ticks, text]
                "note_lyrics": [[e.tick, e.length, e.text] for e in sent_lyrics if e.source[0] == NOTE_LYRIC],
                "lyrics": [{"track": lyrics.name, "id": lyrics.record["id"], **_sung_by(lyrics),
                            "syllables": [[e.tick, e.length, e.text] for e in sent_lyrics if e.source[:2] == (LYRICS, lyrics.name)]} for lyrics in sung],
                **held_rows,
            }
        )
    heading = song_heading(state, layout)
    times = time_map(state, layout) if song else None
    read = work if isinstance(work, Work) else None
    parts = vocals(state, decided, read)
    off = muted(state, read) if read is not None else None
    return {
        "revision": state["revision"],
        # the performance the held values are of, and why there are none when there are none
        "performance": held.performance,
        "held_unavailable": held.unavailable,
        **({"soundfont_differences": _soundfont_differences(state, layout, held)} if held.soundfont_differences else {}),
        "held_limit": LIMIT,
        # the system the synthesizer plays in ("gm", "gm2", "gs" or "xg"), as [tick, system] where it changes
        "systems": [list(point) for point in played.song["system"]] if played is not None else [],
        # what the synthesizer holds for the whole song, the values the performed read shows (``HeldSeries.shown``),
        # each as a lane, and its own settings that hold alike over the whole song (``_settings_held``)
        "synthesizer": {"lanes": _lanes(played, None), "settings": settings["song"]} if played is not None else {"lanes": []},
        "info": {k: heading[k] for k in ("title", "key", "time_sig", "bpm")},
        # The song's time map, as [tick, seconds, BPM from there on] at every tempo change and at the end. The studio
        # turns ticks into seconds and back only by interpolating between two of these, and shows the tempo from them.
        "time_map": [list(row) for row in times.breakpoints()] if times else [],
        # Ticks per quarter note: the scale the studio draws at, never used for time.
        "ppq": PPQ,
        # Every bar as [start tick, beats in the bar, beat note value, ticks per beat, start in seconds].
        "bars": [[bar.start, bar.numerator, bar.denominator, bar.beat_ticks, times.seconds(bar.start)] for bar in layout.bars] if times else [],
        # Where each bar's beats start and where it ends, in ticks, one row per bar as ``bars``: each beat as a song
        # address becomes a tick everywhere (``Layout.tick``; the beats a bar has: ``TimeSig.beats``), and the bar's
        # end (``Bar.end``); the studio looks them up and does not work them out.
        "bar_beats": [[*(layout.tick(bar.number, beat) for beat in range(first, last + 1)), bar.end]
                      for bar in layout.bars for first, last in [bar.time_sig.beats]] if times else [],
        # The key from each point on, as [tick, key].
        "keys": [list(point) for point in key_spans(state, layout)] if song else [],
        "sections": [{**row, "start_tick": section.start_tick, "ticks": section.ticks} for row, section in zip(section_list(layout), layout.sections)],
        "total_ticks": layout.end,
        "chords": _chord_charts(structure),
        "order": [track["id"] for _, track in ordered_tracks(state)],
        "tracks": tracks,
        # every vocal track as the song plays it (``Vocal.summary``): its owner, its words (each line ending one LF;
        # none when it has none), how its fit stands and its guide, its mix, what it needs before it can be rendered,
        # how its line stands ("unreadable" when the work could not be read), the render it plays when it keeps one,
        # and its newest sing request
        "vocals": [{**part.summary(), "owner": record["owner"], **({"text": with_line_ends(record["text"])} if "text" in record else {})}
                   for part in parts for record in [state["tracks"][part.name]]],
        # the ids of the tracks switched off, instrument and vocal; null when the work could not be read: then no one
        # is known to be on
        "muted": off,
        # the vocal tracks, by id, that Play waits for (``core.vocals.unready``: switched on, with no render); null when
        # the work could not be read, which is not none
        "unready": [part.id for part in unready(parts, off)] if off is not None else None,
        # what a poll compares (the newest row ids of the work), or why the work could not be read
        "work": (dict(work.changes) if isinstance(work, Work)
                 else {"unavailable": work.to_dict() if isinstance(work, BandroomError) else None}),
        "drum_names": {str(k): v for k, v in DRUM_NOTES.items()},
        # the controller each of a track's mix levels is sent as, by the level's name; the studio hears a level it is
        # moving by these and knows no controller number of its own
        "mix_levels": dict(MIX_LEVELS),
        # which of the song's effects each send reaches (``held.SEND_REACHES``), as [tick, effect] where it changes;
        # null when the held values are not known (``held_unavailable``)
        "sends_reach": {send: [list(point) for point in played.song[name]] for send, name in SEND_REACHES.items()} if played is not None else None,
        # whether the song sends a system exclusive message given as its bytes (``smf.sends_exclusive_data``)
        "exclusive_data": sends_exclusive_data(state, layout),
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


def held_series(held: Held) -> HeldSeries | None:
    """The engine's held values for the song. None when there is no held state."""
    if held.unavailable is not None:
        return None
    return series(held)


# The range a lane is drawn in, where MIDI fixes it: a controller and a pressure from 0 to 127.
_MIDI_RANGE = (DATA_BYTE_MIN, DATA_BYTE_MAX)


def _first_sent(rows: list[Sent], fields: tuple[str, ...]) -> dict[tuple[Any, ...], int]:
    """The entries of a track's lists ``fields`` that send a message of the file, each by its source (its list and index),
    in the order sent, with the tick of its first."""
    out: dict[tuple[Any, ...], int] = {}
    for row in rows:
        if row.source is not None and row.source[0] in fields and in_file(row.message):
            out.setdefault(row.source, row.tick)
    return out


def _mode_spans(track: dict[str, Any], rows: list[Sent]) -> list[list[Any]]:
    """The channel mode messages of a track as a series: the messages sent at each tick, in the order sent, and nothing
    before the first."""
    sent: dict[int, list[str]] = {}
    for (_, n), at in _first_sent(rows, ("mode_messages",)).items():
        sent.setdefault(at, []).append(track["mode_messages"][n]["message"])
    return [list(span) for span in from_start(sorted(sent.items()), None)]


def _parts_sent_to(decided: Sending, sent: TrackSending) -> tuple[int, ...]:
    """The channels a track sends to (``TrackSending.reaches``), each among all of the synthesizer's."""
    return tuple(map(decided.part, sent.reaches))


def _received_by(played: HeldSeries, decided: Sending, sent: TrackSending) -> list[Point]:
    """Which parts receive each channel a track sends to, for one that sends to several: {the channel, as
    ``shares_channel`` names it: [part, ...]} from tick 0 and at every tick any of them changes, though the parts that
    receive one stay the same together. Empty for a track that sends to one, whose receivers say it."""
    if len(sent.reaches) < 2:
        return []
    by = {str(to): played.receivers((decided.part(to),)) for to in sent.reaches}
    return [(tick, {name: list(value_at(points, tick)) for name, points in by.items()}) for tick in sorted({tick for points in by.values() for tick, _ in points})]


def _track_rows(played: HeldSeries, decided: Sending, sent: TrackSending) -> dict[str, Any]:
    """What the synthesizer holds for a track (``track_held``), as the studio draws it: ``receivers``, the parts that
    receive a channel it sends to as [tick, [part, ...]] from each tick they change (an empty list: none does), and where it
    sends to several, ``receivers_by_channel``, those of each (``_received_by``), as [tick, {channel: [part, ...]}]; ``lanes``,
    the values the reads show on each of those parts where it receives one, each with its ``part`` and those stretches
    (``spans``); and ``sounds``, each of those parts' sound from each tick on, as [tick, [{part, sound}, ...]] in the order
    of ``receivers``, with the reason for a null sound or the mark of a file preset (``HeldSeries.sound``)."""
    receivers, stretches = track_held(played, _parts_sent_to(decided, sent))
    by_channel = _received_by(played, decided, sent)
    sounds = {part: played.sounds(part, marked=True) for part in stretches}
    changes = sorted({tick for tick, _ in receivers} | {tick for points in sounds.values() for tick, _ in points})
    sounding: list[list[Any]] = []
    for tick in changes:
        now = [{"part": part, **value_at(sounds[part], tick)} for part in value_at(receivers, tick)]
        if not sounding or sounding[-1][1] != now:
            sounding.append([tick, now])
    return {
        "receivers": [[tick, list(parts_there)] for tick, parts_there in receivers],
        **({"receivers_by_channel": [list(point) for point in by_channel]} if by_channel else {}),
        "lanes": [{**lane, "part": part} for part, runs in stretches.items() for lane in _lanes(played, part, within=runs)],
        "sounds": sounding,
    }


def track_held(played: HeldSeries, channels: Collection[int]) -> tuple[list[Point], dict[int, list[Stretch]]]:
    """What the synthesizer holds for what is sent to ``channels`` (each counted over all of the synthesizer's), a track's
    or a note's, the one decision both reads take: the parts that receive one of them over the song
    (``HeldSeries.receivers``), and for each part that does at some point, in order, the stretches it does, as [start, end)
    ticks (the last one ends past the song's end when the part still receives one there, so its last group is inside).
    What a part holds is its own, whichever tracks sent it; it is the track's only within those stretches (``owned``): in a
    gap it is another track's, or nobody's, and from where the part receives a channel of the track's again it is the
    track's again, as it is then."""
    receivers = played.receivers(channels)
    stretches: dict[int, list[Stretch]] = {}
    for n, (tick, parts) in enumerate(receivers):
        until = receivers[n + 1][0] if n + 1 < len(receivers) else played.end + 1
        for part in parts:
            runs = stretches.setdefault(part, [])
            if runs and runs[-1][1] == tick:
                runs[-1] = (runs[-1][0], until)
            else:
                runs.append((tick, until))
    return receivers, dict(sorted(stretches.items()))


def _lanes(played: HeldSeries, part: int | None, *, within: list[Stretch] | None = None) -> list[dict[str, Any]]:
    """The values the reads show of a part, or of the whole song (``part`` None) (``HeldSeries.shown``), each as
    {name, min, max, points: [tick, value]} (no min and max for a value that is not a number), one that holds the same
    over the whole song with its one point. A value a part no longer holds is null from where it stops. ``within``: a
    part's values as a track's, only in the stretches where it receives the track's channel, given as the lane's
    ``spans`` ([start, end) ticks); outside them the lane has no value of the track's."""
    return [
        {"name": name, **_lane_range(played, part, name, points, within), "points": [list(point) for point in points],
         **({"spans": [list(run) for run in within]} if within is not None else {})}
        for name, points in played.shown(part, within=within).items()
    ]


def _lane_range(played: HeldSeries, part: int | None, name: str, points: list[Point], within: list[Stretch] | None = None) -> dict[str, Any]:
    """The range a lane is drawn in: a bend over the bend range its part holds (``within`` those stretches), a part's
    controller or pressure over MIDI's, any other number between its lowest and highest value; none for a value that
    is not a number (a system, a list of parameters)."""
    values = [value for _, value in points if value is not None]
    if part is not None and (name == curve_name(BEND, None, drums=False) or name.startswith(f"{KEY_BEND} ")):  # only a bend reads its part's bend range
        ranges = played.parts.get(part, {}).get(BEND_RANGE, [])
        reaches = [abs(value) for _, value in (ranges if within is None else owned(ranges, within)) if value is not None]
        if reaches:
            return {"min": -max(reaches), "max": max(reaches)}
    if part is not None and (name.startswith((KEY_PRESSURE, PRESSURE)) or name in _CONTROLLER_NAMES):  # their names start with their kind
        return dict(zip(("min", "max"), _MIDI_RANGE))
    if values and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
        return {"min": min(values), "max": max(values)}
    return {}


_CONTROLLER_NAMES = frozenset(curve_name(CONTROLLER, number, drums=False) for number in DATA_BYTES)


def performed_view(state: dict[str, Any], held: Held, bars: str, *, track: str | None = None, conductor: bool = False) -> dict[str, Any]:
    """What plays, bar by bar, over the song bars ``bars`` ("9" or "9-12"). For each bar: its written address (section and
    the section's bar), whether a transition begins it, its time signature,
    start in seconds, tempo and key, and what the synthesizer holds: song-wide, and for each track the parts that receive a
    channel it sends to (``track_held``), which of them receives which where it sends to several (``_received_by``), and, on
    each of them, its sound and values where it receives one (``owned``): a
    part that takes several tracks' messages holds the same for each. The first bar gives every value; a later bar only what
    differs from where the bar before it ends, and a part that starts receiving the channel again gives every value there. A
    value that changes inside a bar is listed as [position, value] from the bar's start (for a part that starts receiving
    the channel inside the bar, from there) and at each change; a value a part no longer holds is null. The song's last bar
    also gives ``end``: what the song's last group (its End of Track) changes at the song's end, its tempo included, whether
    or not anything is held. Time, tempo and key are the time map's, tempo at each tick a tempo is sent at; held values are
    the engine's for the song as the studio performs it, within ``held_limit``. Beside the bars is what holds over the whole
    song: every channel each track sends to, by its port and channel and the synthesizer's part whose own it is
    (``channels``); the synthesizer's own settings (``_settings_held``); and where each key of a GS user drum set came from
    as the song struck it (``_keys_struck``). So are the sounds that cannot be played, with why (``lacking``): a part one
    was selected on gives no sound there, and the rest of what was sent to it holds. ``track`` or ``conductor``: also what
    the MIDI file's track for that track, or for the song itself, sends in those bars (``_sent_view``)."""
    require(track is None or not conductor, "BAD_ARGUMENT", "Give a track or conductor=true, not both", where="conductor", hint="The conductor track is the song's own: its tempo, signatures, markers and system exclusive.")
    layout = song_layout(state)
    first, last = bar_range(bars, layout.total_bars)
    times = time_map(state, layout)
    keys = key_spans(state, layout)
    transitions = layout.transitions()
    played = held_series(held)
    decided = sending(state)
    grid = layout.song_grid
    tempo = [(tick, round(bpm, 3)) for tick, _, _, bpm in times.changes]  # each tempo the file sends, the song's end's too
    # what the read has said each value is where the bar before ends, by its owner (None: the song; a track and a part)
    said: dict[tuple[Any, str], Any] = {}

    def over_bar(owner: Any, name: str, points: list[Point], start: int, end: int, opens: bool = True) -> Any:
        """A value over one bar, as the read gives it: _UNSAID when it says nothing new. ``opens``: the owner holds it
        from the bar's start; otherwise (a part that starts receiving the track's channel inside the bar) it is given
        from where it starts, which its points hold (``owned``)."""
        moves = starts_in(points, start, end)
        if not opens:
            if moves:
                said[(owner, name)] = moves[-1][1]
            return [[format_position(at, grid), value] for at, value in moves] or _UNSAID
        opening = value_at(points, start)
        closing = moves[-1][1] if moves else opening
        before = said.get((owner, name), _UNSAID)
        said[(owner, name)] = closing
        if moves:
            return [[format_position(start, grid), opening], *([format_position(at, grid), value] for at, value in moves)]
        return _UNSAID if before == opening else opening

    def at_end(owner: Any, name: str, points: list[Point], opens: bool = True) -> Any:
        """A value as the song's last group leaves it, when that differs from what the read said it is before."""
        value = value_at(points, layout.end)
        return _UNSAID if said.get((owner, name), _UNSAID) == value else value

    # The held series every bar reads, decided once for this read and dropped with it: the song-wide values shown, and
    # for each track its receivers and, on each part that receives a channel it sends to somewhere, the stretches it does
    # and its sound and values shown within them (``track_held``, ``owned``). A bar only picks its stretch.
    song_shown: dict[str, list[Point]] = {}
    held_tracks: list[tuple[str, dict[str, list[Point]], list[tuple[int, list[Stretch], dict[str, list[Point]]]]]] = []
    if played is not None:
        song_shown = played.shown()
        for track_name, sent in decided.tracks.items():
            receivers, stretches = track_held(played, _parts_sent_to(decided, sent))
            by_channel = _received_by(played, decided, sent)
            held_tracks.append((track_name, {"receivers": [(tick, list(p)) for tick, p in receivers], **({"receivers_by_channel": by_channel} if by_channel else {})},
                                [(part, runs, {**played.sound_fields(part, runs), **played.shown(part, within=runs)})
                                 for part, runs in stretches.items()]))

    def held_rows(values_of: Callable[..., Any], start: int, end: int) -> tuple[dict[str, Any], dict[str, Any]]:
        """The song-wide values and each track's receivers and the parts that receive its channel from ``start`` to
        ``end`` (the song's last group: from its end to one tick past it), each part's values only where it receives
        the channel (``owned``), as ``values_of`` gives each value. A part that did not receive the channel just before
        ``start`` gives every value again."""
        song_values = {name: value for name, points in song_shown.items() if (value := values_of(None, name, points)) is not _UNSAID}
        tracks: dict[str, Any] = {}
        for track_name, reception, on_stretches in held_tracks:
            values: dict[str, Any] = {name: now for name, points in reception.items() if (now := values_of((track_name, None), name, points)) is not _UNSAID}
            on_parts: dict[str, Any] = {}
            for part, runs, series_there in on_stretches:
                if not any(s < end and e > start for s, e in runs):
                    continue  # it does not receive the channel here
                owner = (track_name, part)
                if not any(s < start < e for s, e in runs):  # it starts receiving the channel here: every value again
                    for key in [key for key in said if key[0] == owner]:
                        del said[key]
                opens = any(s <= start < e for s, e in runs)
                part_values = {name: value for name, points in series_there.items()
                               if (value := values_of(owner, name, points, opens)) is not _UNSAID}
                if part_values:
                    on_parts[str(part)] = part_values
            if on_parts:
                values["parts"] = on_parts
            if values:
                tracks[track_name] = values
        return song_values, tracks

    rows = []
    for number in range(first, last + 1):
        bar = layout.bars[shifted(number, 1, 0)]
        row: dict[str, Any] = {
            "bar": number,
            "section": layout.section_of[number].name,
            "section_bar": bar.section_bar,
            **({"transition": True} if number in transitions else {}),
            "time_sig": str(bar.time_sig),
            "seconds": round(times.seconds(bar.start), 3),
        }
        for name, points in (("tempo", tempo), ("key", keys)):
            if (value := over_bar(None, name, points, bar.start, bar.end)) is not _UNSAID:
                row[name] = value
        if played is not None:
            song_values, tracks = held_rows(lambda owner, name, points, opens=True: over_bar(owner, name, points, bar.start, bar.end, opens),
                                            bar.start, bar.end)
            if song_values:
                row["synthesizer"] = song_values
            if tracks:
                row["tracks"] = tracks
        if number == layout.total_bars:  # the song's last group, at its end: once, in the last bar
            ending = {name: value for name, points in (("tempo", tempo), ("key", keys)) if (value := at_end(None, name, points)) is not _UNSAID}
            if played is not None:
                song_end, tracks_end = held_rows(at_end, layout.end, layout.end + 1)
                ending.update({**({"synthesizer": song_end} if song_end else {}), **({"tracks": tracks_end} if tracks_end else {})})
            if ending:
                row["end"] = ending
        rows.append(row)
    out: dict[str, Any] = {"revision": state["revision"], "bars": rows}
    if played is None:
        # no held values: why, and what is written stays readable with the other details
        out["held_unavailable"] = held.unavailable
    else:
        out["held_limit"] = LIMIT
        out["synthesizer_settings"] = _settings_held(held, decided)
        begins, ends = layout.bars[shifted(first, 1, 0)].start, layout.bars[shifted(last, 1, 0)].end
        if differences := _soundfont_differences(state, layout, held, begins, ends):
            out["soundfont_differences"] = differences
        if struck := {name: rows for name, track in instrument_tracks(state) if (rows := _keys_struck(played, track["id"], begins, ends, grid))}:
            out["user_drum_keys"] = struck
    out["channels"] = {name: [{**to.shown, "part": decided.part(to)} for to in sent.reaches] for name, sent in decided.tracks.items()}
    if held.lacking:
        # the sounds that cannot be played now, and why, whether or not the engine ran, each with the track that selects it
        # and the tracks whose notes need it: with one of those switched on, the song is not played (null: the engine did
        # not run, which alone tells them)
        names = track_names_by_id(state)
        out["lacking"] = [{**{key: entry[key] for key in ("track", "soundfont", "code", "message")},
                           "needed_by": None if held.needs is None else [names[id_] for number, id_ in sorted(held.needs) if number == n and id_ in names]}
                          for n, entry in enumerate(held.lacking)]
    if track is not None or conductor:
        holder = None
        if track is not None:
            holder, own = track_of(state, track)
            require_kind(holder, own, vocal=False, doing="sends MIDI messages")
        out["written"], numbers = _written_view(state, layout, decided, holder, first, last)
        out["sent"] = _sent_view(state, layout, holder, numbers, first, last)
    return out


def _written_view(state: dict[str, Any], layout: Layout, decided: Sending, holder: str | None, first: int, last: int) -> tuple[dict[str, Any], dict[tuple[str, Place], int]]:
    """The written MIDI items of a track (None: the song's own) that play in the song bars ``first``-``last``, and those
    their sections keep without playing them, each with its target for ``patch_midi``; what reaches into the bars or
    follows them from outside (``around``); and how many items sections out of the song keep. Beside it each listed item's
    row number, by its section and its place there."""
    items = written_items(state, layout, holder)
    named = targets(layout, items)
    grid = layout.song_grid
    start, end = layout.bars[shifted(first, 1, 0)].start, layout.bars[shifted(last, 1, 0)].end
    here = {section.name: section for section in layout.sections if section.start_tick < end and start < section.end_tick}

    def row(item: Item) -> list[Any]:
        target = named[item.section, item.place]
        return [None if item.tick is None else format_position(item.tick, grid), target, {name: value for name, value in item.holds.items() if name not in target},
                *(["only its arrival plays: the ramp that goes on from there is kept, not played"] if item.kept else [])]

    listed = [*sorted((item for item in items if item.in_range(start, end) or item.tick == end == layout.end), key=lambda item: item.order),
              *(item for item in items if item.tick is None and item.section in here)]
    sounding = {(one.section.name, Place(NOTES, one.note.index)) for one in (decided.tracks[holder].placed if holder is not None else []) if one.start < start < one.end}
    around = [item for item in items if (item.section, item.place) in sounding]
    lines: dict[tuple[Any, ...], list[Item]] = {}  # each curve and each list of marks of the sections there, by its points that play
    for item in items:
        if item.reach is not None and item.section in here and (item.field in CURVE_FIELDS or item.field in SECTION_MARKS):
            lines.setdefault((item.section, item.field, item.place.index if item.field in CURVE_FIELDS else None), []).append(item)
    for line in lines.values():
        line.sort(key=lambda item: item.order)
        before, after = [item for item in line if item.reach < start], [item for item in line if item.reach >= end]  # type: ignore[operator]
        around += [*before[-1:], *after[:1]]
    elsewhere = Counter(item.section for item in items if item.section not in layout.by_name)
    return {
        "format": ["position (bar:beat:tick over the song; null: kept, not played)", "target for patch_midi", "what it holds beside", "what of it is not played, where only a part is"],
        "items": [row(item) for item in listed],
        **({"around": [row(item) for item in sorted(around, key=lambda item: item.order)]} if around else {}),
        **({"out_of_song": dict(elsewhere)} if elsewhere else {}),
    }, {(item.section, item.place): n for n, item in enumerate(listed)}


def source_shown(state: dict[str, Any], layout: Layout, holder: str | None) -> Callable[[tuple[Any, ...] | None], Any]:
    """What tells where something the song (None) or a track sends is written, by its ``Sent.source``: the item's target
    for ``patch_midi``, or, for what is written in no list and no clip, what sets it in words."""
    names = track_names_by_id(state)

    @cache
    def of(whose: str | None) -> dict[tuple[str, Place], dict[str, Any]]:
        return targets(layout, written_items(state, layout, whose))

    def shown(source: tuple[Any, ...] | None, whose: str | None = holder) -> Any:
        if source is None:
            return None
        kind, *rest = source
        if kind == CARRIED:
            return shown(rest[1], names[rest[0]])
        if (at := item_of(state, layout, whose, source)) is not None:
            return of(whose)[at]
        return {"section": lambda: f"{rest[1] if len(rest) > 1 else 'marker'} of section {layout.names[rest[0]]}", LYRICS: lambda: f"lyrics of {rest[0]}", SETTING: lambda: rest[0]}.get(kind, lambda: kind)()

    return shown


def item_of(state: dict[str, Any], layout: Layout, holder: str | None, source: tuple[Any, ...] | None) -> tuple[str, Place] | None:
    """The written item a message of the song (None) or of a track comes from (``Sent.source``), by its section and its
    place there; None for one that comes from no item of its sender's."""
    kind, *rest = source or (None,)
    if kind in ("note", NOTE_LYRIC):
        return layout.names[rest[0]], Place(NOTES, rest[1])
    if kind == "curve":
        return layout.names[rest[0]], rest[3]._replace(point=rest[4].point)
    if holder is None and kind in SECTION_MARKS:
        return layout.names[rest[0]], Place(kind, rest[1])
    if kind in (SONG_PLACED if holder is None else TRACK_PLACED):
        entries = (state["song"] if holder is None else state["tracks"][holder])[kind]
        return layout.names[entries[rest[0]]["section"]], Place(kind, rest[0])
    return None


def _sent_view(state: dict[str, Any], layout: Layout, track: str | None, numbers: dict[tuple[str, Place], int], first: int, last: int) -> dict[str, Any]:
    """What originates in ``track`` (None: the song itself) over the song bars
    ``first``-``last``, in the order of the file, and where it ends: the messages of the build, as a reading of the file
    gives them (``message_event``), each with the port and channel it goes to and where it comes from: the row of the
    written item (``numbers``), or what ``source_shown`` says. A bend the track sends again for the bend range it changed is
    told with the track that wrote it (``bend_of``). The song's last bar has what is sent at the song's end too. ``beside``:
    what the synthesizer takes there that no MIDI message carries, each with the row of ``messages`` it goes before."""
    out: dict[str, Any] = {"conductor": True} if track is None else {"track": track}
    origin = None if track is None else state["tracks"][track]["id"]
    try:
        built = last_build(state)
    except BandroomError as exc:
        return {**out, "unavailable": exc.to_dict()}
    file_track = 0 if track is None else file_number(state["tracks"][track])
    endings = [m.tick for m in built.schedule if m.data[:2] == b"\xff\x2f" and m.file_track == file_track]
    grid = layout.song_grid
    start, end = layout.bars[shifted(first, 1, 0)].start, layout.bars[shifted(last, 1, 0)].end
    names = track_names_by_id(state)

    def value(name: str, given: Any, text: str | None) -> Any:
        return text if name in TEXT_FIELDS else list(given) if isinstance(given, tuple) else given

    def row(message: Scheduled) -> list[Any]:
        """A message with where it goes, both counted from 1: the port in force, or the one a port event names; and its
        channel, or the one a channel prefix names."""
        event = message_event(message.data, message.tick, message.packet)
        return [format_position(event.tick, grid), event.kind, {
            **{name: value(name, given, text_of(event)) for name, given in event.values},
            **({"port": event.get("port") + 1} if event.kind == "midi_port" else {"port": message.port} if message.port is not None else {}),
            **({"channel": event.channel + 1} if event.channel is not None else {}),
            **({"bend_of": names[message.source[1]]} if message.source is not None and message.source[0] == CARRIED else {}),
        }, from_(message.source)]

    shown = source_shown(state, layout, track)

    def from_(source: tuple[Any, ...] | None) -> Any:
        """The row of the written item it comes from, where that is listed; else what says where it is written."""
        number = numbers.get(item_of(state, layout, track, source))  # type: ignore[arg-type]
        return shown(source) if number is None else number

    def own(message: Beside) -> list[Any]:
        """What only the synthesizer takes, as a message's row."""
        if isinstance(message, KeyBend):
            kind, values = "key bend", {"key": message.key, "bend": message.bend, "port": message.port, "channel": message.channel + 1}
        elif isinstance(message, SynthesizerChange):
            kind, values = "synthesizer settings", {**message.settings, **({} if message.channel is None else {"port": message.port, "channel": message.channel + 1})}
        else:
            kind, values = "own message", {"data": list(message.data)}
        return [format_position(message.tick, grid), kind, values, from_(message.source)]

    def within(message: Scheduled | Beside) -> bool:
        return start <= message.tick and (message.tick < end or last == layout.total_bars)

    here = [n for n, message in enumerate(built.schedule) if message.origin == origin and within(message)]
    beside = [[*own(message), bisect_left(here, message.before)] for message in built.beside if message.origin == origin and within(message)]
    return {
        **out,
        "end": format_position(max(endings, default=layout.end), grid),  # its End of Track is its last
        "format": ["position (bar:beat:tick over the song)", "message", "its values, with the port and channel it goes to",
                   "where it is written: the row of written.items (from 0), a target, or what sets it"],
        "messages": [row(built.schedule[n]) for n in here],
        **({"beside": beside, "beside_format": "what only the synthesizer takes, as messages, and last the row of messages (from 0) it goes before"} if beside else {}),
    }


def _settings_held(held: Held, decided: Sending) -> dict[str, Any]:
    """The synthesizer's own settings that the engine holds alike over the whole song: the song's, and for each track, by
    each part whose channel it sends to, those that are not what a part starts with (none: it is left out). One the song
    changes on its bars is among the held values instead (``held.SYNTHESIZER``), with where it changes."""
    settings = held.synthesizer or {}
    held_parts = settings.get("parts", [])
    played = held_series(held)

    def constant(part: int | None, own: dict[str, Any]) -> dict[str, Any]:
        moved = set(played.moved(part)) if played is not None else set()
        return {key: value for key, value in own.items() if SYNTHESIZER + key not in moved}

    def of_track(sent: TrackSending) -> dict[str, dict[str, Any]]:
        found = {str(part): {key: value for key, value in constant(part, held_parts[part]).items() if value != PART_SYNTHESIZER[key].default}
                 for part in _parts_sent_to(decided, sent) if part < len(held_parts)}
        return {part: own for part, own in found.items() if own}

    return {"song": constant(None, settings.get("song", {})), "tracks": {name: own for name, sent in decided.tracks.items() if (own := of_track(sent))}}


def _keys_struck(played: HeldSeries, track: int, start: int, end: int, grid: Any) -> list[dict[str, Any]]:
    """Where each key of a GS user drum set a track (its id) struck up to ``end`` was taken from
    (``HeldSeries.key_sources``), at the position that was decided: for each key of each part the last one before
    ``start``, then every other one from there on."""
    before: dict[tuple[Any, ...], dict[str, Any]] = {}
    within: list[dict[str, Any]] = []
    for made in played.key_sources(track):
        if made["tick"] < start:
            before[(made["part"], made["program"], made["struck"], made["key"])] = made
        elif made["tick"] < end:
            within.append(made)
    return [{"position": format_position(made["tick"], grid), **{key: value for key, value in made.items() if key != "tick"}} for made in (*before.values(), *within)]


def _key_lanes(played: HeldSeries, track: int) -> list[dict[str, Any]]:
    """The same for the studio (``_keys_struck``), over the whole song: each key of a user drum set the track (its id)
    struck, as a lane {name, part, points: [tick, what it was taken from]} from its first note on, null before it. Of
    several notes of a lane at one tick it draws the last; the read gives each."""
    lanes: dict[tuple[Any, ...], dict[str, Any]] = {}
    for made in played.key_sources(track):
        kit = next(number for number, program in USER_DRUM_SETS.items() if program == made["program"])
        moved = f" as key {made['key']}" if made["key"] != made["struck"] else ""
        lane = lanes.setdefault((made["part"], made["program"], made["struck"], made["key"]),
                                {"name": f"user drum set {kit} key {made['struck']}{moved}", "part": made["part"], "points": [[0, None]]})
        sound = made["sound"]
        file = f" of {sound['soundfont']}" if sound and "soundfont" in sound else ""
        taken = "no kit" if sound is None else f"{sound['name']} key {made['source_key']}{file}{'' if made['zones'] else ', no zone for this note'}"
        if lane["points"][-1][0] == made["tick"]:
            lane["points"].pop()
        lane["points"].append([made["tick"], taken])
    return list(lanes.values())


_UNSAID = object()


def heard_bars(state: dict[str, Any], bars: Any) -> dict[str, Any]:
    """The song bars ``bars`` ("9" or "9-12", as a performed read takes them; None: the whole song) as the common audio
    output plays them: the first and last bar, and the time map's seconds where the first starts and the last ends,
    exact (a read shows them rounded). A song with no bars has none to play (NO_STRUCTURE)."""
    layout = song_layout(state)
    if bars is None:
        require(layout.total_bars > 0, "NO_STRUCTURE", "The song has no bars yet", where="song", hint="Nothing was made. set_structure writes the song's sections.")
        first, last = 1, layout.total_bars
    else:
        first, last = bar_range(bars, layout.total_bars)
    times = time_map(state, layout)
    return {"from_bar": first, "to_bar": last,
            "start": times.seconds(layout.bars[shifted(first, 1, 0)].start), "end": times.seconds(layout.bars[shifted(last, 1, 0)].end)}


def section_view(state: dict[str, Any], section: str) -> dict[str, Any]:
    """A section as it is written, each setting it has, with the song bar it starts at while the song plays it, and its
    clips in brief."""
    layout = song_layout(state)
    section = layout.section(section, where="section", retained=True)
    data = state["structure"]["sections"][section]
    here = layout.by_name.get(section)
    clips = {}
    for track_name, _ in ordered_tracks(state):
        entry = state["clips"].get(track_name, {}).get(section)
        if entry and here:
            clips[track_name] = {
                "kind": entry["clip"].get("kind"),
                "author": entry["author"],
                "revision": entry["revision"],
                **clip_brief(state, layout, track_name, entry["clip"]),
            }
    return {
        "section": section,
        **({"start_bar": here.start_bar} if here else {"set_aside": True}),
        **data,
        "chords": data.get("chords"),
        "clips": clips,
    }


def clip_brief(state: dict[str, Any], layout: Layout, track_name: str, clip: dict[str, Any]) -> dict[str, Any]:
    """What a written clip holds: how many notes, their range (drum numbers on a drum track), how many carry a note
    lyric, and the automation by name."""
    compiled = layout.compile_clip(clip, where=clip_label(track_name, clip["section"]))
    drums = is_drums(state, state["tracks"][track_name]["instrument"])
    name = str if drums else pitch_name
    pitches = [note.pitch for note in compiled.notes]
    return {
        "notes": len(compiled.notes),
        "range": f"{name(min(pitches))}-{name(max(pitches))}" if pitches else None,
        "note_lyrics": sum(1 for note in compiled.notes if note.lyric is not None),
        "automation": curve_names(layout, clip["section"], compiled, drums=drums),
    }


def curve_names(layout: Layout, section: str, compiled: Compiled, *, drums: bool) -> list[str]:
    """Which automation a compiled clip plays, by the names the studio shows, in the order the clip lists its curves:
    those that send something where the section plays (``Standing.plays``). One that names a port or a channel says it:
    "bend (channel 2)"."""
    return [curve_name(curve.kind, curve.number, drums=drums) + named_route(curve.route)
            for here in layout.standing({section: compiled}, drums=drums) for curve in compiled.curves if here.plays(curve)]


def clip_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    """The clip exactly as it was written: the thing to edit and send back to rewrite it, with what it keeps but does not
    play, which a rewrite leaves as it is. A section taken out of the song keeps its clips, and they can be read too."""
    layout = song_layout(state)
    track, held = track_of(state, track)
    require_kind(track, held, vocal=False, doing="plays clips")
    section = layout.section(section, where="section", retained=True)
    entry = state["clips"].get(track, {}).get(section)
    if entry is None:
        return {"track": track, "section": section, "clip": None, "hint": f"{track} has no clip in {section} yet."}
    clip_key = _clip_holder(held, state["structure"]["sections"][section]["id"])
    off = [item.what for item in not_played_items(state, layout) if item.key[:3] == clip_key]
    return {"track": track, "section": section, "clip": entry["clip"], "author": entry["author"], "revision": entry["revision"], **({"not_played": _joined(off)} if off else {})}


def notes_view(state: dict[str, Any], section: str, track: str) -> dict[str, Any]:
    layout = song_layout(state)
    section = layout.section(section, where="section")
    track, held = track_of(state, track)
    require_kind(track, held, vocal=False, doing="plays clips")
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
        "automation": curve_names(layout, section, compiled, drums=drums) if compiled else [],
    }
