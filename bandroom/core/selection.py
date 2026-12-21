"""The part of the song the person has selected in the studio.

The person selects tracks and bars in the studio (Shift+drag, or Shift+click for one bar), then talks to the AI about
"this part". The studio saves the selection here; the AI reads it with the
`get_selection` tool. It is a pointer for the conversation, not a change to the
song, so it lives in the project's cache folder and is never an event.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bandroom.core.layout import Layout, Span, among, bar_labels, bars_text, song_layout
from bandroom.core.state import ordered_tracks
from bandroom.core.tool_input import check_argument_names
from bandroom.core.inputs import song_bars, track_named
from bandroom.core.events import utc_now
from bandroom.errors import require
from bandroom.export.smf import Sending, sending
from bandroom.workspace import Workspace, read_json, write_json

FILE = "selection.json"


def selection_path(ws: Workspace) -> Path:
    return ws.cache_dir / FILE


def save_selection(ws: Workspace, state: dict[str, Any], payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate and store a selection, or clear it when ``payload`` is empty. Returns what ``load_selection`` returns."""
    if not payload:
        selection_path(ws).unlink(missing_ok=True)
        return None
    check_argument_names("selection", payload, ("tracks", "from_bar", "to_bar"))
    given = payload.get("tracks")
    require(isinstance(given, list) and bool(given), "BAD_SELECTION", "A selection takes a list of at least one track, by its id", where="tracks")
    for track in given:
        track_named(state, track, where="tracks")  # a track deleted meanwhile is gone
    first, last = payload.get("from_bar"), payload.get("to_bar")
    song_bars(song_layout(state).total_bars, first, last, code="BAD_SELECTION")
    selection = {
        "tracks": list(dict.fromkeys(given)),  # by id: the tracks the person saw, whatever they are called later
        "from_bar": first,
        "to_bar": last,
        "revision": state["revision"],
        "time": utc_now(),
    }
    write_json(selection_path(ws), selection)
    return describe(selection, state)


def load_selection(ws: Workspace, state: dict[str, Any]) -> dict[str, Any] | None:
    path = selection_path(ws)
    if not path.exists():
        return None
    try:
        selection = read_json(path)
    except (OSError, ValueError):
        return None
    return describe(selection, state)


def describe(selection: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
    """The stored selection, checked against the song as it is now and said in every useful way."""
    decided = sending(state)  # where the notes are placed, as the build places them
    layout = decided.layout
    chosen = set(selection.get("tracks", []))
    # in song order (the order the tracks were created); a track deleted since is gone from it
    picked = [(track["id"], name) for name, track in ordered_tracks(state) if track["id"] in chosen]
    ids, tracks = [id_ for id_, _ in picked], [name for _, name in picked]
    first, last = selection.get("from_bar"), selection.get("to_bar")
    if not tracks or not isinstance(first, int) or not isinstance(last, int) or not among(layout.total_bars, first):
        return None
    last = min(last, layout.total_bars)
    bars = bars_text(first, last)
    spans = layout.split(first, last)
    sections = [
        {
            "section": span.occurrence.section,
            "occurrence": span.occurrence.number,
            "occurrence_id": span.occurrence.id,
            **({"bars_in_section": bars_text(span.from_bar, span.to_bar), "pass": span.pass_} if span.pass_ is not None else {}),
            "whole_section": span.pass_ is not None and (span.from_bar, span.to_bar) == (1, layout.section_lengths[span.occurrence.section]),
        }
        for span in spans
    ]
    shared = sorted({span.occurrence.section for span in spans if _played_again(layout, span)})
    out: dict[str, Any] = {
        "tracks": tracks,
        "track_ids": ids,  # what the studio holds them by
        "bars": bars,
        "from_bar": first,
        "to_bar": last,
        "labels": bar_labels(tracks, [bars]),
        "sections": sections,
        "selected_at_revision": selection.get("revision"),
        "song_changed_since": selection.get("revision") != state["revision"],
    }
    crossing = _written_into(decided, tracks, layout.tick(first))
    if crossing:
        out["written_into"] = crossing
    if shared:
        out["warning"] = (
            f"Section {', '.join(shared)} plays the selected bars more than once (another occurrence or another pass of a repeat), and its clips are shared. "
            "Ask whether the person wants to change every one or only the selected one."
        )
    return out


def _played_again(layout: Layout, span: Span) -> bool:
    """Whether the section bars a span covers are played more than once in the song: in another occurrence or in
    another pass of a repeat. Their clip is shared then, and a change to it changes every one."""
    bars = {row.source_bar for row in span.rows if row.pass_ is not None}
    plays = {(occurrence.index, row.pass_) for occurrence in layout.of(span.occurrence.section) for row in occurrence.rows
             if row.pass_ is not None and row.source_bar in bars}
    return len(plays) > 1


def _written_into(decided: Sending, tracks: list[str], start: int) -> list[dict[str, Any]]:
    """Notes written to start before the selection and last into it, as the build places them: where they are
    written, an earlier section's clip. A fact of placement only: whether one still sounds there (a mode message may
    cut it, a pedal hold it) is not known from it."""
    layout = decided.layout
    out: list[dict[str, Any]] = []
    for track_name in tracks:
        counts: dict[int, int] = {}
        for note in decided.tracks[track_name].placed:
            if note.start < start < note.end:
                counts[note.occurrence.index] = counts.get(note.occurrence.index, 0) + 1
        for index, count in sorted(counts.items()):
            occurrence = layout.occurrences[index]
            out.append({"track": track_name, "section": occurrence.section, "occurrence": occurrence.number, "occurrence_id": occurrence.id, "notes": count})
    return out
