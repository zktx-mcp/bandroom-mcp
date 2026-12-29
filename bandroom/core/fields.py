"""Checks of single values that the rules of several changes share (``core.rules``, ``core.structure``)."""

from __future__ import annotations

from typing import Any

from bandroom.core.keys import KEYS
from bandroom.core.matching import OneForOne
from bandroom.core.state import role_of
from bandroom.errors import require, require_whole
from bandroom.export.tempo import METRONOME, fits_midi
from bandroom.midi.numbers import BYTE_MAX

# `unset` also takes away whole lists of things placed in the sections (state.SONG_PLACED, TRACK_PLACED), what is kept but not played included.
UNSET_LISTS = "A list given as [] is emptied where the song plays; unset takes the whole list away, what is kept but not played included."


def require_role(state: dict[str, Any], author: str, allowed: tuple[str, ...], action: str) -> None:
    """Only the main agent and the people in ``allowed`` (the person, the system) make this change (NOT_MAIN)."""
    role = role_of(state, author)
    require(role == "main" or role in allowed, "NOT_MAIN", f"{author} ({role}) may not {action}", hint="Ask the main agent to do this.")


def one_of(value: Any, names: Any) -> bool:
    """One of these names (a list or an object given as the name is none of them)."""
    return isinstance(value, str) and value in names


def unset_names(value: Any, allowed: tuple[str, ...], *, code: str, hint: str, given: dict[str, Any] | None = None, where: str = "unset") -> list[str]:
    """What ``unset`` names, for every tool that takes it: names from ``allowed``. With ``given``, none may also be
    given a new value in the same call."""
    if value is None:
        return []
    require(isinstance(value, list) and all(one_of(name, allowed) for name in value), code, f"'unset' takes a list of: {', '.join(allowed)}", where=where, hint=hint)
    both = [name for name in value if given is not None and given.get(name) is not None]
    require(not both, code, f"{', '.join(both)} cannot be set and unset at once", where=where, hint="Give the new value alone, or unset alone.")
    return sorted(set(value))


def taken_back(given: list[Any], kept: list[Any]) -> list[bool]:
    """The one rule of a whole write over what is kept but not played, for lists and clips alike: a part given (each by
    what it is) that is a kept part is that part sent back as read, one for one; the kept parts not sent back stay.
    Gives, for each part given, whether it is a kept one sent back."""
    matcher = OneForOne((part, n) for n, part in enumerate(kept))
    return [matcher.take(part)[0] for part in given]


def given_name(value: Any, *, code: str, what: str, where: str) -> str:
    """A track's or section's name: any text but empty, kept whole. Tools call the track or section by it."""
    require(isinstance(value, str) and value != "", code, f"A {what} needs a name, got {value!r}", where=where, hint="Any text but empty: Piano, Lead Vox, Verse 1.")
    return value


def text_value(value: Any, where: str, *, hint: str = "Use unset to take a name or copyright away, or an empty list to remove markers, cue points or texts.") -> str:
    """Text carried by a MIDI meta event: copyright, marker, cue point, text, program or device name. Any text, kept whole:
    a meta event may carry an empty one."""
    require(isinstance(value, str), "BAD_META", f"'{where}' must be text", where=where, hint=hint)
    return value


def bpm_value(value: Any, where: str) -> int | float:
    require(
        fits_midi(value),
        "BAD_TEMPO",
        f"bpm must be a number a MIDI file's tempo can hold, from about 3.58 to 60,000,000, got {value!r}",
        where=where,
        hint="bpm is quarter notes per minute.",
    )
    return value


def key_value(value: Any, where: str) -> str:
    require(value in KEYS, "BAD_KEY", f"Unknown key {value!r}", where=where, hint=f"Use one of: {' '.join(KEYS)}.")
    return value


def metronome(value: Any, *, where: str) -> dict[str, int]:
    """What a time signature event says of the metronome click (``tempo.METRONOME``): either number, or both."""
    takes = " and ".join(METRONOME)
    require(isinstance(value, dict) and bool(value) and set(value) <= METRONOME.keys(), "BAD_TIME_SIG", f"'metronome' takes {takes}, either or both", where=where,
            hint='For example {"clocks_per_click": 36} for a click every dotted quarter note; a quarter note is 24 clocks. A number left out keeps what holds without it.')
    for name, number in value.items():
        require_whole(number, 0, BYTE_MAX, "BAD_TIME_SIG", name, where=f"{where}.{name}")
    return dict(value)
