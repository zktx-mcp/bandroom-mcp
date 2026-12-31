"""A vocal track rendered whole by the singing engine: what the engine is given, and what is kept of what it gives back.

The engine is OpenUtau, in the build this Bandroom sings with (``build``), run as a process of its own by the open
studio's server (``engine/vocal.py``) when the person presses Sing (or chooses to render before Play), or when a sing
request of an agent the studio claimed asks. It says the words, times the sounds, predicts the pitch and
makes the voice; Bandroom decides what is sung (the words,
their fit and the notes), with which of the person's files, and what becomes of the result. The render a vocal track
keeps is the one it plays (``core.vocals``), whatever changes after it; Play and the common audio output an AI listens to
mix it there, and the MIDI file does not have it.

What is rendered (``line``): a vocal track's words fitted to its guide's melody as it is now (``core.lyrics``:
current), naming a voice, with their phrases and the input they are rendered from
(``core.phrases.line_input``). The voicebank's type decides whether a vocoder is needed: a DiffSinger one is refused by
the engine without one, a Classic UTAU one is sung without, and one the track names is not used. Every render asked for is made, the same input as the kept render's included: the
person decides when to render again.

What the engine is given (``job``): the tempo, each sung syllable's part with its notes and the spans it says, the folders
of the voice and any vocoder, the voice color, and for each language the method that says it with the data it needs, and
its lexicon. How a span is said is the engine's, in this order: its word's hint, when the span is the whole word (a hint
says all of its word: a span that is part of it is refused); the lexicon the track names for its language; the engine's
method for that language, with the voice's dictionary of it. What it cannot say or sing it refuses, naming the syllables
(CANNOT_SING, ``refused``). With them goes the expression written for the notes sung (``core.expression``), as written:
the engine applies it by its own controls (``engine/vocal/Expression.cs``), and refuses before it sings, naming the
notes, what the voice, the vocoder or the renderer is known not to take, so a render never leaves out what was asked for
without a word and the one kept stays. A value that asks for what is sung without it is never refused.

A render is one waveform from the song's start, at the engine's rate, kept with what it was made with (``provenance``:
the engine and its renderer, the choices used, and what was read by SHA-256, each under the choice it belongs to:
voice, vocoder, a language's dictionary, pronunciation data and lexicon; a Classic voice's recordings and settings as
one, its folder) and what was sung (``evidence``;
``core.vocals.given`` tells it). For its part apart from it, the files of each choice the part was rendered with are kept
(``known``: the newest of each choice, kept when another render takes this one's place). The files a new render would be
made with that the part was rendered with otherwise, with the choice the track names now, are said before it is made
(``changed_from``), so a render made with other files never silently takes the place of one the person chose: the person
confirms first.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from bandroom.core.expression import COLORS, CURVES, FIXED
from bandroom.core.lyrics import CURRENT, fitted, vocal_named
from bandroom.core.phrases import Phrase, Said, line_content, line_input, phrases, spoken_language, sung_tempos, written_for
from bandroom.dsl.parse import Grid, format_position, tick_number
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.tempo import TimeMap, time_map
from bandroom.jsonutil import canonical_json, sha256_hex

SAMPLE_BYTES = 4  # a sample as the engine writes it and the work keeps it: float32, little-endian


@dataclass(frozen=True)
class Line:
    """A vocal track to render: its name as the song keeps it, what it holds, its id (what the render is kept by), its
    phrases, the identity of what they are rendered from (``core.phrases.line_input``), and the song's time and bars."""

    name: str
    record: dict[str, Any]
    track: int
    phrases: tuple[Phrase, ...]
    input: str
    times: TimeMap
    bars: Grid


def cannot(message: str, *, where: str | None = None, hint: str | None = None) -> BandroomError:
    return BandroomError("CANNOT_SING", message, where=where, hint=hint or "Nothing was sung. The lyrics and their fit are as written.")


