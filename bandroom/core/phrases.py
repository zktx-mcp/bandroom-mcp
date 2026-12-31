"""Lyrics as they are sung: their words, what of them is said, and the phrases their sung notes make. Decided from the
song alone.

Words (``words``): the text read as words, the one way every reader reads it. A word is a run of letters, marks and
digits (Unicode general categories L, M and N), joined across one apostrophe or other in-word punctuation between two
letters (UAX #29 MidLetter, MidNumLet and Single_Quote: ``don't``, ``rock'n'roll``). A word ends where the language it
is written in changes (a mark's language, else the whole text's), even with no space between, and at a mark's edge;
the text of a mark with a hint is one word, said as its hint says. Nothing else about a language is known here.

What is said (``Said``): only what sung syllables carry. A word's spoken span is a run of its syllables sung one after
another: the whole word when every syllable of it is sung, and only that run otherwise (``sunset`` fitted with ``sun``
sung and ``set`` not says ``sun``). A span is said as one word, shared out among its sung syllables by the engine;
a syllable with no notes says nothing, and nothing of it is said by another. A hint says its whole word, so a span that
is not the whole word is not said by it.

Phrases (``phrases``): the sung notes, in the fit's order, from one performed gap to the next: wherever a sung note
ends before the next one starts, a phrase ends, inside a syllable held over several notes too. A syllable split so is
sung in each of its phrases: its first part with its onset, the parts after it on its vowel only, its last part with
its end (``FIRST``, ``MIDDLE``, ``LAST``; ``WHOLE`` when one phrase sings all of it), so a phrase going on never says
the onset again. The engine is given the words so (``engine/vocal/Singing.cs``), and decides itself how it runs its
models over them. Notes that overlap are no gap; they stay in one phrase (and the engine refuses them). A phrase's
number is where it is in the part, to name it, and nothing it is made from.

What a part is rendered from (``line_content``, its identity ``line_input``), as the engine is given it: each phrase's
notes (each one's start and end tick and pitch) and the song's tempo up to the last of them, each part of a syllable in it with its role, each span said there
with its language and hint (and whether the hint says it: the span is its whole word) and how it is shared out among the
sung syllables (its pieces, and which is this one), the
voice, its color and the vocoder the track names, how each language said there is pronounced (``pronunciation``), the
lexicon named for each language of the spans said without a hint, and the expression written for its notes
(``core.expression``), as it is written: two that would make the same level or pitch are two inputs. Not
where its words are in the text, not which syllable or phrase a part is by number, not what expression is kept for notes
it does not sing, not the mix or the mutes: a change
that leaves all of these as they are asks for the same render (an unsung word added before it, say), and any other
change asks for another, rendered whole. No change touches the render kept: it plays as kept until the track is
rendered again (``core.vocals``).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bandroom.core.expression import directed
from bandroom.jsonutil import sha256_hex

if TYPE_CHECKING:
    from bandroom.core.lyrics import Fitted
    from bandroom.export.tempo import TimeMap

WHOLE, FIRST, MIDDLE, LAST = "whole", "first", "middle", "last"

# UAX #29 MidLetter, MidNumLet and Single_Quote: between two letters, they keep the letters one word.
_JOINERS = frozenset("'.:··՟״‘’․‧︓﹒﹕＇．：")


def _letter(char: str) -> bool:
    return unicodedata.category(char)[0] in "LMN"


@dataclass(frozen=True)
class Word:
    """A word of the text: where it is (code points, as places in the text are counted), its text, the language it is
    written in (None when none is written) and its hint (the hint of the mark that is this word)."""

    start: int
    end: int
    text: str
    language: str | None
    hint: str | None = None


def words(record: dict[str, Any]) -> list[Word]:
    """The words of a lyrics record's text, in order (the module's rules)."""
    text = record["text"]
    language: list[str | None] = [record.get("language")] * len(text)
    marks = record.get("marks", [])
    for mark in marks:
        if "language" in mark:
            language[mark["from"] : mark["to"]] = [mark["language"]] * (mark["to"] - mark["from"])
    edges = sorted({edge for mark in marks for edge in (mark["from"], mark["to"])})
    hints = {mark["from"]: mark for mark in marks if "hint" in mark}
    out: list[Word] = []
    for start, end in zip([0, *edges], [*edges, len(text)]):
        if start == end:
            continue
        if start in hints and hints[start]["to"] == end:
            out.append(Word(start, end, text[start:end], language[start], hints[start]["hint"]))
            continue
        at = start
        while at < end:
            if not _letter(text[at]):
                at += 1
                continue
            stop = at + 1
            while stop < end:
                if _letter(text[stop]) and language[stop] == language[at]:
                    stop += 1
                elif text[stop] in _JOINERS and stop + 1 < end and _letter(text[stop + 1]) and language[stop + 1] == language[at] \
                        and unicodedata.category(text[stop - 1])[0] == "L" and unicodedata.category(text[stop + 1])[0] == "L":
                    stop += 2
                else:
                    break
            out.append(Word(at, stop, text[at:stop], language[at]))
            at = stop
    return out


@dataclass(frozen=True)
class Said:
    """A spoken span as one sung syllable says it (the module's rules): the span (where it is, its text, and its word's
    language and hint), the word it is of, its pieces in the sung syllables it reaches (in order), and which of them is
    this syllable's (``at``)."""

    span: Word
    word: Word
    pieces: tuple[str, ...]
    at: int

    @property
    def whole(self) -> bool:
        """Whether the span is its whole word."""
        return (self.span.start, self.span.end) == (self.word.start, self.word.end)

    def content(self) -> dict[str, Any]:
        """What the span says as a part is rendered from it (``line_content``): with a hint, also whether the hint says
        it (``whole``: a hint says its whole word only), so a mark moved over unsung letters is another input."""
        out: dict[str, Any] = {"text": self.span.text, "language": self.span.language, "pieces": list(self.pieces), "at": self.at}
        if self.span.hint is not None:
            out["hint"] = self.span.hint
            out["whole"] = self.whole
        return out


