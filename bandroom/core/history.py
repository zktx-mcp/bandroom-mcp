"""History: what was changed, and reverting.

The event log only grows. A revert is itself a change: a ``reverted`` event
that puts the song as it was after an earlier event. So an undo can be undone,
and nothing is ever lost.

- **undo** steps back over the last change that is in effect.
- **redo** steps forward again, while nothing new was changed since the undo.
- **revert_to** goes to any earlier revision.
"""

from __future__ import annotations

from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.state import ANNOTATION_EVENTS, created_at_revision
from bandroom.core.tags import first_line, mentions_agent
from bandroom.errors import BandroomError


def _trace(events: list[Any]) -> tuple[list[Any], dict[int, int], list[int]]:
    """Walk the log (``EventStore.outline``). Returns the events, the point each revision's state stands at, and what a redo would return to.

    The "point" of a revision is the latest ordinary change its state includes: after
    an ordinary change it is that change, after a revert it is the revision of
    where it went. A tag or memo changes no song, so it keeps the point before it
    and leaves a pending redo possible.
    """
    point: dict[int, int] = {0: 0}
    redo: list[int] = []
    last = 0
    for event in events:
        if event.type in ANNOTATION_EVENTS:
            point[event.revision] = point[last]
            last = event.revision
            continue
        last = event.revision
        if event.type != "reverted":
            point[event.revision] = event.revision
            redo = []
            continue
        step = event.payload.get("step")
        if step == "undo":
            redo.append(event.revision - 1)  # the state this undo left behind
        elif step == "redo":
            if redo:
                redo.pop()
        else:
            redo = []
        point[event.revision] = point[event.payload["to_revision"]]
    return events, point, redo


def in_effect(events: list[Any]) -> set[int]:
    """The ordinary changes the present song is made of (the rest were undone)."""
    by_revision = {event.revision: event for event in events}
    out: set[int] = set()
    revision = events[-1].revision if events else 0
    while revision >= 1:
        event = by_revision[revision]
        if event.type == "reverted":
            revision = event.payload["to_revision"]
        elif event.type in ANNOTATION_EVENTS:  # not part of the song: a revert leaves it as it is
            revision -= 1
        else:
            out.add(revision)
            revision -= 1
    return out


def status(store: EventStore) -> dict[str, Any]:
    return _status(store.outline(), store.state)


def _status(log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
    events, point, redo = _trace(log)
    latest = events[-1].revision if events else 0
    return {"revision": latest, "can_undo": point[latest] > created_at_revision(state), "can_redo": bool(redo)}


def undo(store: EventStore, author: str) -> dict[str, Any]:
    events, point, _ = _trace(store.outline())
    latest = events[-1].revision if events else 0
    here = point[latest]
    floor = created_at_revision(store.state)
    if here <= floor:
        raise BandroomError("NOTHING_TO_UNDO", "There is no change to undo", hint="The song is as it was created.")
    return _go(store, author, here - 1, "undo", events)


def redo(store: EventStore, author: str) -> dict[str, Any]:
    events, _, stack = _trace(store.outline())
    if not stack:
        raise BandroomError("NOTHING_TO_REDO", "There is no undo to redo", hint="A redo is possible only right after an undo, before anything else changes.")
    return _go(store, author, stack[-1], "redo", events)


def revert_to(store: EventStore, author: str, to_revision: int) -> dict[str, Any]:
    events, _, stack = _trace(store.outline())
    # Going to where the last undo came from is a redo: the undos before it can still be undone one by one.
    step = "redo" if stack and to_revision == stack[-1] else None
    return _go(store, author, to_revision, step, events)


def _go(store: EventStore, author: str, to_revision: int, step: str | None, events: list[Any]) -> dict[str, Any]:
    before = in_effect(events)
    payload: dict[str, Any] = {"to_revision": to_revision}
    if step:
        payload["step"] = step
    appended = store.append(author, "reverted", payload)
    after_events = store.outline()
    after = in_effect(after_events)
    by_revision = {event.revision: event for event in after_events}
    return {
        "revision": appended.revision,
        "reverted_to": to_revision,
        "was_at": appended.revision - 1,  # revert(to_revision=was_at) takes this step back
        "undone": [_brief(by_revision[revision]) for revision in sorted(before - after)],
        "redone": [_brief(by_revision[revision]) for revision in sorted(after - before)],
        **_status(after_events, store.state),
    }


def _news(event: Any, reader: str) -> dict[str, Any]:
    """A change as told to someone who did not make it: a memo comes with its first line, and says if it calls the reader."""
    out = _brief(event)
    text = event.payload.get("text") if event.type in ("memo_written", "tag_created") else None
    if text:
        out["first_line"] = first_line(text)
        if mentions_agent(text, reader):
            out["mentions_you"] = True
    return out


def _brief(event: Any) -> dict[str, Any]:
    return {"revision": event.revision, "author": event.author, "type": event.type, "target": event.target}


HISTORY_PAGE = 10  # changes in one answer unless more are asked for


def history(store: EventStore, limit: int = HISTORY_PAGE) -> dict[str, Any]:
    """The latest changes, newest first, and whether each is part of the song as it is now; how many are older and
    how to read them when there are more."""
    events, point, stack = _trace(store.outline())
    effective = in_effect(events)
    rows = []
    for event in reversed(events[-limit:] if limit > 0 else events):
        row = {**_brief(event), "time": event.ts}
        if event.type == "reverted":
            row["reverted_to"] = event.payload["to_revision"]
            if event.payload.get("step"):
                row["step"] = event.payload["step"]
        elif event.type not in ANNOTATION_EVENTS:  # tags and memos stay whatever a revert does
            row["in_effect"] = event.revision in effective
        rows.append(row)
    latest = events[-1].revision if events else 0
    floor = created_at_revision(store.state)
    out: dict[str, Any] = {"revision": latest, "changes": rows, "can_undo": point[latest] > floor, "can_redo": bool(stack), "created_at_revision": floor}
    if stack:
        out["redo_to"] = stack[-1]
    if len(events) > len(rows):
        out["older"] = len(events) - len(rows)
        out["read_more"] = "More: get_history with a larger limit, or limit=0 for all."
    return out


def changes_by_others(store: EventStore, author: str, since: int, limit: int = 20) -> dict[str, Any] | None:
    """The changes made after revision ``since`` by anyone but ``author``, oldest first, or None if there are none."""
    others = [event for event in store.events(after=since) if event.author != author]
    if not others:
        return None
    out: dict[str, Any] = {"changes": [_news(event, author) for event in others[-limit:]]}
    if len(others) > limit:
        out["older"] = len(others) - limit
    return out
