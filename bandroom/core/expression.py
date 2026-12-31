"""Expression: how the notes of a vocal track are sung, written for each of them and kept on the track.

A vocal track holds it as ``expression``, apart from its words and settings: writing either keeps it, and
``write_expression`` alone changes it. It is the vocal track's own from when it is written: a change to the guide it
was read from never changes it, and it changes nothing of the guide, its clips and mix.

What it is written for (``note_key``): one note as it is performed, by what stays when the song around it changes: the
guide it is fitted to (the track's id), the section (its id), the note's tick in the section, and its pitch and length as
the clip has them (before the section transposes it or the song's end cuts it). So a section put before it, renamed or
transposed moves none. A vocal sings one note at a time, so a key is of one note it sings or of none. What is written
for a note the vocal does not sing now (it was moved, rewritten or left out of the fit, or the fit follows another guide)
is kept and told (``directed``), never applied to another note, and never keeps the rest from being sung.

What it holds for a note, by the control's name, each in the engine's own unit and range (OpenUtau's):

- lines over the note (``CURVES``): one value for all of it, or points [ticks from the note's start, value], straight
  between them, the first held before it and the last after it. Where a line is cut, as one over a passage is at each
  note's end, the value there is kept unrounded, so each part is the same line still; whole values are made of a line
  once, for the engine (``engine/vocal/Expression.cs``). ``dyn`` is the level and ``bend`` is added to the pitch
  sung; the others change the voice, by the engine's abbreviations. ``colors`` holds one such line for each voice color
  mixed in, by the color's name. Where the song's end cuts the note shorter than it was written for, what is past it stays
  written: the engine is given it with the note as performed, and it asks for nothing there (``core.singing``);
- one value for the note (``LEVELS``): ``accent``, added to ``dyn`` where the engine is given the level, so either is
  changed without the other, and ``tuning``;
- the note's own pitch gestures: ``vibrato`` (``VIBRATO``), and ``glide``: points [ms from the note's start, cents from
  its pitch, shape] that join it to the pitch before (null for the first: the pitch of the note before);
- ``fixed_pitch``: the pitch itself, as cents from the note's own, over stretches of the note, each a line of points:
  from its first point up to its last it stands in place of whatever else moves the pitch, and outside nothing changes.
  A stretch ends before the tick of its last point, where another may begin, so a write over a part of one leaves the
  rest as it was (at the end of a note no other follows on, the engine takes that tick in as well);
- one value for each sound of the word the note begins (``SOUNDS``, ``CHOICES``), and ``sounds``: the values and timing
  (``TIMING``) of single sounds, each by its number in the word and its phoneme, as a render's evidence gives them. The
  engine keeps a word's sounds on the note it begins on, so none is written for a note by itself that goes on with a
  syllable. Which later syllables go on with a word the engine alone knows, as it sings, and which notes go on with one
  the next fit may change: so where one item writes such a value for a note and the one sung before it, the later note
  holds it as ``with_word`` (``WITH_WORD``), its own if a word begins on it and nothing if the word goes on, whose first
  note then says it for all of the word. A value written for a note by itself is the note's own, and where a word goes on
  over it the engine refuses it, naming the note the word begins on (``core.singing``). A note holds a value in one of
  the two places, as it was written last, and null takes it from both; what a write does not name stays where it is.

A value written is kept as written also where it is what the engine does without one: only null takes it away. Whether
the voice takes a control is not checked here: what is known of that is ``core.resources``', and a render is refused by
the engine before it sings when what is written for a note it sings is known not to apply (``core.singing``): never a
value that asks for what the voice does without it, as leaving that out changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from bandroom.core.layout import Layout
from bandroom.core.lyrics import CURRENT, FIRST_NOTE, Fitted, fitted
from bandroom.core.placed import PlacedNote
from bandroom.core.state import expression_key
from bandroom.core.tool_input import refuse_unknown
from bandroom.dsl.parse import Grid, format_position, parse_position, pitch_name, tick_number
from bandroom.errors import BandroomError, require
from bandroom.export.tempo import TimeMap, time_map
from bandroom.jsonutil import is_number, is_whole, json_number, same_value, whole_range

if TYPE_CHECKING:
    from bandroom.export.smf import Sending

# What write_expression takes, and how an item of its ``notes`` names what it is written for.
EXPRESSION_FIELDS = ("track", "melody", "notes", "replace")
NAMING = ("notes", "from", "to", "not_sung")
CLEAR = "clear"  # takes everything written for the named notes away, before what the item writes
ALL = "all"
EACH = "each"  # a line's or a level's own value for each note an item names, in the order they are sung
SOURCE = "from_guide"  # a line or an accent read from the guide (``core.guide_expression``), resolved before the write

Range = tuple[int, int]
# The engine's lines, each with its range: tenths of a decibel for ``dyn``, whose lowest value is silence; cents for
# ``bend`` (its PITD) and ``shfc``.
CURVES: dict[str, Range] = {
    "dyn": (-240, 120), "bend": (-1200, 1200), "tenc": (-100, 100), "brec": (-100, 100), "voic": (0, 100), "genc": (-100, 100),
    "shfc": (-1200, 1200), "velc": (0, 200), "ene": (-100, 100), "pexp": (0, 100), "xsy": (0, 100),
}
COLORS = "colors"
COLOR: Range = (0, 100)  # how much of a color is mixed in
LEVELS: dict[str, Range] = {"accent": (-240, 120), "tuning": (-1200, 1200)}
SOUNDS: dict[str, Range] = {
    "vel": (0, 200), "vol": (0, 200), "atk": (0, 200), "dec": (0, 100), "norm": (0, 100), "mod+": (0, 100), "alt": (0, 16), "shft": (-36, 36),
}
CHOICES: dict[str, type] = {"dir": bool, "clr": str, "clry": str}  # a recording played as it is, or a voice color by its name
# A sound's place: ``offset`` in ticks; how far ahead of it the sound starts and overlaps the one before, and its
# fades, in milliseconds added to the engine's own.
TIMING = ("offset", "preutter", "overlap", "attack_time", "release_time")
# As the engine sings them: of ``vol_link`` it takes the amount alone, so one below nothing is what the same above it is.
VIBRATO: dict[str, Range] = {
    "length": (0, 100), "period": (5, 500), "depth": (5, 200), "in": (0, 100), "out": (0, 100), "shift": (0, 100), "drift": (-100, 100), "vol_link": (0, 100),
}
_VIBRATO_FADE = 10  # the engine's fade in and out where none is given, in percent of the vibrato
GLIDE_SHAPES = ("io", "l", "i", "o", "sp")
FIXED = "fixed_pitch"
FIXED_RANGE: Range = (-8400, 8400)  # the engine's own range is of the pitch it makes: C1 to C8
STEP = 5  # the ticks between two of the engine's readings of a line: one falls in any stretch that lasts as long
SINGLE = "sounds"
PER_SOUND = (*SOUNDS, *CHOICES, SINGLE)
WITH_WORD = "with_word"  # what a note holds of these from a write that named the note sung before it too (the module's rules)
CONTROLS = (*CURVES, COLORS, *LEVELS, "vibrato", "glide", FIXED, *PER_SOUND)

Key = tuple[Any, ...]


def note_key(guide: int, placed: PlacedNote) -> Key:
    """What the expression of a performed note of the track ``guide`` (its id) is kept by (the module's rules)."""
    return (guide, placed.section.id, placed.note.start, placed.written.pitch, placed.written.duration)


def directed(lyrics: Fitted) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """What a vocal track's expression is written for now: what each note it sings is written with, by the note's number
    in the melody, and the entries written for no note it sings now (all of them while its fit is not current)."""
    kept = {expression_key(entry): entry for entry in lyrics.record.get("expression", [])}
    sung: dict[int, dict[str, Any]] = {}
    if kept:
        for syllable in lyrics.syllables:
            for number, placed in zip(syllable.numbers, syllable.notes):
                entry = kept.pop(note_key(lyrics.record["fit"]["track"], placed), None)
                if entry is not None:
                    sung[number] = entry["set"]
    return sung, list(kept.values())


def controls_of(written: Iterable[dict[str, Any]]) -> list[str]:
    """The controls some notes are written with, single sounds' by their own names, in the order of ``CONTROLS``, timing
    last."""
    names: set[str] = set()
    for one in (place for held in written for place in (held, held.get(WITH_WORD, {}))):
        names.update(name for name in one if name != SINGLE)
        names.update(name for sound in one.get(SINGLE, []) for name in sound)
    return [name for name in (*CONTROLS, *TIMING) if name in names]


# --- reads -----------------------------------------------------------------------------------------------------------

NOTE_FORMAT = ["performed note number", "start (bar:beat:tick over the song)",
               f"what is written for it, by control ({WITH_WORD}: written for the note before it as well, and its own only where a word begins on it)"]


def told(lyrics: Fitted, decided: Sending, names: dict[int, str], within: tuple[int, int] | None = None) -> dict[str, Any]:
    """A vocal track's expression as it is written now, whatever its render was sung with: for each note sung, and what
    is kept for notes that are not (``not_sung``: what each note was, with the key that takes it away). ``names``: each
    track's name by its id. ``within``: only the notes sung that start in those song ticks."""
    sung, others = directed(lyrics)
    layout, grid = decided.layout, decided.layout.song_grid
    starts = {number: placed.start for syllable in lyrics.syllables for number, placed in zip(syllable.numbers, syllable.notes)}
    out: dict[str, Any] = {}
    if sung:
        out["format"] = NOTE_FORMAT
        out["notes"] = [[number, format_position(starts[number], grid), sung[number]] for number in sorted(sung)
                        if within is None or within[0] <= starts[number] < within[1]]
    if others:
        out["not_sung"] = [{**_place(entry["note"], layout, names), "set": entry["set"]} for entry in others]
    return out


def _place(key: list[Any], layout: Layout, names: dict[int, str]) -> dict[str, Any]:
    """A key with what it says, for whoever reads it to know the note: its guide by its name now, and its section and
    where in it, null when they are out of the song."""
    guide, section, tick, pitch, length = key
    found = layout.by_id.get(section)
    return {"key": list(key), "guide": names.get(guide), "section": None if found is None else found.name,
            "at": None if found is None else format_position(tick_number(tick), found.grid), "pitch": pitch_name(pitch), "ticks": length}


def standing(lyrics: Fitted, decided: Sending, names: dict[int, str]) -> dict[str, Any]:
    """How many notes sung now are written with expression, and each note some is kept for that is not sung now, in a
    few words, for the answer to a write (``told`` gives them whole); nothing for a track that holds none."""
    sung, others = directed(lyrics)
    out: dict[str, Any] = {"notes": len(sung)} if sung or others else {}
    if others:
        out["not_sung"] = [_words(_place(entry["note"], decided.layout, names)) for entry in others]
    return out


def _words(place: dict[str, Any]) -> str:
    guide = place["guide"] or "a track that is gone"
    if place["section"] is None:
        return f"{place['pitch']} of {guide}, in a section out of the song"
    return f"{place['pitch']} at {place['at']} of {place['section']}, {guide}"


# --- writing ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SungNotes:
    """The notes a vocal track sings now, as a write names them: its name and its guide's id, how many notes that plays,
    each note sung by its number, the note a held one's sounds belong to (``leads``: of a note that goes on from the one
    before it in its syllable), and the song's bars and time."""

    name: str
    guide: int
    count: int
    notes: dict[int, PlacedNote]
    leads: dict[int, int]
    grid: Grid
    times: TimeMap

    def start(self, number: int) -> int:
        return self.notes[number].start

    def end(self, number: int) -> int:
        return self.notes[number].end

    def after_another(self, numbers: list[int]) -> set[int]:
        """Those of some notes that are sung straight after another of them, or after the notes held on from it."""
        order, among = sorted(self.notes, key=self.start), set(numbers)
        return {number for before, number in zip(order, order[1:]) if number in among and self.leads.get(before, before) in among}


def sung_notes(state: dict[str, Any], decided: Sending, name: str, melody: Any) -> SungNotes:
    """The notes the vocal track ``name`` sings, on the melody the caller read (it must still be its guide's, and the
    track's fit current)."""
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    if lyrics.state != CURRENT or lyrics.track is None:
        raise BandroomError("BAD_EXPRESSION", f"The lyrics of {name} are not fitted to their guide's melody as it is now", where="track",
                            hint="Nothing was written. Expression is written for the notes a vocal track sings (write_lyrics writes the fit); what it holds already stays.")
    require(melody == lyrics.record["fit"]["melody"], "BAD_EXPRESSION", f"The melody {name} is fitted to is not the one given", where="melody",
            hint=f"Nothing was written. Read get_state(detail='melody', track='{lyrics.track}') again: its melody and note numbers are the ones to write with.")
    notes: dict[int, PlacedNote] = {}
    leads: dict[int, int] = {}
    for syllable in lyrics.syllables:
        lead, before = 0, None
        for number, placed in zip(syllable.numbers, syllable.notes):
            if before is not None and placed.start <= before.end:
                leads[number] = lead
            else:  # its first note, or one after a rest: the syllable is said there again
                lead = number
            notes[number] = before = placed
    return SungNotes(name, lyrics.record["fit"]["track"], len(decided.tracks[lyrics.track].placed), notes, leads,
                     decided.layout.song_grid, time_map(state, decided.layout))


_ITEM_HINT = 'For example {"from": 5, "to": 12, "dyn": [["9:1:0", -80], ["10:3:0", 0]]} or {"notes": [7], "vibrato": {"length": 60}}.'


def items_of(p: dict[str, Any]) -> list[dict[str, Any]]:
    """The items a write gives, each an object."""
    items = p.get("notes")
    if items is None:
        return []
    require(isinstance(items, list), "BAD_EXPRESSION", "'notes' must be a list", where="notes", hint=_ITEM_HINT)
    for i, item in enumerate(items):
        require(isinstance(item, dict), "BAD_EXPRESSION", "Each item of 'notes' must be an object", where=f"notes[{i}]", hint=_ITEM_HINT)
    return items


def named(item: dict[str, Any], sings: SungNotes, *, where: str) -> tuple[list[int], bool]:
    """The numbers of the notes an item names, in the order they are sung, and whether a line it writes goes over them
    as one (``from``-``to``) rather than over each (``notes``)."""
    ranged = "from" in item or "to" in item
    require(("notes" in item) != ranged, "BAD_EXPRESSION", "An item names its notes by 'notes', or by 'from' and 'to'", where=where, hint=_ITEM_HINT)
    if ranged:
        first, last = item.get("from"), item.get("to")
        require(is_whole(first, FIRST_NOTE, sings.count) and is_whole(last, first, sings.count), "BAD_EXPRESSION",
                f"'from' and 'to' must be note numbers in order, {FIRST_NOTE}-{sings.count}, got {first!r} and {last!r}", where=where)
        found = [number for number in sings.notes if first <= number <= last]
        require(found != [], "BAD_EXPRESSION", f"{sings.name} sings none of the notes {first}-{last}", where=where)
        return sorted(found, key=sings.start), True
    given = [item["notes"]] if is_whole(item["notes"]) else item["notes"]
    require(isinstance(given, list) and given != [], "BAD_EXPRESSION", "'notes' must be note numbers", where=f"{where}.notes", hint=_ITEM_HINT)
    for number in given:
        require(is_whole(number) and number in sings.notes, "BAD_EXPRESSION", f"{sings.name} sings no note {number!r}", where=f"{where}.notes",
                hint="The melody read numbers the guide's notes, and its 'sung' says which of them the vocal track sings.")
    return sorted(set(given), key=sings.start), False


def written(state: dict[str, Any], decided: Sending, name: str, p: dict[str, Any]) -> dict[str, Any]:
    """What a write of the vocal track ``name``'s expression records: each note it changes, with all that is written for
    it from now on. A write changes the controls it gives on the notes it names and nothing else, its items taken in
    order; ``replace`` starts from nothing, what is kept for notes not sung included."""
    replace = p.get("replace")
    require(replace is None or isinstance(replace, bool), "BAD_EXPRESSION", "'replace' must be true or false", where="replace")
    items = items_of(p)
    require(items != [] or replace is True, "BAD_EXPRESSION", "Nothing is written: give 'notes', or replace=true to take the whole expression away", where="notes", hint=_ITEM_HINT)
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    before = {} if replace else {expression_key(entry): entry["set"] for entry in lyrics.record.get("expression", [])}
    after = {key: dict(held) for key, held in before.items()}
    not_sung = {expression_key(entry) for entry in directed(lyrics)[1]} & before.keys()
    sings: SungNotes | None = None
    for i, item in enumerate(items):
        where = f"notes[{i}]"
        refuse_unknown(item, (*NAMING, CLEAR, *CONTROLS), "BAD_EXPRESSION", "expression fields", where=where, takes=f"; an item names its notes and takes {', '.join(CONTROLS)}")
        clear = item.get(CLEAR) is True
        require(clear or item.get(CLEAR) is None, "BAD_EXPRESSION", "'clear' is true or left out", where=f"{where}.{CLEAR}")
        given = {control: item[control] for control in CONTROLS if control in item}
        require(clear or given != {}, "BAD_EXPRESSION", "An item writes one control or more, or clears its notes", where=where, hint=_ITEM_HINT)
        if "not_sung" in item:
            for key in _kept_keys(item, given, not_sung, where=where):
                if clear:
                    after[key] = {}
                for control in given:
                    _hold(after[key], control, None)
            continue
        sings = sings or sung_notes(state, decided, name, p.get("melody"))
        numbers, together = named(item, sings, where=where)
        keys = [note_key(sings.guide, sings.notes[number]) for number in numbers]
        after_another = sings.after_another(numbers)
        if clear:
            after.update({key: {} for key in keys})
        for control, value in given.items():
            for number, key, one in zip(numbers, keys, _by_note(control, value, numbers, together, sings, where=f"{where}.{control}")):
                if one is not UNTOUCHED:
                    _hold(after.setdefault(key, {}), control, one, with_word=number in after_another)
    return {"notes": [{"note": list(key), "set": held} for key, held in sorted(after.items()) if held != before.get(key, {})],
            **({"replace": True} if replace else {})}


def _kept_keys(item: dict[str, Any], given: dict[str, Any], not_sung: set[Key], *, where: str) -> list[Key]:
    """The entries kept for notes not sung now that an item names. They can only be taken away: whole (``clear``) or
    control by control (null)."""
    require(not any(name in item for name in ("notes", "from", "to")), "BAD_EXPRESSION", "An item names notes that are sung, or entries kept for notes that are not (not_sung)", where=where)
    require(all(value is None for value in given.values()), "BAD_EXPRESSION", "What is kept for a note not sung now is only taken away", where=where,
            hint="Nothing was written. Give clear=true, or null for a control; to use its values again, write them for a note that is sung.")
    keys = item["not_sung"]
    if keys == ALL:
        return sorted(not_sung)
    require(isinstance(keys, list) and keys != [] and all(isinstance(key, list) for key in keys), "BAD_EXPRESSION", "'not_sung' must be 'all' or a list of keys", where=f"{where}.not_sung",
            hint="get_state(detail='lyrics', track) gives each entry kept for a note not sung now with its key.")
    # Match the exact JSON key returned by the read. Unknown user input is never parsed as a score tick.
    available = {same_value(key): key for key in not_sung}
    asked = [available[shown] for key in keys if (shown := same_value(key)) in available]
    require(len(asked) == len(keys), "BAD_EXPRESSION", "A key given is of nothing kept for a note not sung now", where=f"{where}.not_sung",
            hint="Nothing was written. Read get_state(detail='lyrics', track) again: a note sung again has its expression back, and is named by its number.")
    return asked


# What a value says of a note it does not reach: what is written for the note stays.
UNTOUCHED = object()


def _by_note(control: str, value: Any, numbers: list[int], together: bool, sings: SungNotes, *, where: str) -> list[Any]:
    """What a control given to some notes is for each of them, as kept: None to take it away, ``UNTOUCHED`` to leave the
    note's as it is."""
    require(not (isinstance(value, dict) and SOURCE in value), "BAD_EXPRESSION", f"{control} cannot be read from the guide", where=where,
            hint=f"{SOURCE} gives {', '.join(CURVES)}, a line of colors, and accent.")
    if control in PER_SOUND:
        one = None if value is None else _single_sounds(value, where=where) if control == SINGLE else _sound_value(control, value, where=where)
        if one is None or (control == SINGLE and all(sound[name] is None for sound in one for name in sound.keys() - {"index", "sound"})):
            return [one] * len(numbers)  # what a note holds from when it began a word goes too
        held = [number for number in numbers if number in sings.leads]
        if held and (not together or len(held) == len(numbers)):
            raise BandroomError("BAD_EXPRESSION", f"Note {held[0]} goes on with the syllable note {sings.leads[held[0]]} begins, and has no sounds of its own", where=where,
                                hint="Nothing was written. The sounds of a word are written on the note it begins on; null takes away what a note holds of them.")
        # one that goes on with a syllable named here holds it as any note a word may go on over does; the rest of what it holds stays
        return [one if sings.leads.get(number, number) in numbers else UNTOUCHED for number in numbers]
    if value is None:
        return [None] * len(numbers)
    if control in CURVES:
        return _lines(value, CURVES[control], numbers, together, sings, where=where)
    if control == COLORS:
        require(isinstance(value, dict) and value != {}, "BAD_EXPRESSION", "'colors' must give a line for one voice color or more, by its name", where=where,
                hint='For example {"colors": {"Power": 40}}; get_voices names a voice\'s colors.')
        lines = {color: [None] * len(numbers) if line is None else _lines(line, COLOR, numbers, together, sings, where=f"{where}.{color}")
                 for color, line in value.items()}
        return [{color: line[n] for color, line in lines.items()} for n in range(len(numbers))]
    if control == FIXED:
        return _fixed(value, numbers, together, sings, where=where)
    if control == "vibrato":
        return [_vibrato(value, where=where)] * len(numbers)
    if control == "glide":
        return [_glide(value, number, sings, where=where) for number in numbers]
    if (own := _own_values(value, numbers, where=where)) is not None:
        return [_whole(one, LEVELS[control], where=f"{where}.{EACH}[{k}]") for k, one in enumerate(own)]
    return [_whole(value, LEVELS[control], where=where)] * len(numbers)


def _own_values(value: Any, numbers: list[int], *, where: str) -> list[Any] | None:
    """What a value gives each note by itself (``EACH``), or None for one given to all of them."""
    if not isinstance(value, dict):
        return None
    refuse_unknown(value, (EACH,), "BAD_EXPRESSION", "fields", where=where, takes=f"; a value for each note named is given as {{'{EACH}': [...]}}")
    own = value.get(EACH)
    require(isinstance(own, list) and len(own) == len(numbers), "BAD_EXPRESSION", f"'{EACH}' gives one value for each of the {len(numbers)} notes named, in the order they are sung", where=where)
    return own


def _hold(held: dict[str, Any], control: str, one: Any, *, with_word: bool = False) -> None:
    """Lay a control's value over what a note holds. One for a word's sounds goes to the note's own or, written for the
    note sung before it as well (``with_word``), to ``WITH_WORD``, and out of the other of the two."""
    if control in PER_SOUND:
        shared = dict(held.get(WITH_WORD, {}))
        here, other = (shared, held) if with_word else (held, shared)
        taken = None if one is None or control != SINGLE else [{name: value if name in ("index", "sound") else None for name, value in sound.items()} for sound in one]
        _merge(other, control, taken)
        _merge(here, control, one)
        _merge(held, WITH_WORD, shared)
    else:
        _merge(held, control, one)


def _merge(held: dict[str, Any], control: str, one: Any) -> None:
    """Lay a control's value over what a note holds: whole, but for the lines of single colors, the stretches of fixed
    pitch outside the one given, and single sounds, which each stay unless given."""
    if one is not None and control == COLORS:
        one = {color: line for color, line in {**held.get(COLORS, {}), **one}.items() if line is not None}
    elif one is not None and control == FIXED:
        one = sorted([*_outside(held.get(FIXED, []), one[0][0], one[-1][0]), one])
    elif one is not None and control == SINGLE:
        sounds = {(sound["index"], sound["sound"]): sound for sound in held.get(SINGLE, [])}
        for sound in one:
            address = (sound["index"], sound["sound"])
            sounds[address] = {name: value for name, value in {**sounds.get(address, {}), **sound}.items() if value is not None}
        one = [sound for _, sound in sorted(sounds.items(), key=lambda entry: entry[0]) if len(sound) > 2]
    if one is None or one == {} or one == []:
        held.pop(control, None)
    else:
        held[control] = one


# --- the values ------------------------------------------------------------------------------------------------------


def _whole(value: Any, within: Range, *, where: str) -> int:
    value = json_number(value)
    require(is_whole(value, *within), "BAD_EXPRESSION", f"{where} must be {whole_range(*within)}, got {value!r}", where=where)
    return value


def _points(value: list[Any], within: Range, numbers: list[int], sings: SungNotes, *, where: str) -> list[tuple[int, float]]:
    """A line given as points over the notes ``numbers`` (one, or a range sung as one), as (song tick, value): each point
    at an offset in ticks from the first note's start, or at a place in the song ("bar:beat:tick"), in order, from
    that note's start to the last one's end."""
    require(value != [], "BAD_EXPRESSION", f"{where} must be a value or points", where=where,
            hint='A whole number for all of it, or points [place, value]: the place in ticks from the start of the first note, or "bar:beat:tick" over the song.')
    first, end = sings.start(numbers[0]), max(sings.end(number) for number in numbers)
    out: list[tuple[int, int]] = []
    for k, point in enumerate(value):
        at = f"{where}[{k}]"
        require(isinstance(point, list) and len(point) == 2, "BAD_EXPRESSION", "A point is [place, value]", where=at)
        place = tick_number(json_number(point[0]))
        tick = parse_position(place, sings.grid, where=at) if isinstance(place, str) else first + place if is_whole(place) or isinstance(place, Fraction) else -1
        require(first <= tick <= end, "BAD_EXPRESSION", f"The place {point[0]!r} is not within the notes it is written for", where=at,
                hint=f"They go from {format_position(first, sings.grid)} to {format_position(end, sings.grid)}, {end - first} ticks.")
        require(out == [] or tick > out[-1][0], "BAD_EXPRESSION", "Points are in order, each at a later tick than the one before", where=at, hint="A step is two points a tick apart.")
        level = json_number(point[1])  # between two whole ones where a line kept was cut (``_stretch``)
        require(is_number(level, *within), "BAD_EXPRESSION", f"The value of a point must be from {within[0]} to {within[1]}, got {level!r}", where=at)
        out.append((tick, level))
    return out


def line_at(points: list[tuple[int, float]], tick: int) -> float:
    """A line's value at a tick, unrounded: straight between its points, its first value before them and its last after."""
    before = None
    for at, value in points:
        if at >= tick:
            return value if before is None or at == tick else json_number(float(before[1] + (value - before[1]) * (tick - before[0]) / (at - before[0])))
        before = (at, value)
    return points[-1][1]


def _stretch(points: list[tuple[int, float]], first: int, last: int, start: int) -> list[list[float]]:
    """A line from the tick ``first`` to ``last``, as points in ticks from ``start``. Where it is cut between two points it
    has its value there as it is: rounded, the rest would be another line."""
    return [[first - start, line_at(points, first)], *([at - start, value] for at, value in points if first < at < last), [last - start, line_at(points, last)]]


def as_kept(points: list[list[float]]) -> float | list[list[float]]:
    """A line over a whole note as it is kept, in a form a write takes: one value where it has a whole one throughout, else
    its points but those that say what the ones beside them say already."""
    last = len(points) - 1
    out = [point for k, point in enumerate(points) if (k > 0 and points[k - 1][1] != point[1]) or (k < last and points[k + 1][1] != point[1])]
    return out or (points[0][1] if is_whole(points[0][1]) else points[:1])


def _lines(value: Any, within: Range, numbers: list[int], together: bool, sings: SungNotes, *, where: str) -> list[Any]:
    """A line's value for each note: the same one, the part of a line that falls on the note, or its own."""
    if (own := _own_values(value, numbers, where=where)) is not None:
        return [_lines(one, within, [number], False, sings, where=f"{where}.{EACH}[{k}]")[0] for k, (number, one) in enumerate(zip(numbers, own))]
    if not isinstance(value, list):
        return [_whole(value, within, where=where)] * len(numbers)
    over = _points(value, within, numbers, sings, where=where) if together else None
    return [as_kept(_stretch(over or _points(value, within, [number], sings, where=where), sings.start(number), sings.end(number), sings.start(number)))
            for number in numbers]


def _fixed(value: Any, numbers: list[int], together: bool, sings: SungNotes, *, where: str) -> list[Any]:
    """The stretch of fixed pitch a value gives each note: all of it for one number, else from its first point up to its
    last, as far as the note has it."""
    if not isinstance(value, list):
        cents = _whole(value, FIXED_RANGE, where=where)
        return [[[0, cents], [sings.end(number) - sings.start(number), cents]] for number in numbers]
    over = _points(value, FIXED_RANGE, numbers, sings, where=where) if together else None
    out: list[Any] = []
    for number in numbers:
        points = over or _points(value, FIXED_RANGE, [number], sings, where=where)
        require(points[-1][0] - points[0][0] >= STEP, "BAD_EXPRESSION", f"A stretch of fixed pitch lasts {STEP} ticks at least", where=where,
                hint="The pitch is fixed from its first point up to its last; a whole number fixes all of the note.")
        first, last = max(points[0][0], sings.start(number)), min(points[-1][0], sings.end(number))
        out.append(_stretch(points, first, last, sings.start(number)) if first < last else UNTOUCHED)
    return out


def _outside(spans: list[list[list[int]]], first: int, last: int) -> list[list[list[int]]]:
    """Stretches of fixed pitch but what they have from ``first`` up to ``last``: all that is left of each on either
    side, however short."""
    out = []
    for span in spans:
        points = [(tick_number(at), value) for at, value in span]
        for start, end in ((points[0][0], min(points[-1][0], first)), (max(points[0][0], last), points[-1][0])):
            if start < end:
                out.append(_stretch(points, start, end, 0))
    return out


def _vibrato(value: Any, *, where: str) -> dict[str, Any]:
    takes = ", ".join(VIBRATO)
    require(isinstance(value, dict), "BAD_EXPRESSION", "'vibrato' must be an object", where=where, hint=f"It takes {takes}; a length of 0 is no vibrato.")
    refuse_unknown(value, VIBRATO, "BAD_EXPRESSION", "vibrato fields", where=where, takes=f"; it takes {takes}")
    out = {}
    for name, (low, high) in VIBRATO.items():
        if value.get(name) is not None:
            require(is_number(value[name], low, high), "BAD_EXPRESSION", f"{name} must be from {low} to {high}, got {value[name]!r}", where=f"{where}.{name}")
            out[name] = json_number(value[name])
    require("length" in out, "BAD_EXPRESSION", "A vibrato says how much of the note it takes, up to its end (length, in percent)", where=f"{where}.length", hint="A length of 0 is no vibrato.")
    require(out.get("in", _VIBRATO_FADE) + out.get("out", _VIBRATO_FADE) <= 100, "BAD_EXPRESSION", "A vibrato's fades (in, out) take 100 percent of it together at most", where=where)
    return out


def _glide(value: Any, number: int, sings: SungNotes, *, where: str) -> list[list[Any]]:
    """A note's own pitch line: from no earlier than the start of the note sung before it to no later than its own end."""
    require(isinstance(value, list) and len(value) >= 2, "BAD_EXPRESSION", "'glide' must be two points or more", where=where,
            hint="Points [ms from the note's start, cents from its pitch, shape]; null for the first one's cents is the pitch of the note before.")
    start = sings.start(number)
    earlier = max((placed.start for placed in sings.notes.values() if placed.start < start), default=0)
    low, high = (1000 * (sings.times.seconds(tick) - sings.times.seconds(start)) for tick in (earlier, sings.end(number)))
    out: list[list[Any]] = []
    for k, point in enumerate(value):
        at = f"{where}[{k}]"
        require(isinstance(point, list) and len(point) in (2, 3), "BAD_EXPRESSION", "A point of a glide is [ms, cents] or [ms, cents, shape]", where=at)
        require(is_number(point[0], low, high), "BAD_EXPRESSION", f"The place {point[0]!r} is not within note {number} or the note sung before it", where=at,
                hint=f"In milliseconds from the start of note {number}, they go from {low:.0f} to {high:.0f}.")
        require(out == [] or point[0] > out[-1][0], "BAD_EXPRESSION", "Points are in order, each later than the one before", where=at)
        shape = point[2] if len(point) == 3 else GLIDE_SHAPES[0]
        require(shape in GLIDE_SHAPES, "BAD_EXPRESSION", f"Unknown shape {shape!r}", where=at,
                hint="The move to the next point: io (gentle at both ends), l (straight), i (gentle at its start), o (gentle at its end) or sp (a curve through the points).")
        out.append([json_number(point[0]), None if point[1] is None and k == 0 else _whole(point[1], CURVES["bend"], where=at), shape])
    return out


def _sound_value(control: str, value: Any, *, where: str) -> Any:
    if control in SOUNDS:
        return _whole(value, SOUNDS[control], where=where)
    kind = CHOICES[control]
    require(isinstance(value, kind), "BAD_EXPRESSION", f"{control} must be {'true or false' if kind is bool else 'a voice color by its name'}, got {value!r}", where=where)
    return value


def _single_sounds(value: Any, *, where: str) -> list[dict[str, Any]]:
    """Values for single sounds of a word, each named by its number in the word and its phoneme; null takes one away."""
    require(isinstance(value, list) and value != [], "BAD_EXPRESSION", "'sounds' must be a list", where=where)
    takes = (*SOUNDS, *CHOICES, *TIMING)
    out = []
    for k, sound in enumerate(value):
        at = f"{where}[{k}]"
        require(isinstance(sound, dict), "BAD_EXPRESSION", "Each sound must be an object", where=at)
        refuse_unknown(sound, ("index", "sound", *takes), "BAD_EXPRESSION", "sound fields", where=at, takes=f"; a sound takes {', '.join(takes)}")
        require(is_whole(sound.get("index"), 0) and isinstance(sound.get("sound"), str) and len(sound) > 2, "BAD_EXPRESSION",
                "A sound is named by its 'index' in the word and its phoneme ('sound'), and written with a value", where=at,
                hint="What the last render was sung with gives both (get_state(detail='lyrics', track): current.given).")
        kept: dict[str, Any] = {"index": sound["index"], "sound": sound["sound"]}
        for name in takes:
            if name in sound:
                one = json_number(sound[name])
                if one is not None and name in TIMING:
                    require(is_whole(one) if name == "offset" else is_number(one), "BAD_EXPRESSION",
                            f"{name} must be {'a whole number of ticks' if name == 'offset' else 'a number of milliseconds'}, got {one!r}", where=f"{at}.{name}")
                elif one is not None:
                    one = _sound_value(name, one, where=f"{at}.{name}")
                kept[name] = one
        out.append(kept)
    return out
