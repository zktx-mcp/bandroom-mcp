"""Folding recorded events into the song's state, with no storage involved.

The event log may live in SQLite, in a file or in memory; whoever reads it
passes the rows here. A ``reverted`` event needs the state as it was after an
earlier event. Those states are kept as the pass reaches them, so the log is
walked once however often it goes back; a state from before the pass began
comes from ``earlier``, which the caller provides.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from bandroom.core.state import REVERTED, apply_event, clone, empty_state

# A recorded event: (seq, actor, type, payload).
Row = tuple[int, str, str, dict[str, Any]]


def apply_rows(state: dict[str, Any], rows: Iterable[Row], earlier: Callable[[int], dict[str, Any]]) -> None:
    """Apply rows, in seq order and all after ``state['seq']``, to ``state`` in place."""
    rows = list(rows)
    last_use = {payload["to_seq"]: seq for seq, _, type_, payload in rows if type_ == REVERTED}
    kept: dict[int, dict[str, Any]] = {state["seq"]: clone(state)} if state["seq"] in last_use else {}

    def state_at(seq: int) -> dict[str, Any]:
        return clone(kept[seq]) if seq in kept else earlier(seq)

    for seq, actor, type_, payload in rows:
        apply_event(state, seq, actor, type_, payload, state_at=state_at)
        if type_ == REVERTED and last_use[payload["to_seq"]] == seq:
            kept.pop(payload["to_seq"], None)  # nothing later goes back there
        if seq in last_use:
            kept[seq] = clone(state)


def fold(rows: Iterable[Row], upto: int | None = None) -> dict[str, Any]:
    """The state after event ``upto`` (the last one when None), from the rows alone."""
    rows = [row for row in rows if upto is None or row[0] <= upto]
    state = empty_state()

    def earlier(seq: int) -> dict[str, Any]:  # a pass from the start keeps every state it needs, so this is not reached
        return fold(rows, upto=seq)

    apply_rows(state, rows, earlier)
    return state
