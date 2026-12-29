"""Lyrics: a vocal track's words, kept apart from the notes, and fitted to one instrument track's melody.

Each vocal track (``state.is_vocal``) holds its own lyrics. Its words are written whole at once (``write_lyrics``)
and cleared the same way (``WORDS``):

- ``text``: the words exactly as written, line ends included;
- ``language``: optional, a language tag (BCP 47) for the whole text;
- ``marks``: optional ranges of the text (``from``, ``to``), each with a ``language`` and/or a ``hint`` (how to say
  it, kept as given);
- ``fit``: optional, which notes of one instrument track (its guide) sing which part of the text.

Its settings (``set_track``, ``VOCAL_SETTINGS``) say what sings them:

- ``voice``: optional, the voicebank, by its folder's path inside the project's ``Resources/`` folder, as written (in
  a subfolder or not);
- ``voice_color``: optional, one of the voicebank's colors, by its name there. Left out, the voicebank's first;
- ``vocoder``: optional, the vocoder a DiffSinger voicebank is sung with, by its folder's path inside ``Resources/``,
  as written. Left out, none is chosen: no vocoder is taken for one, the voicebank's own included. A Classic UTAU
  voicebank is sung without one, and one named stays as written;
- ``pronunciation``: optional, how the words of a language are said, by language tag: the engine's ``method`` by its
  name, and the file of pronunciation ``data`` it needs, by its path inside ``Resources/``, that the project supplies.
  With no method named, the engine takes the voicebank's own, or the only one it has for the language;
- ``lexicons``: optional, a pronunciation lexicon for words of a language, by language tag: a file's path inside
  ``Resources/``, as written, that the project supplies (the common lexicon format: ``engine/vocal/Words.cs``). A
  language with none named has none: none is looked for or guessed.

Its ``mix`` (the levels an instrument track has, ``export.mix.MIX_LEVELS``, each 0-127, only those set: ``VOCAL_MIX``
for the rest) is the track's place in the mix, not what is sung: it is no part of the sung input. Writing or clearing
the words changes neither the settings nor the mix, and none of them changes the audio kept for the track.

A voice, a vocoder and a lexicon are references whose form is checked (``is_visible_path``), not whether anything is
there: a write never reads ``Resources/``. What is known of the ones a track names is read apart
(``core.resources``, ``core.singing``). How the text is read as words and sung as phrases is ``core.phrases``.

A place in the text is counted in code points, as the text's characters are counted when it is sliced: a letter
written precomposed is one, a letter followed by a combining mark is two. No place may fall inside what is read as
one character (``splits_character``): between a letter and a combining mark after it, between conjoining letters that join
into one syllable block, or between the CR and LF of one line ending; a refusal names all three (``ONE_CHARACTER``). No
wider rule of what is one character is checked.

A fit names the track by its id and holds the identity of the melody it was made on (``melody_identity``): the
notes the track plays, as the song performs them (``TrackSending.placed``: each pass of each occurrence, transposed,
in order), numbered from 1. Its syllables split the text in order: each is the text up to its ``end`` and the notes
that sing it, the first its onset, the rest holding it on. A note no syllable lists is not sung, and a syllable with
no notes is not sung. A change to the melody never changes the lyrics: their fit stands until the melody it was made
on is no longer the track's (the track is gone, or its notes, their order, lengths or pitches changed), and is then
stale (``fitted``). Note lyrics (a note's own ``lyric``) are another thing: MIDI text on a note, with no voice.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bandroom.core.inputs import require_kind, track_of
from bandroom.core.placed import PlacedNote
from bandroom.core.sounds import is_visible_path
from bandroom.core.state import VOCAL_SETTINGS, WORDS, track_names_by_id, vocal_tracks
from bandroom.core.tool_input import refuse_unknown
from bandroom.errors import require
from bandroom.jsonutil import is_whole, sha256_hex

if TYPE_CHECKING:
    from bandroom.export.smf import Sending

# What write_lyrics takes (the vocal track, then its words), and what a fit and a mark hold.
LYRICS_FIELDS = ("track", *WORDS)
# The mix level a vocal track has where it sets none, for each level a track has (``export.mix.MIX_LEVELS``): the values
# a part starts with in the synthesizer (volume 100, centered, reverb 40, no chorus or delay). What a level
# does to the line is decided where the song plays (``studio/static/engine/worklet.js`` ``SungLines``): the volume there,
# the pan and the sends by the synthesizer, as it does an instrument's.
VOCAL_MIX = {"volume": 100, "pan": 64, "reverb": 40, "chorus": 0, "delay": 0}
# What sings lyrics, as a vocal track names it: each by its folder inside Resources/ (``resource_path``).
SUNG_BY = (("voice", "voicebank"), ("vocoder", "vocoder"))
# What a vocal track holds besides its fit: the words, their languages, what sings them and how their words are said.
WRITTEN = ("text", "language", "marks", *VOCAL_SETTINGS)
PRONUNCIATION_FIELDS = ("method", "data")
FIT_FIELDS = ("track", "melody", "syllables")
MARK_FIELDS = ("from", "to", "language", "hint")
# How lyrics stand against their track's melody: fitted to it as it is, fitted to a melody it no longer has (or to a
# track that is gone), or not fitted.
CURRENT, STALE, UNFITTED = "current", "stale", "none"
FIRST_NOTE = 1  # the number of the first note a track plays

# The syntax of a language tag (RFC 5646 §2.1, Language-Tag): a langtag, a private use tag, or one of the irregular
# grandfathered tags (the regular ones have the langtag's syntax). Letters in either case; whether a subtag is
# registered is not checked.
_ALNUM = "[A-Za-z0-9]"
_LANGTAG = (
    "(?:[A-Za-z]{2,3}(?:-[A-Za-z]{3}){0,3}|[A-Za-z]{4,8})"  # language, with up to three extended language subtags
    "(?:-[A-Za-z]{4})?"  # script
    "(?:-(?:[A-Za-z]{2}|[0-9]{3}))?"  # region
    f"(?:-(?:{_ALNUM}{{5,8}}|[0-9]{_ALNUM}{{3}}))*"  # variants
    f"(?:-[0-9A-WYZa-wyz](?:-{_ALNUM}{{2,8}})+)*"  # extensions, each a singleton other than x
    f"(?:-[Xx](?:-{_ALNUM}{{1,8}})+)?"  # private use
)
_IRREGULAR = (
    "en-GB-oed", "i-ami", "i-bnn", "i-default", "i-enochian", "i-hak", "i-klingon", "i-lux", "i-mingo", "i-navajo", "i-pwn", "i-tao", "i-tay",
    "i-tsu", "sgn-BE-FR", "sgn-BE-NL", "sgn-CH-DE",
)
_LANGUAGE_RE = re.compile(f"{_LANGTAG}|[Xx](?:-{_ALNUM}{{1,8}})+|" + "|".join(map(re.escape, _IRREGULAR)), re.IGNORECASE | re.ASCII)

# A line ending as text is written (Unicode §5.8: CR LF, LF or CR), and as lyric events and the studio carry it: one LF.
_LINE_ENDING = re.compile("\r\n|\r|\n")
LINE_END = "\n"


# --- the text --------------------------------------------------------------


def _syllable_type(char: str) -> str:
    """The syllable block type of a character (UAX #29, rules GB6-GB8): L, V, T, LV, LVT, or '' for none."""
    code = ord(char)
    if 0x1100 <= code <= 0x115F or 0xA960 <= code <= 0xA97C:
        return "L"
    if 0x1160 <= code <= 0x11A7 or 0xD7B0 <= code <= 0xD7C6:
        return "V"
    if 0x11A8 <= code <= 0x11FF or 0xD7CB <= code <= 0xD7FB:
        return "T"
    if 0xAC00 <= code <= 0xD7A3:
        return "LV" if (code - 0xAC00) % 28 == 0 else "LVT"
    return ""


# Conjoining letters that join into one syllable block (UAX #29 rules GB6-GB8): no place falls between them.
_JOINED = {("L", "L"), ("L", "V"), ("L", "LV"), ("L", "LVT"), ("LV", "V"), ("LV", "T"), ("V", "V"), ("V", "T"), ("LVT", "T"), ("T", "T")}

# What a place inside the text may not fall inside of, as ``splits_character`` checks and a refusal says it.
ONE_CHARACTER = "a letter with its combining marks, a syllable block written as conjoining letters, or the carriage return and newline of one line ending"


def splits_character(text: str, at: int) -> bool:
    """Whether a place inside ``text`` (0 < ``at`` < its length) falls inside what is read as one character
    (``ONE_CHARACTER``): before a combining mark (Unicode general category Mn, Mc or Me), between conjoining letters that join
    (``_JOINED``), or inside a CR LF line ending (UAX #29 rule GB3)."""
    return (
        unicodedata.category(text[at]) in ("Mn", "Mc", "Me")
        or (_syllable_type(text[at - 1]), _syllable_type(text[at])) in _JOINED
        or text[at - 1 : at + 1] == "\r\n"
    )


def with_line_ends(text: str) -> str:
    """Text as lyric events and the studio carry it: each line ending (CR LF, LF or CR) one ``LINE_END``, the rest as
    written."""
    return _LINE_ENDING.sub(LINE_END, text)


def _place(text: str, at: Any, *, where: str, low: int = 0) -> int:
    """A place in the text: a whole number from ``low`` to its length, not inside a character (``splits_character``)."""
    require(
        is_whole(at, low, len(text)), "BAD_LYRICS", f"{where} must be a place in the text, a whole number from {low} to {len(text)}, got {at!r}", where=where,
        hint="Places count the text's characters (code points) from 0: a precomposed letter is one, a letter and a combining mark after it two.",
    )
    require(
        at in (0, len(text)) or not splits_character(text, at), "BAD_LYRICS", f"{where} ({at}) falls inside a character: {text[max(at - 2, 0) : at + 2]!r}",
        where=where, hint=f"Move it before or after the whole character: {ONE_CHARACTER}.",
    )
    return at


def pieces(record: dict[str, Any]) -> list[tuple[str, list[int]]]:
    """The syllables of a fit: each piece of the text with the numbers of the notes that sing it."""
    text, start, out = record["text"], 0, []
    for end, numbers in record["fit"]["syllables"]:
        out.append((text[start:end], numbers))
        start = end
    return out


# --- the melody ------------------------------------------------------------


def melody_identity(track_id: int, placed: list[PlacedNote]) -> str:
    """What a fit is made on: the track, and each note it plays by its song tick, length and pitch, in order. The
    same for a melody unchanged by a rename or a change elsewhere in the song; another for a track made again under
    the same name, or a note moved, added, taken away, lengthened or transposed."""
    return sha256_hex([track_id, [[p.start, p.note.duration, p.pitch] for p in placed]])


@dataclass(frozen=True)
class Syllable:
    """One syllable of lyrics fitted to the melody as it is: its number in the fit (from 1), its piece of the text, and
    the notes that sing it (onset first), by their numbers and as placed. No notes: it is not sung."""

    number: int
    text: str
    numbers: tuple[int, ...]
    notes: tuple[PlacedNote, ...]

    @property
    def start(self) -> int:
        return self.notes[0].start

    @property
    def end(self) -> int:
        return self.notes[-1].end


@dataclass(frozen=True)
class Fitted:
    """A vocal track's lyrics as their fit stands now (``fitted``): the vocal track's name and what it holds,
    ``CURRENT``, ``STALE`` or ``UNFITTED``, the name now of the instrument track the fit follows (its guide: None when
    that track is gone or there is no fit), and, only when current, every syllable. A vocal track with no words has
    no fit."""

    name: str
    record: dict[str, Any]
    state: str
    track: str | None
    syllables: tuple[Syllable, ...] = ()

    @property
    def sung(self) -> list[Syllable]:
        """The syllables sung, in order."""
        return [s for s in self.syllables if s.notes]


def fitted(state: dict[str, Any], decided: Sending) -> list[Fitted]:
    """Every vocal track's lyrics, in track order, with how their fit stands against what the song sends now
    (``decided``)."""
    names = track_names_by_id(state)
    out = []
    for name, record in vocal_tracks(state):
        fit = record.get("fit")
        if fit is None:
            out.append(Fitted(name, record, UNFITTED, None))
            continue
        track = names.get(fit["track"])
        placed = decided.tracks[track].placed if track is not None else []
        if track is None or melody_identity(fit["track"], placed) != fit["melody"]:
            out.append(Fitted(name, record, STALE, track))
            continue
        syllables = tuple(
            Syllable(n, piece, tuple(numbers), tuple(placed[k - FIRST_NOTE] for k in numbers))
            for n, (piece, numbers) in enumerate(pieces(record), 1)
        )
        out.append(Fitted(name, record, CURRENT, track, syllables))
    return out


def sung_on(state: dict[str, Any], decided: Sending) -> dict[str, list[Fitted]]:
    """The lyrics sung on each instrument track's melody now (fitted to it as it is), by that track's name, in track
    order."""
    out: dict[str, list[Fitted]] = {}
    for lyrics in fitted(state, decided):
        if lyrics.state == CURRENT:
            out.setdefault(lyrics.track, []).append(lyrics)  # type: ignore[arg-type]
    return out


# --- writing ---------------------------------------------------------------


def vocal_named(state: dict[str, Any], given: Any, *, where: str = "track") -> tuple[str, dict[str, Any]]:
    """The vocal track a call names, by its name as the song keeps it (TRACK_MISSING; NOT_VOCAL for an instrument
    track)."""
    name, track = track_of(state, given, where=where)
    require_kind(name, track, vocal=True, doing="sings lyrics", where=where)
    return name, track


def written(state: dict[str, Any], decided: Sending, p: dict[str, Any]) -> dict[str, Any] | None:
    """The words a write gives a vocal track (the rules found the track), as written; None when the write clears them
    (no text)."""
    if p.get("text") is None:
        extra = [key for key in WORDS if key != "text" and p.get(key) is not None]
        require(not extra, "BAD_LYRICS", f"Lyrics without text are cleared, and take no {', '.join(extra)}", where=extra[0] if extra else None,
                hint="Give the text to write them, or only the track to clear its words: the track, its voice, its mix and its audio stay.")
        return None
    text = p["text"]
    require(isinstance(text, str) and text != "", "BAD_LYRICS", "'text' must be the lyrics' words, not empty", where="text")
    words: dict[str, Any] = {"text": text}
    if p.get("language") is not None:
        words["language"] = _language(p["language"], where="language")
    if p.get("marks") is not None:
        words["marks"] = _marks(text, p["marks"])
    if p.get("fit") is not None:
        words["fit"] = _fit(state, decided, text, p["fit"])
    return words


def vocal_mix(record: dict[str, Any]) -> dict[str, int]:
    """The mix a vocal track is heard with: what it sets, ``VOCAL_MIX`` for the rest."""
    return {**VOCAL_MIX, **record.get("mix", {})}


def vocal_setting(key: str, value: Any) -> Any:
    """A vocal track's setting (``VOCAL_SETTINGS``) as written: a voice or vocoder by its folder's path inside
    Resources/, a voice color by its name, pronunciation and lexicons by language tag (BAD_VOCAL_SETTING)."""
    if key == "lexicons":
        return _lexicons(value)
    if key == "pronunciation":
        return _pronunciation(value)
    if key == "voice_color":
        require(isinstance(value, str), "BAD_VOCAL_SETTING", f"Invalid voice_color {value!r}", where=key,
                hint="A voice color by its name, as the voicebank names it (get_voices lists them; the unnamed one is '').")
        return value
    what = dict(SUNG_BY)[key]
    require(isinstance(value, str) and is_visible_path(value), "BAD_VOCAL_SETTING", f"Invalid {key} {value!r}", where=key,
            hint=f"A {what} by its folder's path inside the project's Resources/ folder, with '/' between folders, no part empty or starting with '.'; get_voices lists them.")
    return value


def _lexicons(value: Any) -> dict[str, str]:
    """Lexicons as written: by language tag, each a file's path inside Resources/ by its form (``is_visible_path``)."""
    require(isinstance(value, dict) and value, "BAD_VOCAL_SETTING", "'lexicons' must name a lexicon file for one language or more", where="lexicons",
            hint='By language tag, a file\'s path inside the project\'s Resources/ folder: {"en": "lexicons/en.dict"}.')
    for language, path in value.items():
        _for_language(language, where=f"lexicons.{language}")
        _file(path, f"lexicon for {language}", where=f"lexicons.{language}")
    return dict(sorted(value.items()))


def _pronunciation(value: Any) -> dict[str, dict[str, str]]:
    """How each language is pronounced, as written: by language tag, the engine's ``method`` by its name and/or the
    pronunciation ``data`` it reads, a file or folder by its path inside Resources/. Whether the engine has the method is not checked."""
    require(isinstance(value, dict) and value, "BAD_VOCAL_SETTING", "'pronunciation' must say how one language or more is pronounced", where="pronunciation",
            hint='By language tag, a method and the data it reads:{"en": {"method": "...", "data": "pronunciation/..."}}; get_voices lists the methods.')
    out = {}
    for language, given in sorted(value.items()):
        where = f"pronunciation.{language}"
        _for_language(language, where=where)
        require(isinstance(given, dict) and any(given.get(key) is not None for key in PRONUNCIATION_FIELDS), "BAD_VOCAL_SETTING",
                f"The pronunciation of {language} names neither a method nor data", where=where, hint=f"It takes {' and '.join(PRONUNCIATION_FIELDS)}, either or both.")
        refuse_unknown(given, PRONUNCIATION_FIELDS, "BAD_VOCAL_SETTING", "pronunciation fields", where=where, takes=f"; it takes {', '.join(PRONUNCIATION_FIELDS)}")
        if (method := given.get("method")) is not None:
            require(isinstance(method, str) and method != "", "BAD_VOCAL_SETTING", f"Invalid pronunciation method {method!r}", where=f"{where}.method",
                    hint="A method by its name, as get_voices lists them.")
        if given.get("data") is not None:
            _file(given["data"], f"pronunciation data for {language}", where=f"{where}.data")
        out[language] = {key: given[key] for key in PRONUNCIATION_FIELDS if given.get(key) is not None}
    return out


def _for_language(language: Any, *, where: str) -> None:
    require(is_language(language), "BAD_VOCAL_SETTING", f"Invalid language tag {language!r}", where=where,
            hint="A language tag (BCP 47, RFC 5646) such as en, ja, ko, pt-BR or zh-Hant-TW.")


def _file(path: Any, what: str, *, where: str) -> None:
    require(isinstance(path, str) and is_visible_path(path), "BAD_VOCAL_SETTING", f"Invalid {what}: {path!r}", where=where,
            hint="A path inside the project's Resources/ folder, with '/' between folders, no part empty or starting with '.'.")


def is_language(value: Any) -> bool:
    """Whether ``value`` is a language tag by its syntax (BCP 47, ``_LANGUAGE_RE``)."""
    return isinstance(value, str) and _LANGUAGE_RE.fullmatch(value) is not None


def _language(value: Any, *, where: str) -> str:
    require(is_language(value), "BAD_LYRICS", f"Invalid language tag {value!r}", where=where,
            hint="A language tag (BCP 47, RFC 5646) such as en, ja, ko, pt-BR or zh-Hant-TW; its syntax is checked, not whether its subtags are registered.")
    return value


def _marks(text: str, marks: Any) -> list[dict[str, Any]]:
    """Ranges of the text with a language or a pronunciation hint, in order and apart."""
    require(isinstance(marks, list), "BAD_LYRICS","'marks' must be a list", where="marks")
    out: list[dict[str, Any]] = []
    for i, mark in enumerate(marks):
        where = f"marks[{i}]"
        require(isinstance(mark, dict), "BAD_LYRICS","Each mark must be an object", where=where)
        refuse_unknown(mark, MARK_FIELDS, "BAD_LYRICS","mark fields", where=where, takes=f"; a mark takes {', '.join(MARK_FIELDS)}")
        start = _place(text, mark.get("from"), where=f"{where}.from", low=out[-1]["to"] if out else 0)
        end = _place(text, mark.get("to"), where=f"{where}.to", low=start + 1)
        kept: dict[str, Any] = {"from": start, "to": end}
        if mark.get("language") is not None:
            kept["language"] = _language(mark["language"], where=f"{where}.language")
        if mark.get("hint") is not None:
            require(isinstance(mark["hint"], str) and mark["hint"] != "", "BAD_LYRICS","A hint must be text", where=f"{where}.hint")
            kept["hint"] = mark["hint"]
        require(len(kept) > 2, "BAD_LYRICS","A mark gives a language, a hint or both", where=where)
        out.append(kept)
    return out


def _fit(state: dict[str, Any], decided: Sending, text: str, fit: Any) -> dict[str, Any]:
    """A fit as written: on the melody the caller read (it must still be the track's), its syllables splitting the
    whole text in order, each note listed starting after the one listed before it."""
    require(isinstance(fit, dict), "BAD_LYRICS","'fit' must be an object", where="fit")
    refuse_unknown(fit, FIT_FIELDS, "BAD_LYRICS","fit fields", where="fit", takes=f"; a fit takes {', '.join(FIT_FIELDS)}")
    track_name, track = track_of(state, fit.get("track"), where="fit.track")
    require_kind(track_name, track, vocal=False, doing="has a melody to fit lyrics to", where="fit.track")
    placed = decided.tracks[track_name].placed
    identity = melody_identity(track["id"], placed)
    require(
        fit.get("melody") == identity, "BAD_LYRICS",f"The melody of {track_name} is not the one given", where="fit.melody",
        hint=f"Its notes changed, or it is another track, since the melody was read. Read get_state(detail='melody', track='{track_name}') again and fit the lyrics to that.",
    )
    syllables = fit.get("syllables")
    require(isinstance(syllables, list) and syllables, "BAD_LYRICS","'syllables' must be a non-empty list of [end, notes]", where="fit.syllables")
    out: list[list[Any]] = []
    end, last = 0, None  # the end of the syllable before, and the note listed last
    for i, syllable in enumerate(syllables):
        where = f"fit.syllables[{i}]"
        require(isinstance(syllable, list) and len(syllable) == 2 and isinstance(syllable[1], list), "BAD_LYRICS","A syllable is [end, notes]", where=where,
                hint="end: where its piece of the text ends; notes: the numbers of the notes that sing it, the onset first ([] when not sung).")
        end = _place(text, syllable[0], where=f"{where}[0]", low=end + 1)
        for k, number in enumerate(syllable[1]):
            at = f"{where}[1][{k}]"
            require(is_whole(number, FIRST_NOTE, len(placed)), "BAD_LYRICS",f"{track_name} has no note {number!r}", where=at,
                    hint=f"Its notes are numbered {FIRST_NOTE}-{len(placed)} in the order it plays them." if placed else f"{track_name} plays no notes.")
            note = placed[number - FIRST_NOTE]
            require(
                last is None or note.start > placed[last - FIRST_NOTE].start, "BAD_LYRICS",
                f"Note {number} does not start after note {last}, listed before it", where=at,
                hint="List the notes in the order they play, each starting later than the one before: one lyrics is one line, so notes that start together cannot both be sung.",
            )
            last = number
        out.append([end, list(syllable[1])])
    require(end == len(text), "BAD_LYRICS",f"The syllables end at {end}, not at the end of the text ({len(text)})", where="fit.syllables",
            hint="Every piece of the text belongs to a syllable; give a piece no one sings [] for its notes.")
    return {"track": track["id"], "melody": identity, "syllables": out}