@dataclass(frozen=True)
class Segment:
    """A sung syllable's part in one phrase: its number in the fit (from 1), its role, the notes of it this phrase
    sings ([start tick, end tick, pitch, start s, end s] each), the spans it says, and of each note its number in the
    melody and the expression written for it (``core.expression``; None for none)."""

    syllable: int
    role: str
    notes: tuple[tuple[int, int, int, float, float], ...]
    said: tuple[Said, ...]
    numbers: tuple[int, ...]
    expression: tuple[dict[str, Any] | None, ...]


@dataclass(frozen=True)
class Phrase:
    """One phrase of a vocal track: its number (from 1) and its syllables' parts."""

    number: int
    segments: tuple[Segment, ...]

    @property
    def start(self) -> float:
        return self.segments[0].notes[0][3]

    @property
    def end(self) -> float:
        return self.segments[-1].notes[-1][4]


def _runs(reached: list[Any]) -> list[list[Any]]:
    """The runs of sung syllables one after another among the syllables a word reaches ((syllable, place) each)."""
    runs: list[list[Any]] = []
    for at, (syllable, place) in enumerate(reached):
        if not syllable.notes:
            continue
        if at == 0 or not reached[at - 1][0].notes:
            runs.append([])
        runs[-1].append((syllable, place))
    return runs


