"""History: what was changed, and going back.

The event log only grows. Going back is itself a change: a ``reverted`` event
that puts the song as it was after an earlier event. So an undo can be undone,
and nothing is ever lost.

- **undo** steps back over the last change that is in effect.
- **redo** steps forward again, while nothing new was changed since the undo.
- **restore** goes to any earlier point.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.state import setup_seq
from bandroom.errors import BandroomError


def _trace(store: EventStore) -> tuple[list[Any], dict[int, int], list[int]]:
    """Walk the log. Returns the events, the point each seq's state stands at, and what a redo would return to.

    The "point" of a seq is the latest ordinary change its state includes: after
    an ordinary change it is that change, after going back it is the point of
    where it went.
    """
    events = store.outline()
    point: dict[int, int] = {0: 0}
    redo: list[int] = []
    for event in events:
        if event.type != "reverted":
            point[event.seq] = event.seq
            redo = []
            continue
        kind = event.payload.get("kind")
        if kind == "undo":
            redo.append(event.seq - 1)  # the state this undo left behind
        elif kind == "redo":
            if redo:
                redo.pop()
        else:
            redo = []
        point[event.seq] = point[event.payload["to_seq"]]
    return events, point, redo


def in_effect(events: list[Any]) -> set[int]:
    """The ordinary changes the present song is made of (the rest were undone)."""
    by_seq = {event.seq: event for event in events}
    out: set[int] = set()
    seq = events[-1].seq if events else 0
    while seq >= 1:
        event = by_seq[seq]
        if event.type == "reverted":
            seq = event.payload["to_seq"]
        else:
            out.add(seq)
            seq -= 1
    return out


def status(store: EventStore) -> dict[str, Any]:
    events, point, redo = _trace(store)
    latest = events[-1].seq if events else 0
    return {"seq": latest, "can_undo": point[latest] > setup_seq(store.state), "can_redo": bool(redo)}


def undo(store: EventStore, actor: str) -> dict[str, Any]:
    events, point, _ = _trace(store)
    latest = events[-1].seq if events else 0
    here = point[latest]
    floor = setup_seq(store.state)
    if here <= floor:
        raise BandroomError("NOTHING_TO_UNDO", "There is no change to undo", hint="The song is as it was created.")
    # An instrument registered for a track change belongs to that change: step over it too.
    by_seq = {event.seq: event for event in events}
    target = here - 1
    while point[target] > floor and by_seq[point[target]].type == "palette_added":
        target = point[target] - 1
    return _go(store, actor, target, "undo", events)


def redo(store: EventStore, actor: str) -> dict[str, Any]:
    events, _, stack = _trace(store)
    if not stack:
        raise BandroomError("NOTHING_TO_REDO", "There is no undo to take back", hint="A redo is possible only right after an undo, before anything else changes.")
    return _go(store, actor, stack[-1], "redo", events)


def restore(store: EventStore, actor: str, to_seq: int) -> dict[str, Any]:
    events, _, stack = _trace(store)
    # Going to where the last undo came from is a redo: the undos before it can still be taken back one by one.
    kind = "redo" if stack and to_seq == stack[-1] else None
    return _go(store, actor, to_seq, kind, events)


def _go(store: EventStore, actor: str, to_seq: int, kind: str | None, events: list[Any]) -> dict[str, Any]:
    before = in_effect(events)
    payload: dict[str, Any] = {"to_seq": to_seq}
    if kind:
        payload["kind"] = kind
    appended = store.append(actor, "reverted", payload)
    after_events = store.outline()
    after = in_effect(after_events)
    by_seq = {event.seq: event for event in after_events}
    return {
        "seq": appended.seq,
        "restored_to": to_seq,
        "was_at": appended.seq - 1,  # revert(to_seq=was_at) takes this step back
        "undone": [_brief(by_seq[seq]) for seq in sorted(before - after)],
        "brought_back": [_brief(by_seq[seq]) for seq in sorted(after - before)],
        **status(store),
    }


def _brief(event: Any) -> dict[str, Any]:
    return {"seq": event.seq, "by": event.actor, "what": event.type, "target": event.target}


def history(store: EventStore, limit: int = 20) -> dict[str, Any]:
    """The latest changes, newest first, and whether each is part of the song as it is now."""
    events, point, stack = _trace(store)
    effective = in_effect(events)
    rows = []
    for event in reversed(events[-limit:] if limit > 0 else events):
        row = {**_brief(event), "at": event.ts}
        if event.type == "reverted":
            row["restored_to"] = event.payload["to_seq"]
            if event.payload.get("kind"):
                row["kind"] = event.payload["kind"]
        else:
            row["in_effect"] = event.seq in effective
        rows.append(row)
    latest = events[-1].seq if events else 0
    floor = setup_seq(store.state)
    out: dict[str, Any] = {"seq": latest, "changes": rows, "can_undo": point[latest] > floor, "can_redo": bool(stack), "created_at_seq": floor}
    if stack:
        out["redo_to"] = stack[-1]
    if len(events) > len(rows):
        out["older"] = len(events) - len(rows)
    return out
