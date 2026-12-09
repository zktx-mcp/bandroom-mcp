"""Compiler for ``notes`` clips: a list of notes, each with its position, pitch and length.

Clip shape::

    {"section": "A", "kind": "notes",
     "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90, "lyric": "la "}]}

``lyric`` is optional: the syllable sung on that note. End it with a space when
a word ends there, and with a newline when a line of the lyrics ends there.
``release_velocity`` is optional: the note-off (release) velocity, 0-127, 64 when left out.

A notes clip may also carry automation (``controllers``, ``bend``, ``pressure``,
``key_pressure``, ``parameters``); see ``automation.py``.

A note starts inside its section but may run on into the sections after it;
it must end by the end of the song wherever the section plays (``room``).
Notes of the same pitch may overlap; the MIDI file keeps their starts and ends
in time order.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from bandroom.dsl.parse import Grid, TimeSig, as_grid, parse_duration, parse_pitch, parse_position
from bandroom.errors import BandroomError

COMPILER = "notes/1"
DEFAULT_VELOCITY = 90
# A note's release velocity when it gives none: 64, what the MIDI specification asks of a keyboard that does not sense one.
DEFAULT_RELEASE_VELOCITY = 64
MAX_LYRIC_CHARS = 32
CLIP_FIELDS = frozenset({"section", "kind", "notes", "controllers", "bend", "pressure", "key_pressure", "parameters"})


class Note(NamedTuple):
    """A compiled note. Its first four fields are what the note sounds like, and what a clip's hash covers."""

    start: int  # tick, from the section start
    duration: int  # ticks
    pitch: int
    velocity: int
    release_velocity: int = DEFAULT_RELEASE_VELOCITY
    lyric: str | None = None  # the syllable sung on it


def compile_notes(clip: dict[str, Any], grid: TimeSig | Grid, section_ticks: int, *, room: int, where: str) -> list[Note]:
    """``section_ticks`` bounds where notes and curve points may sit; ``room`` bounds where notes may end."""
    unknown = set(clip) - CLIP_FIELDS
    if unknown:
        raise BandroomError(
            "COMPILE_ERROR",
            f"Unknown clip fields: {sorted(unknown)}",
            where=where,
            hint=f"A notes clip takes: {', '.join(sorted(CLIP_FIELDS))}. Automation goes in 'controllers', 'key_pressure' and 'parameters' (lists of curves), 'bend' and 'pressure'.",
        )
    notes = clip.get("notes")
    if not isinstance(notes, list):
        raise BandroomError(
            "COMPILE_ERROR", "A notes clip needs a 'notes' list", where=where, hint='Add "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}].'
        )
    out: list[Note] = []
    for i, note in enumerate(notes):
        at = f"{where}.notes[{i}]"
        if not isinstance(note, dict):
            raise BandroomError(
                "COMPILE_ERROR",
                "Each note must be an object",
                where=at,
                hint='Write a note as {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}. The lists from get_state detail="notes" are for reading only.',
            )
        unknown = set(note) - {"position", "pitch", "duration", "velocity", "release_velocity", "lyric"}
        if unknown:
            raise BandroomError(
                "COMPILE_ERROR", f"Unknown note fields: {sorted(unknown)}", where=at, hint="Notes take position, pitch, duration, velocity, release_velocity and lyric."
            )
        if "release_velocity" in note:
            off = note["release_velocity"]
            if not isinstance(off, int) or isinstance(off, bool) or not 0 <= off <= 127:
                raise BandroomError(
                    "COMPILE_ERROR", f"release_velocity must be an integer 0-127, got {off!r}", where=f"{at}.release_velocity", hint="Use a whole number, or leave release_velocity out."
                )
        if "lyric" in note:
            _check_lyric(note["lyric"], where=f"{at}.lyric")
        for key in ("position", "pitch", "duration"):
            if key not in note:
                raise BandroomError("COMPILE_ERROR", f"Note is missing '{key}'", where=at)
        start = parse_position(note["position"], grid, where=f"{at}.position")
        duration = parse_duration(note["duration"], where=f"{at}.duration")
        pitch = parse_pitch(note["pitch"], where=f"{at}.pitch")
        velocity = note.get("velocity", DEFAULT_VELOCITY)
        if not isinstance(velocity, int) or isinstance(velocity, bool) or not 1 <= velocity <= 127:
            raise BandroomError(
                "COMPILE_ERROR", f"Velocity must be an integer 1-127, got {velocity!r}", where=f"{at}.velocity", hint="Round to a whole number from 1 to 127."
            )
        if start >= section_ticks:
            bars = as_grid(grid).bars_in(section_ticks)
            raise BandroomError(
                "COMPILE_ERROR",
                f"Note at {note['position']} starts after the end of the {bars}-bar section",
                where=at,
                hint="A note starts inside its section. Write a later note in the clip of the section where it starts.",
            )
        if start + duration > room:
            raise BandroomError(
                "COMPILE_ERROR",
                f"Note at {note['position']} lasting {note['duration']} runs past the end of the song",
                where=at,
                hint="A note may run on into the next sections, but it must end by the end of the song wherever this section plays. Shorten the note.",
            )
        out.append(Note(start, duration, pitch, velocity, note.get("release_velocity", DEFAULT_RELEASE_VELOCITY), note.get("lyric")))
    return sorted(out, key=lambda n: n[:4])  # identical notes keep their clip order


def _check_lyric(text: Any, *, where: str) -> None:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_LYRIC_CHARS:
        raise BandroomError(
            "COMPILE_ERROR",
            f"A lyric must be 1-{MAX_LYRIC_CHARS} characters of text, got {text!r}",
            where=where,
            hint='Give one syllable per note, like "la". Add a trailing space to end a word and a newline to end a line.',
        )
