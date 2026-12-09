"""A track's notes placed on the song's timeline, with the clip each comes from.

A clip's notes start inside its section and may ring on into the sections
after it, so the notes heard in a stretch of the song can come from an earlier
section's clip. This is where that is worked out.
"""

from __future__ import annotations

from dataclasses import dataclass

from bandroom.core.layout import Layout, Occurrence
from bandroom.dsl.compile import Compiled
from bandroom.dsl.compile_notes import Note


@dataclass(frozen=True)
class PlacedNote:
    note: Note  # as its clip compiles it, timed from the start of its section
    occurrence: Occurrence  # the occurrence of the section whose clip holds the note

    @property
    def start(self) -> int:
        """Tick in the song."""
        return self.occurrence.start_tick + self.note.start

    @property
    def end(self) -> int:
        return self.start + self.note.duration

    @property
    def pitch(self) -> int:
        return self.note.pitch


def placed_notes(layout: Layout, compiled: dict[str, Compiled]) -> list[PlacedNote]:
    """A track's notes at every occurrence of its sections, from its clips compiled by section: occurrence by
    occurrence, each clip's notes in its own order."""
    return [PlacedNote(note, occurrence) for occurrence in layout.occurrences if occurrence.name in compiled for note in compiled[occurrence.name].notes]


def nested_overlap(notes: list[PlacedNote]) -> tuple[PlacedNote, PlacedNote] | None:
    """The first pair (outer, inner) of same-pitch notes where the inner starts later and ends sooner.

    MIDI cannot tell such a pair from two other notes: a Note Off ends the
    earliest note of its pitch still sounding, so the inner note's end would
    cut the outer one. Overlaps whose notes end in the order they start are fine.
    """
    longest: dict[int, PlacedNote] = {}  # per pitch, the note reaching furthest among those that started earlier
    pending: dict[int, list[PlacedNote]] = {}  # notes starting at the current tick, not yet counted as earlier
    current = None
    for note in sorted(notes, key=lambda n: (n.start, n.end, n.pitch)):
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
