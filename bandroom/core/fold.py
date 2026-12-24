"""Folding recorded events into the song's state, with no storage involved.

Whoever reads the event log passes its rows here.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from bandroom.core.state import apply_event, clone, empty_state

# A recorded event: (revision, author, type, payload).
Row = tuple[int, str, str, dict[str, Any]]


def apply_rows(state: dict[str, Any], rows: Iterable[Row]) -> None:
    """Apply rows, in revision order and all after ``state['revision']``, to ``state`` in place. The state takes their
    payloads as its own (``apply_event``): rows decoded for this read only, as the log's are."""
    for revision, author, type_, payload in rows:
        apply_event(state, revision, author, type_, payload)


def fold(rows: Iterable[Row], upto: int | None = None) -> dict[str, Any]:
    """The state after event ``upto`` (the last one when None), from the rows alone. The rows stay the caller's, as
    they were, to fold again or compare: the state is built from copies of their payloads."""
    state = empty_state()
    apply_rows(state, ((revision, author, type_, clone(payload)) for revision, author, type_, payload in rows if upto is None or revision <= upto))
    return state
