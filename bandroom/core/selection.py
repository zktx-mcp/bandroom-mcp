"""The part of the song the person has selected in the studio.

The person drags over tracks and bars in the studio, then talks to the AI about
"this part". The studio saves the selection here; the AI reads it with the
`get_selection` tool. It is a pointer for the conversation, not a change to the
song, so it lives in the project's cache folder and is never an event.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bandroom.core.layout import Layout, bars_text, song_layout
from bandroom.core.placed import placed_notes
from bandroom.core.state import is_drums, ordered_tracks
from bandroom.core.tool_input import check_argument_names
from bandroom.core.inputs import song_bars, track_names
from bandroom.core.events import utc_now
from bandroom.errors import require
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
    tracks = track_names(state, payload.get("tracks"), code="BAD_SELECTION")
    require(bool(tracks), "BAD_SELECTION", "A selection takes at least one track", where="tracks")
    first, last = payload.get("from_bar"), payload.get("to_bar")
    song_bars(song_layout(state).total_bars, first, last, code="BAD_SELECTION")
    selection = {
        "tracks": tracks,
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
    layout = song_layout(state)
    known = [track_name for track_name, _ in ordered_tracks(state)]
    tracks = [t for t in selection.get("tracks", []) if t in known]
    first, last = selection.get("from_bar"), selection.get("to_bar")
    if not tracks or not isinstance(first, int) or not isinstance(last, int) or first > layout.total_bars:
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
    shared = sorted({span.occurrence.section for span in spans if len(layout.of(span.occurrence.section)) > 1})
    out: dict[str, Any] = {
        "tracks": tracks,
        "bars": bars,
        "from_bar": first,
        "to_bar": last,
        "labels": [f"{t}@{bars}" for t in tracks],
        "sections": sections,
        "selected_at_revision": selection.get("revision"),
        "song_changed_since": selection.get("revision") != state["revision"],
    }
    ringing = _ringing_in(state, layout, tracks, layout.tick(first))
    if ringing:
        out["ringing_in"] = ringing
    if shared:
        out["warning"] = (
            f"Section {', '.join(shared)} has multiple occurrences with shared clips. "
            "Ask whether the person wants to edit every occurrence or only the selected one."
        )
    return out


def _ringing_in(state: dict[str, Any], layout: Layout, tracks: list[str], start: int) -> list[dict[str, Any]]:
    """Notes that start before the selection and still sound in it: they belong to an earlier section's clip."""
    out: list[dict[str, Any]] = []
    for track_name in tracks:
        counts: dict[int, int] = {}
        for note in placed_notes(layout, layout.compile_track(track_name, state["clips"].get(track_name, {})),
                                 drums=is_drums(state, state["tracks"][track_name]["instrument"])):
            if note.start < start < note.end:
                counts[note.occurrence.index] = counts.get(note.occurrence.index, 0) + 1
        for index, count in sorted(counts.items()):
            occurrence = layout.occurrences[index]
            out.append({"track": track_name, "section": occurrence.section, "occurrence": occurrence.number, "occurrence_id": occurrence.id, "notes": count})
    return out
