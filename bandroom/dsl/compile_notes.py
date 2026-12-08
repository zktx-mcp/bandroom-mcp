"""Compiler for ``notes`` clips: a list of notes, each with its position, pitch and length.

Clip shape::

    {"section": "A", "kind": "notes",
     "notes": [{"at": "1:1:0", "pitch": "C4", "dur": "4n", "vel": 90, "lyric": "la "}]}

``lyric`` is optional: the syllable sung on that note. End it with a space when
a word ends there, and with a newline when a line of the lyrics ends there.
``off_vel`` is optional: the note-off (release) velocity, 0-127.

A notes clip may also carry curves (``controls``, ``bend``, ``pressure``); see
``curves.py``.

A note starts inside its section but may run on into the sections after it;
it must end by the end of the song wherever the section appears (``room``).
Notes of the same pitch may overlap; the MIDI file keeps their starts and ends
in time order.
"""

from __future__ import annotations

from typing import Any

from bandroom.dsl.curves import parse_curves
from bandroom.dsl.parse import Grid, TimeSig, as_grid, parse_length, parse_pitch, parse_position
from bandroom.errors import BandroomError

COMPILER = "notes/1"
DEFAULT_VELOCITY = 90
MAX_LYRIC_CHARS = 32
CLIP_FIELDS = frozenset({"section", "kind", "notes", "controls", "bend", "pressure"})

# A compiled note: (start_tick, duration_ticks, pitch, velocity), start relative to the section.
Note = tuple[int, int, int, int]
# A sung syllable: (start_tick, duration_ticks, text), start relative to the section.
Lyric = tuple[int, int, str]


def compile_notes(clip: dict[str, Any], time_sig: TimeSig | Grid, section_ticks: int, *, room: int, where: str) -> list[Note]:
    """``section_ticks`` bounds where notes and curve points may sit; ``room`` bounds where notes may end."""
    unknown = set(clip) - CLIP_FIELDS
    if unknown:
        raise BandroomError(
            "COMPILE_ERROR",
            f"Unknown clip fields: {sorted(unknown)}",
            where=where,
            hint=f"A notes clip takes: {', '.join(sorted(CLIP_FIELDS))}. Curves go in 'controls' (a list), 'bend' and 'pressure'.",
        )
    notes = clip.get("notes")
    if not isinstance(notes, list):
        raise BandroomError(
            "COMPILE_ERROR", "A notes clip needs a 'notes' list", where=where, hint='Add "notes": [{"at": "1:1:0", "pitch": "C4", "dur": "4n"}].'
        )
    out: list[Note] = []
    for i, note in enumerate(notes):
        at = f"{where}.notes[{i}]"
        if not isinstance(note, dict):
            raise BandroomError(
                "COMPILE_ERROR",
                "Each note must be an object",
                where=at,
                hint='Write a note as {"at": "1:1:0", "pitch": "C4", "dur": "4n", "vel": 90}. The lists from get_state detail="notes" are for reading only.',
            )
        unknown = set(note) - {"at", "pitch", "dur", "vel", "off_vel", "lyric"}
        if unknown:
            raise BandroomError(
                "COMPILE_ERROR", f"Unknown note fields: {sorted(unknown)}", where=at, hint="Notes take at, pitch, dur, vel, off_vel and lyric."
            )
        if "off_vel" in note:
            off = note["off_vel"]
            if not isinstance(off, int) or isinstance(off, bool) or not 0 <= off <= 127:
                raise BandroomError(
                    "COMPILE_ERROR", f"off_vel must be an integer 0-127, got {off!r}", where=f"{at}.off_vel", hint="Use a whole number, or leave off_vel out."
                )
        if "lyric" in note:
            _check_lyric(note["lyric"], where=f"{at}.lyric")
        for key in ("at", "pitch", "dur"):
            if key not in note:
                raise BandroomError("COMPILE_ERROR", f"Note is missing '{key}'", where=at)
        start = parse_position(note["at"], time_sig, where=f"{at}.at")
        duration = parse_length(note["dur"], where=f"{at}.dur")
        pitch = parse_pitch(note["pitch"], where=f"{at}.pitch")
        velocity = note.get("vel", DEFAULT_VELOCITY)
        if not isinstance(velocity, int) or isinstance(velocity, bool) or not 1 <= velocity <= 127:
            raise BandroomError(
                "COMPILE_ERROR", f"Velocity must be an integer 1-127, got {velocity!r}", where=f"{at}.vel", hint="Round to a whole number from 1 to 127."
            )
        if start >= section_ticks:
            bars = as_grid(time_sig).bars_in(section_ticks)
            raise BandroomError(
                "COMPILE_ERROR",
                f"Note at {note['at']} starts after the end of the {bars}-bar section",
                where=at,
                hint="A note starts inside its section. Write a later note in the clip of the section where it starts.",
            )
        if start + duration > room:
            raise BandroomError(
                "COMPILE_ERROR",
                f"Note at {note['at']} lasting {note['dur']} runs past the end of the song",
                where=at,
                hint="A note may run on into the next sections, but it must end by the end of the song wherever this section plays. Shorten the note.",
            )
        out.append((start, duration, pitch, velocity))
    out.sort()
    parse_curves(clip, time_sig, section_ticks, where=where)  # a clip with a wrong curve is a wrong clip
    return out


def _check_lyric(text: Any, *, where: str) -> None:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_LYRIC_CHARS:
        raise BandroomError(
            "COMPILE_ERROR",
            f"A lyric must be 1-{MAX_LYRIC_CHARS} characters of text, got {text!r}",
            where=where,
            hint='Give one syllable per note, like "la". Add a trailing space to end a word and a newline to end a line.',
        )


def notes_lyrics(clip: dict[str, Any], time_sig: TimeSig | Grid, *, where: str) -> list[Lyric]:
    """The syllables of a notes clip, in time order. Notes without a lyric are skipped."""
    out: list[Lyric] = []
    for i, note in enumerate(clip.get("notes") or []):
        if isinstance(note, dict) and "lyric" in note:
            at = f"{where}.notes[{i}]"
            start = parse_position(note["at"], time_sig, where=f"{at}.at")
            out.append((start, parse_length(note["dur"], where=f"{at}.dur"), note["lyric"]))
    out.sort()
    return out


def notes_releases(clip: dict[str, Any], time_sig: TimeSig | Grid, *, where: str) -> dict[Note, list[int]]:
    """Release velocities of the notes that give one, by the compiled note.

    Notes of the same pitch may overlap, even start together, so the key is
    the whole note; identical notes keep their releases in clip order.
    """
    out: dict[Note, list[int]] = {}
    for i, note in enumerate(clip.get("notes") or []):
        if isinstance(note, dict) and "off_vel" in note:
            at = f"{where}.notes[{i}]"
            key = (
                parse_position(note["at"], time_sig, where=f"{at}.at"),
                parse_length(note["dur"], where=f"{at}.dur"),
                parse_pitch(note["pitch"], where=f"{at}.pitch"),
                note.get("vel", DEFAULT_VELOCITY),
            )
            out.setdefault(key, []).append(note["off_vel"])
    return out
