"""Place compiled notes and their durations on the performed timeline."""

from __future__ import annotations

from dataclasses import dataclass

from bandroom.core.layout import Layout, Occurrence
from bandroom.dsl.compile import Compiled
from bandroom.dsl.compile_notes import Note


@dataclass(frozen=True)
class PlacedNote:
    """A written note where it plays: the note (its pitch transposed, its length cut at the song's end; its ``index``
    the authored note's, as the compiler gives it, so two identical notes stay two and a note stays the one written
    whatever is left out or reordered before it), the occurrence and the pass of its section it plays in, its song
    tick, and the note as its clip has it (``written``: its pitch before the occurrence transposes it, its whole
    length)."""

    note: Note
    occurrence: Occurrence
    start: int
    pass_: int
    written: Note

    @property
    def end(self) -> int:
        return self.start + self.note.duration

    @property
    def pitch(self) -> int:
        return self.note.pitch


def placed_notes(layout: Layout, compiled: dict[str, Compiled], *, drums: bool = False) -> list[PlacedNote]:
    """Place each traversal of the written notes, clipping durations at song end."""
    out = []
    for occurrence in layout.occurrences:
        if occurrence.section not in compiled:
            continue
        here = layout.standing(compiled[occurrence.section], occurrence, drums=drums)
        for span in layout.spans(occurrence):
            if span.pass_ is None:
                continue
            first, end = span.source
            for note, pitch in here.notes:
                if first <= note.start < end and pitch is not None:
                    start = span.song_tick(note.start)
                    out.append(PlacedNote(note._replace(pitch=pitch, duration=min(note.duration, layout.end - start)), occurrence, start, span.pass_, note))
    return out