def phrases(lyrics: Fitted, times: TimeMap) -> list[Phrase]:
    """The phrases of current lyrics, in order; none when no syllable is sung. Never refused: what cannot be sung is
    said when it is rendered (``core.singing``)."""
    record, text = lyrics.record, lyrics.record["text"]
    places, end = [], 0
    for syllable in lyrics.syllables:
        places.append((end, end + len(syllable.text)))
        end += len(syllable.text)
    said: dict[int, list[Said]] = {syllable.number: [] for syllable in lyrics.syllables if syllable.notes}
    for word in words(record):
        reached = [(syllable, place) for syllable, place in zip(lyrics.syllables, places) if place[0] < word.end and place[1] > word.start]
        for run in _runs(reached):
            start, stop = max(word.start, run[0][1][0]), min(word.end, run[-1][1][1])
            span = Word(start, stop, text[start:stop], word.language, word.hint)
            pieces = tuple(text[max(start, a) : min(stop, b)] for _, (a, b) in run)
            for at, (syllable, _) in enumerate(run):
                said[syllable.number].append(Said(span, word, pieces, at))
    written, _ = directed(lyrics)
    groups: list[list[tuple[Any, Any, int]]] = []  # each phrase's (syllable, note, the note's number), in order
    for syllable in lyrics.syllables:
        for note, numbered in zip(syllable.notes, syllable.numbers):
            if not groups or note.start > groups[-1][-1][1].end:
                groups.append([])
            groups[-1].append((syllable, note, numbered))
    out: list[Phrase] = []
    for number, group in enumerate(groups, 1):
        segments = []
        parts: list[tuple[Any, list[Any], list[int]]] = []  # each syllable of the phrase with its notes in it, in order
        for syllable, note, numbered in group:
            if not parts or parts[-1][0] is not syllable:
                parts.append((syllable, [], []))
            parts[-1][1].append(note)
            parts[-1][2].append(numbered)
        for syllable, notes, numbers in parts:
            first, last = notes[0] is syllable.notes[0], notes[-1] is syllable.notes[-1]
            role = WHOLE if first and last else FIRST if first else LAST if last else MIDDLE
            placed = tuple((n.start, n.end, n.pitch, times.seconds(n.start), times.seconds(n.end)) for n in notes)
            segments.append(Segment(syllable.number, role, placed, tuple(said[syllable.number]), tuple(numbers), tuple(written.get(n) for n in numbers)))
        out.append(Phrase(number, tuple(segments)))
    return out


def spoken_language(span: Word) -> str | None:
    """The language a span is said in: the one it is written in, or for a hinted one written in none, that of its hint's
    first phoneme key that names one (``ko/a``: ``ko``). The engine is told it (``core.singing.job``)."""
    if span.language is not None or span.hint is None:
        return span.language
    return next((key.partition("/")[0] for key in span.hint.split() if "/" in key), None)


def sung_tempos(times: TimeMap, end: int) -> list[list[int]]:
    """The song's tempo from its start to ``end``, each change of it as [tick, microseconds a quarter note]."""
    out: list[list[int]] = []
    for tick, _, micros, _ in times.changes:
        if tick < end and (not out or out[-1][1] != micros):
            out.append([tick, micros])
    return out


def line_content(record: dict[str, Any], found: list[Phrase], times: TimeMap) -> dict[str, Any]:
    """What a vocal track (``record``, with its phrases ``found`` on the song's time ``times``) is rendered from (the
    module's rules)."""
    lexicons, pronunciation = record.get("lexicons", {}), record.get("pronunciation", {})
    spans = [said.span for phrase in found for segment in phrase.segments for said in segment.said]
    looked = dict.fromkeys(span.language for span in spans if span.hint is None)
    spoken = dict.fromkeys(spoken_language(span) for span in spans)
    return {
        "voice": record.get("voice"), "vocoder": record.get("vocoder"), "voice_color": record.get("voice_color"),
        "pronunciation": {language: pronunciation[language] for language in spoken if language in pronunciation},
        "lexicons": {language: lexicons[language] for language in looked if language in lexicons},
        "tempos": sung_tempos(times, found[-1].segments[-1].notes[-1][1]) if found else [],
        "phrases": [[{"role": s.role, "notes": [list(note[:3]) for note in s.notes], "said": [said.content() for said in s.said], **written_for(s)}
                     for s in phrase.segments] for phrase in found],
    }


def written_for(segment: Segment) -> dict[str, Any]:
    """The expression a segment's notes are written with, a place for each note, for what it is rendered from and for
    the engine alike (``core.singing.job``); nothing where none is written with any."""
    return {"expression": list(segment.expression)} if any(one is not None for one in segment.expression) else {}


def line_input(record: dict[str, Any], found: list[Phrase], times: TimeMap) -> str:
    """The identity of what a vocal track is rendered from (``line_content``): what its render and a render request are
    made for."""
    return sha256_hex(line_content(record, found, times))
