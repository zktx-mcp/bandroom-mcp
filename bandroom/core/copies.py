"""Copying a section, whole or a range of its bars, to a new one of its own.

A copy (``copy_of``) takes the section as it was before the call: its form, tempo and key marks and chords, what the song
places there, and of the tracks (``copy_tracks``: every one with something there where none is named) their clips, what
they place there, and what a vocal track sings there. From then on the two share nothing. A note belongs to the bars it
starts in and keeps its whole length. A curve's or a tempo's move that an edge of the range cuts keeps its own shape inside
(``dsl.automation.cut_moves``, ``export.tempo.tempo_between``); a value set before the range is no part of it. What stays
where it is: a track's end, tags, and the audio of vocal tracks.

A vocal track has no clips: its words are fitted to the notes of its guide. A copy of what it sings puts the copied words
into its text where the copy is sung, with their marks and their expression, and fits the whole text to the melody as the
change leaves it, so the words outside the copy stay on their notes. Which note of the copy is which of the section copied
is one fact (``_Notes``): the syllables and the expression both follow it, wherever the rest of the change puts the note.
A syllable belongs to the copy that holds the note it starts on; the copies of one call that play one after another carry
on what one of them starts. A fit holds only notes that play, so where the change leaves a copied word without one of its
notes, or its words cannot be put in, the copy is refused, naming the vocal track; ``copy_tracks`` leaves one out. A note
copied without the start of its syllable is sung by nothing, and the answer tells it. A vocal track with nothing in the
bars copied is not written, whoever names it: its fit then stands or falls by its melody, as after any other change. Where
its fit is out of date, what it has there is not known, which is not nothing (``_sings_there``).
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

from bandroom.core.expression import note_key
from bandroom.core.inputs import require_owner, track_of
from bandroom.core.layout import (
    SECTION_MARKS, Layout, Section, address_tick, clip_label, packed_address, section_grid, signature_schedule, song_layout, written_of,
)
from bandroom.core.lyrics import CURRENT, FIRST_NOTE, STALE, Fitted, fitted, melody_identity, pieces
from bandroom.core.placed import PlacedNote, placed_notes
from bandroom.core.signature import positioned_lists
from bandroom.core.state import TRACK_END, expression_key, hold, is_drums, is_vocal, ordered_tracks, track_names_by_id
from bandroom.dsl.automation import Curve, curve_shape, cut_moves, written_cut
from bandroom.dsl.clip_fields import CURVES, FINE, clip_curves, point_at, point_position
from bandroom.dsl.compile import clip_positions
from bandroom.dsl.compile_notes import Place
from bandroom.dsl.parse import Grid, chord_bars, chord_text, format_position, parse_duration, parse_pitch, parse_position, position_numbers, position_ticks
from bandroom.errors import BandroomError, NotPlayedError, require
from bandroom.export.smf import sending
from bandroom.export.tempo import METRONOME, tempo_before, tempo_between
from bandroom.jsonutil import is_whole

SECTION_START = "1:1:0"


@dataclass(frozen=True)
class Stretch:
    """The bars of a section a copy takes: ``first`` to ``last``, or all that is written of it (``last`` None); in ticks of
    its grid, ``start`` up to ``end``."""

    grid: Grid
    first: int = 1
    last: int | None = None

    @property
    def start(self) -> int:
        return self.grid.bar_start(self.first)

    @property
    def end(self) -> int | None:
        return None if self.last is None else self.grid.bar_end(self.last)

    def has_bar(self, bar: int) -> bool:
        return self.first <= bar and (self.last is None or bar <= self.last)

    def has_tick(self, tick: int) -> bool:
        return self.start <= tick and (self.end is None or tick < self.end)

    def has_position(self, position: str) -> bool:
        """Whether a clip's position is in it: by where it plays, or by its bar where the bar has no such beat."""
        if self.last is None:
            return True
        try:
            return self.has_tick(parse_position(position, self.grid))
        except NotPlayedError:
            return self.has_bar(position_numbers(position)[0])  # type: ignore[index]

    def moved(self, position: str, grid: Grid) -> str:
        """A clip's position in the copy, whose bars are ``grid``: the same place in time, as it was written where that
        still says it (a tick before a beat counts back from another beat where the copy has no more bars). One the
        section has no place for keeps its beat and tick."""
        bar, beat, tick = position_numbers(position)  # type: ignore[misc]
        written = f"{bar - self.first + 1}:{beat}:{tick}"
        try:
            at = parse_position(position, self.grid) - self.start
        except NotPlayedError:
            return written
        try:
            same = parse_position(written, grid) == at
        except NotPlayedError:
            same = False
        return written if same else format_position(at, grid)

    def moved_entry(self, item: dict[str, Any]) -> dict[str, Any]:
        return {**item, "bar": item["bar"] - self.first + 1}