def line(state: dict[str, Any], given: Any) -> Line:
    """The vocal track ``given`` names, to sing: its words fitted to its guide's melody as it is now, naming a
    voice, with a note sung, and every sung syllable saying something the engine can be told (``_sayable``)."""
    name, record = vocal_named(state, given)
    decided = sending(state)  # one decision for the fit and the time map
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    if "text" not in record:
        raise cannot(f"{name} has no lyrics", where="text",
                     hint="Nothing was sung. A vocal track is rendered from its lyrics fitted to the melody it follows (write_lyrics writes both).")
    if lyrics.state != CURRENT:
        raise cannot(f"The lyrics of {name} are not fitted to their guide's melody as it is now", where="fit",
                     hint="Nothing was sung; the lyrics are as written. A render needs them fitted to that melody as it is now (write_lyrics writes the fit).")
    if "voice" not in record:
        raise cannot(f"{name} names no voice", where="voice",
                     hint="Nothing was sung. A render needs the voicebank it is sung with (get_voices lists them; set_track names one).")
    times = time_map(state, decided.layout)
    found = phrases(lyrics, times)
    if not found:
        raise cannot("No syllable of these lyrics is sung: none has notes", where="fit.syllables")
    _sayable(name, found)
    _render_timing(name, found, times)
    return Line(name, record, record["id"], tuple(found), line_input(record, found, times), times, decided.layout.song_grid)


def _render_timing(name: str, found: list[Phrase], times: TimeMap) -> None:
    """The installed vocal bridge takes integral note and curve ticks and casts tempo ticks to integers.
    Check just the requested sung input before starting or queuing either Studio or MCP synthesis."""
    def check(tick, what, where):
        if tick_number(tick).denominator != 1:
            raise cannot(f"{name}: {what} at {tick} ticks. Bandroom's singing engine connection requires whole ticks.",
                         where=where, hint="The score and any recording are unchanged. Change the timing only if the creator wants that.")

    for phrase in found:
        for segment in phrase.segments:
            for number, note, settings in zip(segment.numbers, segment.notes, segment.expression):
                check(note[0], f"note {number} starts", "fit")
                check(note[1], f"note {number} ends", "fit")
                if settings:
                    lines = [value for key, value in settings.items() if key in CURVES]
                    lines.extend(settings.get(COLORS, {}).values())
                    lines.extend(settings.get(FIXED, []))
                    for points in lines:
                        if isinstance(points, list):
                            for offset, _ in points:
                                check(offset, f"note {number} has an expression point", "expression")
    for tick, _ in sung_tempos(times, found[-1].segments[-1].notes[-1][1]):
        check(tick, "the tempo changes", "tempo")


def _sayable(name: str, found: list[Phrase]) -> None:
    """Refused, naming every one, when a sung syllable says nothing, or says a span no way is given to say: one with no
    language and no hint, or part of a word whose hint says all of it."""
    missing: dict[int, str] = {}  # by the span's place, or the syllable's number below zero: each said once
    for phrase in found:
        for segment in phrase.segments:
            if not segment.said:
                missing[-segment.syllable] = f"syllable {segment.syllable} is sung and says nothing: no word is in it"
            for said in segment.said:
                why = _unsayable(said)
                if why is not None:
                    missing[said.span.start] = f"{said.span.text!r}: {why}"
    if missing:
        raise cannot(f"Words of {name}'s lyrics that cannot be said: {'; '.join(missing.values())}", where="text",
                     hint="Nothing was rendered; the lyrics are as written. A word is said by the language it is written in, or by a hint (the "
                          "voicebank's phoneme keys) covering all of it.")


def _unsayable(said: Said) -> str | None:
    if said.span.hint is not None:
        return None if said.whole else f"its hint says all of {said.word.text!r}, and only this part of it is sung"
    return None if said.span.language is not None else "no language is written for it, and it has no hint"


