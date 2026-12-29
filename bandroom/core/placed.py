"""Place compiled notes and their durations on the song's timeline."""

from __future__ import annotations

from dataclasses import dataclass

from bandroom.core.layout import Layout, Section
from bandroom.dsl.compile import Compiled
from bandroom.dsl.compile_notes import Note


@dataclass(frozen=True)
class PlacedNote:
    """A written note where it plays: the note (its pitch transposed, its length cut at the song's end; its ``index``
    the authored note's, as the compiler gives it, so two identical notes stay two and a note stays the one written
    whatever is left out or reordered before it), the section it is written in, its song tick, and the note as its clip
    has it (``written``: its pitch before the section transposes it, its whole length)."""

    note: Note
    section: Section
    start: int
    written: Note

    @property
    def end(self) -> int:
        return self.start + self.note.duration

    @property
    def pitch(self) -> int:
        return self.note.pitch


def placed_notes(layout: Layout, compiled: dict[str, Compiled], *, drums: bool = False) -> list[PlacedNote]:
    """The notes a track plays, section by section, their durations cut at the song's end."""
    return [
        PlacedNote(note._replace(pitch=pitch, duration=min(note.duration, layout.end - start)), here.section, start, note)
        for here in layout.standing(compiled, drums=drums) for note, pitch in here.notes if pitch is not None
        for start in [here.section.song_tick(note.start)]
    ]