@dataclass
class Copied:
    """A copy made: the ids of the section copied and of the new one, the bars it takes and its own bars as it is made, the
    vocal tracks taken in, and for each track's clip the copied note each note of the source became, by their indexes."""

    source: str
    id: str
    stretch: Stretch
    grid: Grid
    where: str
    vocals: tuple[str, ...] = ()
    notes: dict[str, dict[int, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class Before:
    """The song as it was before the call, as the copies of one call read it."""

    state: dict[str, Any]
    layout: Layout
    lyrics: dict[str, Fitted]  # by the vocal track's name


def before_copies(state: dict[str, Any]) -> Before:
    vocals = any(is_vocal(track) for track in state["tracks"].values())
    return Before(state, song_layout(state), {found.name: found for found in fitted(state, sending(state))} if vocals else {})


def stretch_of(before: Before, source: str, given: Any, *, where: str) -> Stretch:
    """The bars ``copy_bars`` names; the whole section when it is left out."""
    grid = before.layout.grids[source]
    if given is None:
        return Stretch(grid)
    written = written_of(before.state["structure"]["sections"][source])
    require(isinstance(given, list) and len(given) == 2 and is_whole(given[0], 1, written) and is_whole(given[1], given[0], written), "BAD_SECTION",
            f"copy_bars must be [first bar, last bar] of {source!r}, within its {written} written bars, got {given!r}", where=where,
            hint="For example [5, 8]. Leave copy_bars out to copy the whole section.")
    return Stretch(grid, *given)


def copy_section(before: Before, state: dict[str, Any], author: str, revision: int, *, source: str, name: str, id_: str, stretch: Stretch, tracks: Any, where: str) -> Copied:
    """Put into ``state`` a new section ``name`` holding the bars ``stretch`` of the section ``source`` (its name before
    the call), with what the chosen tracks have there, but the words of the vocal tracks (``sing``). A chosen track with
    something there that ``author`` may not write refuses the copy."""
    section = before.state["structure"]["sections"][source]
    chosen = _chosen(before, tracks, where=f"{where}.copy_tracks")
    form = _form(before, source, section, stretch)
    grid = section_grid(form)
    copied = Copied(section["id"], id_, stretch, grid, where)
    state["structure"]["sections"][name] = {**form, "id": id_}
    placed = {(owner, field_name): [{**stretch.moved_entry(item), "section": id_} for item in entries if item["section"] == section["id"] and stretch.has_bar(item["bar"])]
              for owner, field_name, entries in positioned_lists(before.state) if field_name != TRACK_END}
    vocals = []
    for track_name, track in ordered_tracks(before.state):
        if chosen is not None and track_name not in chosen:
            continue
        lists = {field_name: entries for (owner, field_name), entries in placed.items() if owner == track_name and entries}
        clip = None
        if is_vocal(track):
            holds = _sings_there(before, track_name, section["id"], stretch)
        else:
            entry = before.state["clips"].get(track_name, {}).get(source)
            clip, copied.notes[track_name] = _clip(before.layout, entry["clip"], stretch, name, grid, where=clip_label(track_name, source)) if entry else (None, {})
            holds = clip is not None or bool(lists)
        if holds:
            _require_writable(author, track_name, track, where=where)
        if is_vocal(track):
            if holds:
                vocals.append(track_name)
            continue
        if clip is not None:
            state["clips"].setdefault(track_name, {})[name] = {"clip": clip, "author": author, "revision": revision}
        for field_name, entries in lists.items():
            state["tracks"][track_name][field_name] = [*state["tracks"][track_name].get(field_name, []), *entries]
    for (owner, field_name), entries in placed.items():
        if owner is None and entries:
            state["song"][field_name] = [*state["song"].get(field_name, []), *entries]
    for vocal in vocals:
        _require_sung(before, vocal, copied, section["id"], chosen)
    copied.vocals = tuple(vocals)
    return copied


def _chosen(before: Before, given: Any, *, where: str) -> set[str] | None:
    """The tracks ``copy_tracks`` names; None when it is left out."""
    if given is None:
        return None
    require(isinstance(given, list) and all(isinstance(name, str) for name in given), "BAD_SECTION", "copy_tracks must be a list of track names", where=where,
            hint="Leave it out to copy every track that has something in those bars; [] copies none.")
    return {track_of(before.state, name, where=f"{where}[{i}]")[0] for i, name in enumerate(given)}


def _require_writable(author: str, name: str, track: dict[str, Any], *, where: str) -> None:
    try:
        require_owner(author, name, track, person_may=True)
    except BandroomError as exc:
        raise BandroomError(exc.code, f"{exc.message}, and the copy would write in it", where=f"{where}.copy_tracks",
                            hint=f"Nothing was written. copy_tracks names the tracks to copy, so it can leave {name} out. {exc.hint}") from exc


def _form(before: Before, source: str, section: dict[str, Any], stretch: Stretch) -> dict[str, Any]:
    """What the structure keeps of the bars copied: the time signature its first bar is in, and the changes, marks and
    chords written on them."""
    if stretch.last is None:
        return deepcopy({key: value for key, value in section.items() if key != "id"})
    first, last, grid = stretch.first, stretch.last, stretch.grid
    out: dict[str, Any] = {"bars": last - first + 1, "time_sig": str(grid.time_sig(first))}
    out.update({key: section[key] for key in ("transpose", "marker") if key in section})
    hold(out, "partial_bars", [[bar - first + 1, length] for bar, length in section.get("partial_bars", []) if first <= bar <= last])
    if (stop := section.get("file_stop")) and first <= stop[0] <= last:
        out["file_stop"] = [stop[0] - first + 1, stop[1]]
    changes = section.get("time_sig_changes", [])
    # what the bars say of the metronome click: the first one's is the new section's own, so a later change that left
    # out what only that one said says it itself
    own = section.get("metronome", {})
    in_effect = signature_schedule(section)
    said = next((change.get("metronome", {}) for change in changes if change["bar"] == max(bar for bar in in_effect if bar <= first)), {})
    default = {**METRONOME, **before.state["song"].get("metronome", {}), **own}
    hold(out, "metronome", {**own, **said})
    later = [deepcopy(stretch.moved_entry(change)) for change in changes if first < change["bar"] <= last]
    for change in later:
        hold(change, "metronome", {**{key: default[key] for key in said}, **change.get("metronome", {})})
    hold(out, "time_sig_changes", later)
    chart = chord_bars(section.get("chords"))[first - 1 : last]
    hold(out, "chords", chord_text(chart) if any(chart) else "")
    if first == 1 and "key" in section:
        out["key"] = section["key"]
    new = section_grid(out)
    bpm, marks = tempo_between(Section(section["id"], source, (), section, grid), tempo_before(before.state, before.layout, source), stretch.start, stretch.end)  # type: ignore[arg-type]
    if bpm is not None:
        out["bpm"] = bpm
    tempo = [{**packed_address(position_numbers(format_position(tick, new))), **mark} for tick, mark in marks]  # type: ignore[arg-type]
    kept = {mark_list: [stretch.moved_entry(mark) for mark in section.get(mark_list, []) if stretch.has_bar(mark["bar"])
                        and (mark_list != "tempo_map" or address_tick(grid, mark["bar"], mark) is None)] for mark_list in SECTION_MARKS}
    hold(out, "tempo_map", [*tempo, *kept["tempo_map"]])
    hold(out, "key_changes", kept["key_changes"])
    return out


def points_between(source: dict[str, Any], compiled: Curve | None, start: int, end: int, *, inside: Callable[[str], bool], moved: Callable[[str], str], opens: str) -> list[Any]:
    """The written points of a curve (``source``; ``compiled``: what it makes, None where none of it has a place) that a
    stretch of its section's ticks, ``start`` up to ``end``, holds, where a copy of the stretch has them: those at the
    positions ``inside`` it, each at the position ``moved`` gives, and of a move an edge cuts the part inside
    (``cut_moves``), one under way at ``start`` from the position ``opens``."""
    entering, leaving = cut_moves(compiled, start, end) if compiled is not None else (None, {})
    shape = curve_shape(source)
    points = [written_cut(entering, opens, shape)] if entering is not None else []
    for n, point in enumerate(source["points"]):
        if inside(point_position(point)):
            at = moved(point_position(point))
            points.append(written_cut(leaving[n], at, shape) if n in leaving else point_at(point, at))
    return points


def _clip(layout: Layout, clip: dict[str, Any], stretch: Stretch, name: str, grid: Grid, *, where: str) -> tuple[dict[str, Any] | None, dict[int, int]]:
    """A clip's notes and automation in the bars copied, as a clip of the section ``name``, whose bars are ``grid``, with
    the copied note each note became; no clip where there is nothing."""
    notes = [(n, note) for n, note in enumerate(clip["notes"]) if stretch.has_position(note["position"])]
    out = {**clip, "section": name, "notes": [{**note, "position": stretch.moved(note["position"], grid)} for _, note in notes]}
    if stretch.last is not None:
        curves = {curve.place: curve for curve in layout.compile_clip(clip, where=where).curves}
        for field_name in CURVES:
            if clip.get(field_name) is None:
                continue
            kept = []
            for i, source in clip_curves(clip, field_name):
                compiled = curves.get(Place(field_name, i))
                points = points_between(source, compiled, stretch.start, stretch.end, inside=stretch.has_position,  # type: ignore[arg-type]
                                        moved=lambda position: stretch.moved(position, grid), opens=SECTION_START)
                if points:  # what made the whole curve fine may be outside the bars copied
                    kept.append({**source, "points": points, **({FINE: True} if compiled is not None and compiled.fine else {})})
            if kept:
                out[field_name] = kept
            else:
                out.pop(field_name)
    return (deepcopy(out) if clip_positions(out) else None), {n: at for at, (n, _) in enumerate(notes)}


# --- what vocal tracks sing ------------------------------------------------------------------------------------------


def _expression_there(before: Before, vocal: str, section: str, stretch: Stretch) -> list[dict[str, Any]]:
    """The expression a vocal track holds for notes that start in those bars, sung now or not."""
    return [entry for entry in before.state["tracks"][vocal].get("expression", []) if entry["note"][1] == section and stretch.has_tick(expression_key(entry)[2])]


def _there(note: PlacedNote, section: str, stretch: Stretch) -> bool:
    return note.section.id == section and stretch.has_tick(note.note.start)


def _notes_written(state: dict[str, Any], track: str, section: str) -> list[dict[str, Any]]:
    """The notes written in a track's clip of a section, whether they play now or not."""
    entry = state["clips"].get(track, {}).get(section)
    return entry["clip"]["notes"] if entry else []


def _sings_there(before: Before, vocal: str, section: str, stretch: Stretch) -> bool:
    """Whether a vocal track has something of its own in those bars: expression, or a note its words are sung on. A fit
    out of date does not say which notes those are, so it may have any note written for its guide there, one that does not
    play now too (its section may be out of the order), or, with the guide gone, any place at all; a fit that gives no
    word a note has none."""
    lyrics = before.lyrics[vocal]
    if _expression_there(before, vocal, section, stretch):
        return True
    if lyrics.state != STALE:
        return any(_there(note, section, stretch) for syllable in lyrics.syllables for note in syllable.notes)
    if not any(numbers for _, numbers in pieces(lyrics.record)):
        return False
    return lyrics.track is None or any(stretch.has_position(note["position"]) for note in _notes_written(before.state, lyrics.track, before.layout.names[section]))


def _refused(vocal: str, why: str, instead: str, *, where: str) -> BandroomError:
    return BandroomError("BAD_LYRICS", f"The copy cannot take in what {vocal} sings: {why}", where=f"{where}.copy_tracks",
                         hint=f"Nothing was written. {instead}, or leave {vocal} out: copy_tracks names the tracks to copy.")


def _require_sung(before: Before, vocal: str, copied: Copied, section: str, chosen: set[str] | None) -> None:
    """What a vocal track has in the bars copied can go where the copy is sung: its fit is current, and its guide's notes
    are copied too."""
    lyrics = before.lyrics[vocal]
    if lyrics.state == STALE:
        raise _refused(vocal, "its words are fitted to a melody its guide does not play now, so which of them belong to those bars is not known" if lyrics.track is not None else "the track its words are fitted to is gone",
                       "Make its fit current first (write_lyrics, or put back the order it was fitted in: a section left out of it plays no notes to sing)", where=copied.where)
    if lyrics.state == CURRENT and chosen is not None and lyrics.track not in chosen and any(_there(note, section, copied.stretch) for s in lyrics.syllables for note in s.notes):
        raise _refused(vocal, f"it sings the notes of {lyrics.track}, which the copy leaves out", f"Name {lyrics.track} in copy_tracks too", where=copied.where)


@dataclass(frozen=True)
class _Piece:
    """A piece of the text a copy makes: the text, the notes that sing it (their numbers in the new melody), where it was
    in the text before (None: a separator put between words), and the stretch of copied words it belongs to, by its number
    (None: the text as it was)."""

    text: str
    numbers: tuple[int, ...]
    was: int | None = None
    words: int | None = None


def sing(before: Before, state: dict[str, Any], made: list[Copied], taken_out: dict[tuple[str, str], set[Place]]) -> list[str]:
    """Write into ``state``, as the whole change leaves it, what its copies hold of the vocal tracks they take in.
    ``taken_out``: the notes and points the change took out of each clip (by track and section). Gives a line for each
    vocal track with copied notes that are not sung."""
    told = []
    layout = song_layout(state)
    notes = _Notes(before, state, layout, taken_out)
    for vocal, lyrics in before.lyrics.items():
        copies = [copied for copied in made if vocal in copied.vocals]
        if not copies:
            continue
        record = state["tracks"][vocal]
        if lyrics.state == CURRENT:
            guide = notes.names[record["fit"]["track"]]
            placed = placed_notes(layout, layout.compile_track(guide, state["clips"].get(guide, {})), drums=is_drums(state, state["tracks"][guide]["instrument"]))
            if unsung := _Song(layout, vocal, lyrics, guide, placed, notes).write(record, copies):
                more = f"; and {len(unsung) - TOLD} more" if len(unsung) > TOLD else ""
                told.append(f"{vocal} does not sing all that was copied: {'; '.join(unsung[:TOLD])}{more}. The notes and their expression are there; write_lyrics fits words to them.")
        added = [entry for copied in copies for entry in notes.expression(vocal, copied)]
        hold(record, "expression", sorted([*record.get("expression", []), *added], key=expression_key))
    return told


TOLD = 3  # how many of a vocal track's unsung notes the line of ``sing`` names


_InSection = tuple[int, int, int]  # what expression names a note of a section by (``expression.note_key``): its tick, and its pitch and length as written


def _in_section(note: dict[str, Any], grid: Grid) -> _InSection:
    return position_ticks(note["position"], grid), parse_pitch(note["pitch"]), parse_duration(note["duration"])


class _Notes:
    """Which note of a copy each note of the section copied is, once the whole change is made: a copy keeps its notes in
    order (``Copied.notes``), a new time signature may move them or have some taken out (``taken_out``)."""

    def __init__(self, before: Before, state: dict[str, Any], layout: Layout, taken_out: dict[tuple[str, str], set[Place]]) -> None:
        self.before, self.state, self.layout, self.taken_out = before, state, layout, taken_out
        self.names = track_names_by_id(state)

    def index(self, track: str, section: str, index: int | None) -> int | None:
        """A note's index in its clip now, by the one it had before the change took notes out of the clip; None for one
        taken out."""
        gone = [place.index for place in self.taken_out.get((track, self.layout.names[section]), ()) if place.field == "notes"]
        return None if index is None or index in gone else index - sum(one < index for one in gone)  # type: ignore[operator]

    def _pairs(self, track: str | None, copied: Copied) -> list[tuple[int, _InSection, _InSection]]:
        """Each note of a track's clip that a copy has: its index in the section copied, and what expression names it by
        there and in the copy."""
        if track not in copied.notes:
            return []
        name = self.layout.names[copied.id]
        was, now = _notes_written(self.before.state, track, self.before.layout.names[copied.source]), _notes_written(self.state, track, name)
        return [(n, _in_section(was[n], copied.stretch.grid), _in_section(now[at], self.layout.grids[name]))
                for n, made in copied.notes[track].items() if (at := self.index(track, copied.id, made)) is not None]

    def expression(self, vocal: str, copied: Copied) -> list[dict[str, Any]]:
        """The expression a vocal track holds in the bars copied, written for the copy: each entry for the note its own note
        became. One kept for a note the copy does not have is kept where such a note would be. Never for another note:
        where the change brings two together, so that one would take what is the other's, the copy is refused."""
        lyrics = self.before.lyrics[vocal]
        # of notes alike in all that names them, the one that is sung
        sung = {note_key(lyrics.record["fit"]["track"], note): note.note.index for syllable in lyrics.syllables for note in syllable.notes}
        stretch, grid = copied.stretch, self.layout.grids[self.layout.names[copied.id]]
        out = []
        whose: dict[tuple[int, _InSection], _InSection] = {}  # the note each entry of the copy was written for
        for entry in _expression_there(self.before, vocal, copied.source, stretch):
            key = expression_key(entry)
            guide, _, *place = key
            own = tuple(place)
            pairs = self._pairs(self.names.get(guide), copied)
            now = next((there for n, here, there in pairs if here == own and n == sung.get(key, n)), None)
            if now is None:
                now = (position_ticks(stretch.moved(format_position(own[0], stretch.grid), copied.grid), grid), *own[1:])
            if any(here != own for _, here, there in pairs if there == now) or whose.setdefault((guide, now), own) != own:
                raise _refused(vocal, "expression written for one note would fall on another", CHANGE_AFTER, where=copied.where)
            out.append({**deepcopy(entry), "note": [guide, copied.id, *now]})
        return out


# What to do where a change made with the copy, not the copy, is what leaves something without its note.
CHANGE_AFTER = ("Copy those bars as they are, with the sections a word goes on through one after the other, and make the other changes to the copy "
                "(bars, time_sig, transpose) in a call after it")


class _Song:
    """A vocal track's words on the melody its guide has after the change (``placed``)."""

    def __init__(self, layout: Layout, vocal: str, lyrics: Fitted, guide: str, placed: list[PlacedNote], notes: _Notes) -> None:
        self.layout, self.vocal, self.lyrics, self.guide, self.placed, self.notes = layout, vocal, lyrics, guide, placed, notes
        self._numbers = {(note.section.id, note.note.index): number for number, note in enumerate(placed, FIRST_NOTE)}

    def _number(self, section: str, index: int | None) -> int | None:
        """The number a note has now, by its index in its clip before what the change took out of it; None for one that
        does not play."""
        return self._numbers.get((section, self.notes.index(self.guide, section, index)))  # type: ignore[arg-type]

    def _start(self, number: int) -> int:
        return self.placed[number - FIRST_NOTE].start

    def _starts(self, pieces: list[_Piece]) -> list[int]:
        """Where each note that sings the pieces starts, in their order."""
        return [self._start(number) for piece in pieces for number in piece.numbers]

    def write(self, record: dict[str, Any], copies: list[Copied]) -> list[str]:
        """Put the words the copies take into the vocal track's text, fitted to the melody. Gives the copied notes that are
        not sung (``sung_in``)."""
        where = copies[0].where
        lost = _refused(self.vocal, "words outside it would lose their notes or their order", "Make the copy in a call of its own, or fit its words again afterwards (write_lyrics)", where=where)
        pieces, at = [], 0
        for syllable in self.lyrics.syllables:
            numbers = [self._number(note.section.id, note.note.index) for note in syllable.notes]
            if None in numbers:
                raise lost
            pieces.append(_Piece(syllable.text, tuple(numbers), at))  # type: ignore[arg-type]
            at += len(syllable.text)
        copies = sorted(copies, key=lambda copied: self.layout.by_id[copied.id].start_tick)
        taken, unsung = self.sung_in(copies, self._starts(pieces))
        pieces = self._with_words(pieces, copies, taken)
        starts = self._starts(pieces)
        if any(second <= first for first, second in zip(starts, starts[1:])):
            raise lost
        marks = self._marks(pieces, where)
        text, syllables = "", []
        for piece in pieces:
            text += piece.text
            syllables.append([len(text), list(piece.numbers)])
        record["text"] = text
        hold(record, "marks", marks)
        record["fit"] = {"track": record["fit"]["track"], "melody": melody_identity(record["fit"]["track"], self.placed), "syllables": syllables}
        return unsung

    def sung_in(self, copies: list[Copied], others: list[int]) -> tuple[list[dict[int, list[int]]], list[str]]:
        """For each of the copies, in the order they play, the syllables that start on a note it holds, by their index in
        the fit, each with the numbers of the notes that sing it. A later note of a syllable, in the same copy or a following
        one, holds it on while nothing else is sung between (``others``: where the notes of the words outside the copies
        start). Second, the copied notes that are not sung: those that hold on a syllable whose first note the call does not
        copy. A syllable whose first note it does copy keeps every note copied with it, or the copy is refused."""
        taken: list[dict[int, list[int]]] = [{} for _ in copies]
        kept: set[tuple[int, int]] = set()  # the notes sung in some copy, by the syllable and which of its notes it is
        loose: list[tuple[int, int, Section, int | None]] = []  # the copied ones that are not where they were found, with the number of one that plays
        singing: tuple[int, int, list[int]] | None = None  # the syllable sung last, which of its notes was the last, and the numbers of all of them
        for copied, starting in zip(copies, taken):
            section = self.layout.by_id[copied.id]
            for k, syllable in enumerate(self.lyrics.syllables):
                for j, note in enumerate(syllable.notes):
                    if not _there(note, copied.source, copied.stretch):
                        continue
                    number = self._number(copied.id, copied.notes[self.guide].get(note.note.index))
                    if number is not None and j == 0:
                        starting[k] = [number]
                        singing = (k, 0, starting[k])
                    elif number is not None and singing is not None and singing[0] == k and singing[1] < j and not any(
                            self._start(singing[2][-1]) < other < self._start(number) for other in others):
                        singing[2].append(number)
                        singing = (k, j, singing[2])
                    else:
                        loose.append((k, j, section, number))
                        continue
                    kept.add((k, j))
        unsung = []
        for k, j, section, number in loose:
            if j == 0 or (k, 0) in kept and (number is None or (k, j) not in kept):
                raise _refused(self.vocal, f"{self.lyrics.syllables[k].text.strip()!r} would lose a note it is sung on in {section.name}", CHANGE_AFTER, where=copies[0].where)
            if number is not None:
                unsung.append(f"the note at {format_position(self._start(number) - section.start_tick, section.grid)} of {section.name}, which holds on a syllable that starts elsewhere")
        return taken, unsung

    def _with_words(self, pieces: list[_Piece], copies: list[Copied], taken: list[dict[int, list[int]]]) -> list[_Piece]:
        """The text as it was (``pieces``, one for each syllable) with the words of the copies: each copy's syllables, and
        the pieces no one sings between them, before the words sung after the copy starts. Copies that go on in the text
        where the one before them stopped, at one place, are one stretch of words, as they were."""
        stretches: list[tuple[int, list[_Piece]]] = []  # the piece each goes before, by its index, and its words
        last = 0  # the last syllable taken
        for copied, sung in zip(copies, taken):
            if not sung:
                continue
            start = self.layout.by_id[copied.id].start_tick
            place = next((n for n, piece in enumerate(pieces) if piece.numbers and self._starts([piece])[0] >= start), len(pieces))
            first = min(sung)
            if stretches and stretches[-1][0] == place and last < first and not any(piece.numbers for piece in pieces[last + 1 : first]):
                first = last + 1
            else:
                stretches.append((place, []))
            last = max(sung)
            stretches[-1][1].extend(replace(pieces[k], numbers=tuple(sung.get(k, ())), words=len(stretches)) for k in range(first, last + 1))
        out: list[_Piece] = []
        at = 0
        for place, words in [*stretches, (len(pieces), [])]:
            for part in (pieces[at:place], words):
                if part:
                    out += [*_between(out[-1].text if out else "", part[0].text), *part]
            at = place
        return out

    def _marks(self, pieces: list[_Piece], where: str) -> list[dict[str, Any]]:
        """The marks of the text on its new pieces: a language on every part of its words, a hint only on all of them."""
        out: list[dict[str, Any]] = []
        for mark in self.lyrics.record.get("marks", []):
            parts: dict[int | None, list[list[int]]] = {}
            at = 0
            for piece in pieces:
                if piece.was is not None:
                    first, last = max(mark["from"], piece.was), min(mark["to"], piece.was + len(piece.text))
                    if first < last:
                        spans = parts.setdefault(piece.words, [])
                        span = [at + first - piece.was, at + last - piece.was]
                        if spans and spans[-1][1] == span[0]:
                            spans[-1][1] = span[1]
                        else:
                            spans.append(span)
                at += len(piece.text)
            for spans in parts.values():
                if "hint" in mark and (len(spans) > 1 or spans[0][1] - spans[0][0] != mark["to"] - mark["from"]):
                    said = self.lyrics.record["text"][mark["from"] : mark["to"]]
                    raise _refused(self.vocal, f"it would take a part of {said!r}, which its hint says whole", "Copy bars that hold all of that word", where=where)
                out += [{**mark, "from": first, "to": last} for first, last in spans]
        return sorted(out, key=lambda mark: mark["from"])


def _between(before: str, after: str) -> list[_Piece]:
    """What keeps the words on either side apart: a line end no one sings, where the text has no space there itself."""
    if not before or not after or (before[-1].isspace() or after[0].isspace()) and not (before[-1] == "\r" and after[0] == "\n"):
        return []
    return [_Piece(" " if before[-1] == "\r" else "\n", ())]
