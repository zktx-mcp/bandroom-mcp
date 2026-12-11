"""Place compiled notes and their durations on the performed timeline."""

from __future__ import annotations

from dataclasses import dataclass

from bandroom.core.layout import Layout, Occurrence, transposed_pitch
from bandroom.dsl.compile import Compiled
from bandroom.dsl.compile_notes import Note


@dataclass(frozen=True)
class PlacedNote:
    note: Note
    occurrence: Occurrence
    start: int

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
        grid = layout.grids[occurrence.section]
        for span in layout.spans(occurrence):
            if span.pass_ is None:
                continue
            first, end = grid.bar_start(span.from_bar), grid.bar_start(span.to_bar + 1)
            for note in compiled[occurrence.section].notes:
                pitch = transposed_pitch(note.pitch, occurrence, drums=drums)
                if first <= note.start < end and pitch is not None:
                    start = span.start_tick + note.start - first
                    out.append(PlacedNote(note._replace(pitch=pitch, duration=min(note.duration, layout.end - start)), occurrence, start))
    return out
