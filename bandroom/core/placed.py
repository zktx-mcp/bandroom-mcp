"""A track's notes placed on the song's timeline, with the clip each comes from.

A clip's notes start inside its section and may ring on into the sections
after it, so the notes heard in a stretch of the song can come from an earlier
section's clip. This is where that is worked out, and where a note that would
ring past the end of the song is ended there. As written, the note keeps its length.
"""

from __future__ import annotations

from dataclasses import dataclass

from bandroom.core.layout import Layout, Occurrence
from bandroom.dsl.compile import Compiled
from bandroom.dsl.compile_notes import Note


@dataclass(frozen=True)
class PlacedNote:
    note: Note  # as its clip compiles it, timed from the start of its section, ended by the end of the song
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
    occurrence, each clip's notes in its own order. A note plays as stored, from its start to its end, whatever other
    notes of its pitch do; one that would ring past the end of the song ends there. As written, it keeps its length."""
    return [
        PlacedNote(note._replace(duration=min(note.duration, layout.end - occurrence.start_tick - note.start)), occurrence)
        for occurrence in layout.occurrences
        if occurrence.name in compiled
        for note in compiled[occurrence.name].notes
    ]
