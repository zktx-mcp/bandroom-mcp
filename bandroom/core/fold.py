"""Folding recorded events into the song's state, with no storage involved.

Whoever reads the event log passes its rows here. A ``reverted`` event needs the state as it was after an
earlier event. Those states are kept as the pass reaches them, so the log is
walked once however often it goes back; a state from before the pass began
comes from ``earlier``, which the caller provides.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from bandroom.core.state import REVERTED, apply_event, clone, empty_state

# A recorded event: (revision, author, type, payload).
Row = tuple[int, str, str, dict[str, Any]]


def apply_rows(state: dict[str, Any], rows: Iterable[Row], earlier: Callable[[int], dict[str, Any]]) -> None:
    """Apply rows, in revision order and all after ``state['revision']``, to ``state`` in place."""
    rows = list(rows)
    last_use = {payload["to_revision"]: revision for revision, _, type_, payload in rows if type_ == REVERTED}
    kept: dict[int, dict[str, Any]] = {state["revision"]: clone(state)} if state["revision"] in last_use else {}
    now = state["revision"]

    def state_at(revision: int) -> dict[str, Any]:
        if revision not in kept:
            return earlier(revision)
        # nothing later goes back there after its last use, so the kept state itself is handed over then
        return kept.pop(revision) if last_use[revision] == now else clone(kept[revision])

    for revision, author, type_, payload in rows:
        now = revision
        apply_event(state, revision, author, type_, payload, state_at=state_at)
        if revision in last_use:
            kept[revision] = clone(state)


def fold(rows: Iterable[Row], upto: int | None = None) -> dict[str, Any]:
    """The state after event ``upto`` (the last one when None), from the rows alone."""
    rows = [row for row in rows if upto is None or row[0] <= upto]
    state = empty_state()

    def earlier(revision: int) -> dict[str, Any]:  # a pass from the start keeps every state it needs, so this is not reached
        return fold(rows, upto=revision)

    apply_rows(state, rows, earlier)
    return state