def job(line: Line) -> dict[str, Any]:
    """What the engine is given of ``line`` (``engine/vocal/Program.cs`` Job): all but the folders of this computer."""
    spans: dict[int, int] = {}  # a span's number, by its place
    content = line_content(line.record, list(line.phrases), line.times)
    return {
        "voice": content["voice"], "vocoder": content["vocoder"], "color": content["voice_color"],
        "pronunciation": content["pronunciation"], "lexicons": content["lexicons"],
        "tempos": [[tick, 60_000_000 / micros] for tick, micros in content["tempos"]],
        "phrases": [[{
            "syllable": segment.syllable, "role": segment.role, "notes": [[int(start), int(end), pitch] for start, end, pitch, *_ in segment.notes],
            "said": [{"span": spans.setdefault(said.span.start, len(spans)), "text": said.span.text, "pieces": list(said.pieces), "at": said.at,
                      "language": spoken_language(said.span), "hint": said.span.hint} for said in segment.said],
            **written_for(segment),
        } for segment in phrase.segments] for phrase in line.phrases],
    }


def _numbers(line: Line) -> dict[int, int]:
    """Each sung note's number in the melody, by the tick it starts at: the engine tells of a note by its start, and a
    vocal starts one note at a time."""
    return {note[0]: number for phrase in line.phrases for segment in phrase.segments for note, number in zip(segment.notes, segment.numbers)}


def refused(line: Line, message: str, syllables: list[int], notes: list[int], words: list[list[int]]) -> BandroomError:
    """The engine's refusal of ``line``, as it said it, with the syllables it names (their numbers in the fit) and the
    notes whose expression it names (by the tick each starts at; their numbers in the melody), and where each starts,
    for whoever reads it to find them. ``words``: of those notes, each that goes on with a word the engine sings over
    several, with the note that word begins on, where its sounds are written."""
    starts: dict[int, int] = {}
    for phrase in line.phrases:
        for segment in phrase.segments:
            starts.setdefault(segment.syllable, segment.notes[0][0])
    numbers = _numbers(line)
    told = _places("Syllable", [(number, starts[number]) for number in dict.fromkeys(syllables) if number in starts], line.bars) \
        + _places("Note", [(numbers[tick], tick) for tick in dict.fromkeys(notes) if tick in numbers], line.bars) \
        + "".join(f" Note {numbers[tick]} goes on with the word note {numbers[first]} begins." for tick, first in words)
    hint = "Nothing was sung, and the render kept stays. The expression is as written: write_expression changes it or takes it away." if notes else None
    return cannot(f"{line.name}: {message.rstrip('.')}.{told}", where="expression" if notes else "track", hint=hint)


def _places(what: str, named: list[tuple[int, int]], bars: Grid) -> str:
    places = [f"{number} (at {format_position(tick, bars)})" for number, tick in named]
    return f" {what}{'' if len(places) == 1 else 's'} {', '.join(places)}." if places else ""


# --- what a render was made with --------------------------------------------------------------------------------------


def _chosen(record: dict[str, Any], choice: str) -> Any:
    """What the track names for ``choice``, as the engine tells a file's choice (``engine/vocal/Files.cs``): the voice
    (its own files, and its dictionary of a language), the vocoder, or a language's pronunciation data or lexicon."""
    kind, _, language = choice.partition(" ")
    if kind == "pronunciation":
        return record["pronunciation"][language]["data"]
    if kind == "lexicon":
        return record["lexicons"][language]
    return record["vocoder" if kind == "vocoder" else "voice"]


