"""A track's notes placed on the song's timeline, with the clip each comes from.

A clip's notes start inside its section and may ring on into the sections
after it, so the notes heard in a stretch of the song can come from an earlier
section's clip. This is where that is worked out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.core.state import section_grid, section_layout, section_room
from bandroom.dsl.compile import compile_clip


@dataclass(frozen=True)
class PlacedNote:
    start: int  # tick in the song
    end: int  # tick in the song
    pitch: int
    section: str  # the section whose clip holds the note
    index: int  # which occurrence of the section in the song (layout index)
    at: int  # start tick inside the section


def placed_notes(state: dict[str, Any], track_name: str) -> list[PlacedNote]:
    """Every note of the track at every occurrence of its sections, in time order."""
    clips = state["clips"].get(track_name, {})
    compiled: dict[str, list[tuple[int, int, int, int]]] = {}
    out: list[PlacedNote] = []
    for occurrence in section_layout(state):
        entry = clips.get(occurrence.name)
        if entry is None:
            continue
        if occurrence.name not in compiled:
            compiled[occurrence.name], _ = compile_clip(
                entry["clip"], section_grid(state, occurrence.name), occurrence.ticks, room=section_room(state, occurrence.name), where=f"{track_name}@{occurrence.name}"
            )
        for start, duration, pitch, _ in compiled[occurrence.name]:
            out.append(PlacedNote(occurrence.start_tick + start, occurrence.start_tick + start + duration, pitch, occurrence.name, occurrence.index, start))
    out.sort(key=lambda n: (n.start, n.end, n.pitch))
    return out


def nested_overlap(notes: list[PlacedNote]) -> tuple[PlacedNote, PlacedNote] | None:
    """The first pair (outer, inner) of same-pitch notes where the inner starts later and ends sooner.

    MIDI cannot tell such a pair from two other notes: a Note Off ends the
    earliest note of its pitch still sounding, so the inner note's end would
    cut the outer one. Overlaps whose notes end in the order they start are fine.
    """
    longest: dict[int, PlacedNote] = {}  # per pitch, the note reaching furthest among those that started earlier
    pending: dict[int, list[PlacedNote]] = {}  # notes starting at the current tick, not yet counted as earlier
    current = None
    for note in notes:
        if note.start != current:
            for pitch, group in pending.items():
                for other in group:
                    if pitch not in longest or other.end > longest[pitch].end:
                        longest[pitch] = other
            pending, current = {}, note.start
        outer = longest.get(note.pitch)
        if outer is not None and note.end < outer.end:
            return outer, note
        pending.setdefault(note.pitch, []).append(note)
    return None
