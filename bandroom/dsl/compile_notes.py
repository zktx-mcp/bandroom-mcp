"""Compiler for ``notes`` clips: a list of notes, each with its position, pitch and length.

Clip shape::

    {"section": "A", "kind": "notes",
     "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90, "lyric": "la "}]}

``lyric`` is optional: the note lyric, text the MIDI file carries on that note
(no voice sings it; words a voice sings are lyrics, ``core/lyrics.py``). End it
with a space when a word ends there, and with a newline when a line ends there.
``release_velocity`` is optional: the note-off (release) velocity, 0-127, 64 when left out.
``tick_order`` and ``end_tick_order`` are optional: the order of the note's start and of its end among what the track
sends at their ticks, 0 when left out. A note of duration 0 ends at the tick it starts at, after its own start.
``port`` and ``channel`` are optional: the MIDI port and the channel the note goes to, each the track's own when left out.

A notes clip may also carry automation (``controllers``, ``bend``, ``key_bend``,
``pressure``, ``key_pressure``, ``parameters``); see ``automation.py``.

A note starts inside its section but may run on into the sections after it;
what runs past the end of the song is cut there when it plays (``placed.py``).
A note whose position the section does not have now (it was shortened, or a bar
got fewer beats) is kept but not played (``NotPlayedError``).
Notes of the same pitch may overlap or start together; each plays as stored.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from bandroom.dsl.clip_fields import CLIP_FIELDS, CURVE_FIELDS, FOLLOWS, ROUTE_FIELDS, Route
from bandroom.dsl.parse import TICK_ORDER, Grid, parse_duration, parse_pitch, parse_route, parse_tick_order, section_tick
from bandroom.core.tool_input import refuse_unknown
from bandroom.errors import BandroomError, NotPlayedError, require_whole
from bandroom.midi.numbers import DATA_BYTE_MAX, DATA_BYTE_MIN, NEUTRAL_RELEASE_VELOCITY

COMPILER = "notes/1"
DEFAULT_VELOCITY = 90
MIN_VELOCITY = 1  # the softest note: a note-on of velocity 0 is read as a note-off
NOTE_FIELDS = ("position", "pitch", "duration", "velocity", "release_velocity", "lyric", "tick_order", "end_tick_order", *ROUTE_FIELDS)


class Place(NamedTuple):
    """Where something is in a clip: a note (``field`` "notes", its index), or a point of a curve (the curve's field,
    its index in that list, and the point's index)."""

    field: str
    index: int
    point: int | None = None

    @property
    def path(self) -> str:
        """As the clip's JSON reads it: "notes[3]", "controllers[0].points[2]", "bend[0].points[1]"."""
        at = f"{self.field}[{self.index}]"
        return at if self.point is None else f"{at}.points[{self.point}]"


class Note(NamedTuple):
    """A compiled note. Its first four fields are what the note sounds like, and what a clip's hash covers."""

    start: int  # tick, from the section start
    duration: int  # ticks
    pitch: int
    velocity: int
    release_velocity: int = NEUTRAL_RELEASE_VELOCITY
    lyric: str | None = None  # its note lyric
    index: int = 0  # index of the authored note
    tick_order: int = TICK_ORDER  # the order of its start, and of its end, among what the track sends at their ticks
    end_tick_order: int = TICK_ORDER
    route: Route = FOLLOWS  # the port and channel it names


def _quoted(names: tuple[str, ...]) -> str:
    """Names as a sentence lists them: 'a', 'b' and 'c'."""
    quoted = [repr(name) for name in names]
    return " and ".join([", ".join(quoted[:-1]), quoted[-1]] if len(quoted) > 1 else quoted)


# Where a clip's automation goes, as the hint for an unknown clip field says it.
_AUTOMATION_FIELDS = f"{_quoted(CURVE_FIELDS)}, each a list of curves"


def compile_notes(clip: dict[str, Any], grid: Grid, section_ticks: int, *, where: str) -> tuple[list[Note], list[tuple[Place, NotPlayedError]]]:
    """The notes that start inside the section (``section_ticks`` long), and the ones kept but not played: each by its
    place in the clip with the error a write of it gives."""
    refuse_unknown(
        clip, CLIP_FIELDS, "COMPILE_ERROR", "clip fields", where=where,
        hint=f"A notes clip takes: {', '.join(sorted(CLIP_FIELDS))}. Automation goes in {_AUTOMATION_FIELDS}.",
    )
    notes = clip.get("notes")
    if not isinstance(notes, list):
        raise BandroomError(
            "COMPILE_ERROR", "A notes clip needs a 'notes' list", where=where, hint='Add "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}].'
        )
    out: list[Note] = []
    kept: list[tuple[Place, NotPlayedError]] = []
    for i, note in enumerate(notes):
        at = f"{where}.notes[{i}]"
        if not isinstance(note, dict):
            raise BandroomError(
                "COMPILE_ERROR",
                "Each note must be an object",
                where=at,
                hint='Write a note as {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}. The lists from get_state detail="notes" are for reading only.',
            )
        refuse_unknown(note, NOTE_FIELDS, "COMPILE_ERROR", "note fields", where=at, hint=f"Notes take {', '.join(NOTE_FIELDS)}.")
        if "release_velocity" in note:
            off = note["release_velocity"]
            require_whole(off, DATA_BYTE_MIN, DATA_BYTE_MAX, "COMPILE_ERROR", "release_velocity", where=f"{at}.release_velocity", hint="Leave release_velocity out for the usual release.")
        if "lyric" in note:
            _check_lyric(note["lyric"], where=f"{at}.lyric")
        for key in ("position", "pitch", "duration"):
            if key not in note:
                raise BandroomError("COMPILE_ERROR", f"Note is missing '{key}'", where=at)
        duration = parse_duration(note["duration"], where=f"{at}.duration")
        pitch = parse_pitch(note["pitch"], where=f"{at}.pitch")
        velocity = note.get("velocity", DEFAULT_VELOCITY)
        require_whole(velocity, MIN_VELOCITY, DATA_BYTE_MAX,"COMPILE_ERROR", "velocity", where=f"{at}.velocity")
        route = parse_route(note, code="COMPILE_ERROR", where=at)
        order = parse_tick_order(note.get("tick_order"), code="COMPILE_ERROR", where=f"{at}.tick_order")
        # a note that lasts no time ends right after its own start, wherever that goes
        end_order = order if duration == 0 and note.get("end_tick_order") is None else parse_tick_order(note.get("end_tick_order"), code="COMPILE_ERROR", where=f"{at}.end_tick_order")
        if duration == 0 and end_order < order:
            raise BandroomError("COMPILE_ERROR", f"A note of duration 0 cannot end (end_tick_order {end_order}) before it starts (tick_order {order})", where=f"{at}.end_tick_order",
                                hint="Leave end_tick_order out to end it right after its start, or give the note a duration.")
        try:
            start, inside = section_tick(note["position"], grid, section_ticks, where=f"{at}.position")
            if not inside:
                raise NotPlayedError(
                    "COMPILE_ERROR",
                    f"Note at {note['position']} starts after the end of the {grid.bars_in(section_ticks)}-bar section",
                    where=at,
                    hint="A note starts inside its section. Write a later note in the clip of the section where it starts.",
                )
        except NotPlayedError as exc:
            kept.append((Place("notes", i), exc))
            continue
        out.append(Note(start, duration, pitch, velocity, note.get("release_velocity", NEUTRAL_RELEASE_VELOCITY), note.get("lyric"), i, order, end_order, route))
    return sorted(out, key=lambda n: n[:3]), kept  # notes of one start, length and pitch keep their clip order


def _check_lyric(text: Any, *, where: str) -> None:
    if not isinstance(text, str):  # any text a lyric event carries, kept whole
        raise BandroomError(
            "COMPILE_ERROR",
            f"A lyric must be text (leave it out for none), got {text!r}",
            where=where,
            hint='Give one syllable per note, like "la". Add a trailing space to end a word and a newline to end a line.',
        )