def known(record: dict[str, Any], build: str, files: list[dict[str, str]]) -> dict[str, str]:
    """What a render of the vocal track ``record`` by the engine ``build`` with ``files`` ({choice, path, sha256} each)
    is made with, as the work keeps it for the track apart from the render (``engine/work.mjs`` store: each fact in
    place of the track's fact of that name): the engine, and the files of each choice ({path: SHA-256}) under what the
    track names for it."""
    by_choice: dict[str, dict[str, str]] = {}
    for file in files:
        by_choice.setdefault(file["choice"], {})[file["path"]] = file["sha256"]
    return {canonical_json(["engine"]): canonical_json(build),
            **{canonical_json([choice, _chosen(record, choice)]): canonical_json(held) for choice, held in by_choice.items()}}


def changed_from(now: dict[str, str], was: dict[str, str]) -> list[str] | None:
    """What a new render would be made with (``now``: ``known``) that the part was rendered with otherwise (``was``:
    ``core.vocals.Vocal.known``, whatever render it keeps now, played or not): each file of a choice that changed, is
    gone or is new since, and the engine. A choice the part was never rendered with has nothing to compare: one named
    anew is the track's new choice and is not told. None when nothing differs. Which render plays is not decided here."""
    told = []
    for name, value in now.items():
        if was.get(name, value) == value:
            continue
        before, after = json.loads(was[name]), json.loads(value)
        if not isinstance(after, dict):
            told.append(f"the engine ({before} before, {after} now)")
            continue
        for path in sorted({*before, *after}):
            if before.get(path) != after.get(path):
                told.append(path if path in before and path in after else f"{path} ({'not there now' if path in before else 'not there before'})")
    return told or None


def kept(line: Line, build: str, files: list[dict[str, str]], result: dict[str, Any], waveform: bytes) -> dict[str, Any]:
    """The render the work keeps for ``line``, sung by the engine ``build`` with ``files``: the engine's ``result`` (its
    rate and samples, how it sang and what) and its ``waveform`` (ENGINE_FAILED when that is not the samples it told of).
    Its ``identity`` is of what it was made from and with; the waveform's own is its SHA-256."""
    if len(waveform) != result["samples"] * SAMPLE_BYTES or not waveform:
        raise BandroomError("ENGINE_FAILED", f"The singing engine told of {result['samples']} samples and wrote {len(waveform)} bytes",
                            hint="Nothing was kept. Sing again.")
    content, record = line_content(line.record, list(line.phrases), line.times), line.record
    provenance = {
        "engine": build, "renderer": result["renderer"], "voice": record["voice"], "vocoder": result["vocoder"],  # null: sung without one
        "pronunciation": content["pronunciation"], "lexicons": content["lexicons"], "files": files,
    }
    return {
        "track": line.track, "input": line.input, "identity": sha256_hex([line.input, provenance]),
        "rate": result["rate"], "length": result["samples"], "sha256": hashlib.sha256(waveform).hexdigest(),
        "provenance": provenance, "known": known(record, build, files),
        "evidence": {**{key: result[key] for key in ("methods", "color", "pitch", "remarks")}, **_as_sung(line, result)},
    }


def _as_sung(line: Line, result: dict[str, Any]) -> dict[str, Any]:
    """What the engine tells of the notes it sang, by their numbers in the melody the track is fitted to (``melody``):
    each phrase's sounds, and the expression it was given, each note written with any as [number, start (s), what is
    written, the lines of the score sung there], with the settings of the voice and its vocoder that say a model takes a
    control written (``switches``)."""
    numbers = _numbers(line)
    out: dict[str, Any] = {"melody": line.record["fit"]["melody"],
                           "phrases": [[[*row[:5], numbers.get(row[5]), *row[6:]] for row in phrase] for phrase in result["phrases"]]}
    written = [(note, number, one) for phrase in line.phrases for segment in phrase.segments
               for note, number, one in zip(segment.notes, segment.numbers, segment.expression) if one is not None]
    if written:
        made = result["expression"]
        lines = {tick: drawn for tick, drawn in made["lines"]}
        out["expression"] = {"switches": made["switches"], "notes": [[number, note[3], one, lines.get(note[0], {})] for note, number, one in written]}
    return out
