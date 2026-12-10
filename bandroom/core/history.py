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
from bandroom.core.tags import mentions_agent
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
    return _go(store, author, here - 1, "undo")


def redo(store: EventStore, author: str) -> dict[str, Any]:
    _, _, stack = _trace(store.outline())
    if not stack:
        raise BandroomError("NOTHING_TO_REDO", "There is no undo to redo", hint="A redo is possible only right after an undo, before anything else changes.")
    return _go(store, author, stack[-1], "redo")


def revert_to(store: EventStore, author: str, to_revision: int) -> dict[str, Any]:
    _, _, stack = _trace(store.outline())
    # Going to where the last undo came from is a redo: the undos before it can still be undone one by one.
    step = "redo" if stack and to_revision == stack[-1] else None
    return _go(store, author, to_revision, step)


def _go(store: EventStore, author: str, to_revision: int, step: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"to_revision": to_revision}
    if step:
        payload["step"] = step
    appended = store.append(author, "reverted", payload)
    # what the revert changed: the log up to it, without what another process recorded around it
    after_events = [event for event in store.outline() if event.revision <= appended.revision]
    before = in_effect(after_events[:-1])
    after = in_effect(after_events)
    by_revision = {event.revision: event for event in after_events}
    return {
        "revision": appended.revision,
        "reverted_to": to_revision,
        "was_at": appended.revision - 1,  # revert(to_revision=was_at) takes this step back
        "undone": [_brief(by_revision[revision]) for revision in sorted(before - after)],
        "redone": [_brief(by_revision[revision]) for revision in sorted(after - before)],
        **_status(after_events, appended.after),
    }


def _memo_text(event: Any) -> str | None:
    """The memo an event wrote, if it wrote one."""
    return event.payload.get("text") if event.type in ("memo_written", "tag_created") else None


def _address(event: Any) -> tuple[int, int | None] | None:
    """What a change to a tag or memo is about, by what stays when the tag is renamed: the tag's
    ``created_at_revision`` and the memo's number (none for a change to the tag itself)."""
    if event.type not in ANNOTATION_EVENTS:
        return None
    if event.type == "tag_created":
        return event.revision, 1 if event.payload.get("text") else None
    return event.payload["created_at_revision"], event.payload.get("memo")


def _tags_now(state: dict[str, Any]) -> dict[int, tuple[str, dict[str, Any]]]:
    """Every tag (deleted ones too) by its ``created_at_revision``, with its name now."""
    return {tag["revision"]: (name, tag) for name, tag in state.get("tags", {}).items()}


def _told(row: dict[str, Any], event: Any, reader: str | None, tags_now: dict[int, tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """A row for a change, as told to ``reader``. A change to a tag or memo says where it is read now: ``tag`` when the
    tag was renamed since (``target`` is the name it had), ``deleted`` when the tag, or the memo, was deleted since
    (read it with deleted=true). A memo by someone else that calls the reader says so (``mentions_you``); its text is
    read with get_tags, never told here, since every answer carries the news."""
    address = _address(event)
    if address is not None:
        created, number = address
        name, tag = tags_now[created]
        memo = next((m for m in tag["memos"] if m["memo"] == number), None)
        if name != row["target"]:
            row["tag"] = name
        if tag["deleted"] or (memo is not None and memo["deleted"]):
            row["deleted"] = True
    if reader is not None and event.author != reader and mentions_agent(_memo_text(event) or "", reader):
        row["mentions_you"] = True
    return row


def _brief(event: Any) -> dict[str, Any]:
    return {"revision": event.revision, "author": event.author, "type": event.type, "target": event.target}


HISTORY_PAGE = 9  # changes in one answer unless more are asked for: a page of the largest rows fits in 2 KB (tests/test_server.py checks it)


def history(store: EventStore, limit: int = HISTORY_PAGE, before: int | None = None, reader: str | None = None) -> dict[str, Any]:
    """The latest changes (before revision ``before`` when given), newest first, and whether each is part of the song
    as it is now; a change to a tag or memo says where it is now (``tag``, ``deleted``), and a memo someone else wrote
    that calls ``reader`` says so (``mentions_you``), as in changes_by_others.
    How many are older and the page that goes on from here."""
    events, point, stack = _trace(store.outline())
    effective = in_effect(events)
    listed = [event for event in events if before is None or event.revision < before]
    page = list(reversed(listed[-limit:] if limit > 0 else listed))
    written = {event.revision: event for event in store.events(after=page[-1].revision - 1, until=page[0].revision)} if page else {}
    state = store.state  # read after the events, so it holds every change they name
    tags_now = _tags_now(state)
    rows = []
    for event in page:
        row = _told({**_brief(event), "time": event.ts}, written[event.revision], reader, tags_now)
        if event.type == "reverted":
            row["reverted_to"] = event.payload["to_revision"]
            if event.payload.get("step"):
                row["step"] = event.payload["step"]
        elif event.type not in ANNOTATION_EVENTS:  # tags and memos stay whatever a revert does
            row["in_effect"] = event.revision in effective
        rows.append(row)
    latest = events[-1].revision if events else 0
    floor = created_at_revision(state)
    out: dict[str, Any] = {"revision": latest, "changes": rows, "can_undo": point[latest] > floor, "can_redo": bool(stack), "created_at_revision": floor}
    if stack:
        out["redo_to"] = stack[-1]
    if len(listed) > len(rows):
        out["older"] = len(listed) - len(rows)
        out["read_more"] = f"More: get_history with before={rows[-1]['revision']}, or limit=0 for all."
    return out


MEMO_TEXT = "Memo text: get_tags with tag= its tag, else target; deleted=true if deleted."
CHANGES_SHOWN = 2  # changes by others told in one answer: every answer carries them, so they are bounded by how many are told


def changes_by_others(store: EventStore, author: str, since: int) -> dict[str, Any] | None:
    """The changes made after revision ``since`` by anyone but ``author``, or None if there are none.

    A memo written more than once is one change, told by its latest writing (whether it calls ``author`` too).
    ``CHANGES_SHOWN`` of the changes are told, oldest first: memos that call ``author`` are chosen before anything
    else, since they are addressed to it, then the latest. The others are counted (``not_shown``, and
    ``not_shown_mentions_you`` for the memos among them that call it) and read with get_history, from the revision
    given back to ``since``. ``read_more`` says where a memo's text is read and where the others are."""
    events = [event for event in store.events(after=since) if event.author != author]
    if not events:
        return None
    latest = {_address(event): event for event in events if _memo_text(event)}
    events = [event for event in events if not _memo_text(event) or latest[_address(event)] is event]
    tags_now = _tags_now(store.state)
    news = [_told(_brief(event), event, author, tags_now) for event in events]
    first = sorted(news, key=lambda change: (not change.get("mentions_you"), -change["revision"]))[:CHANGES_SHOWN]
    shown = sorted(first, key=lambda change: change["revision"])
    out: dict[str, Any] = {"changes": shown}
    where = []
    if any(address and address[1] is not None for address in map(_address, events)):  # a change to a memo
        where.append(MEMO_TEXT)
    rest = [change for change in news if change not in shown]
    if rest:
        out["not_shown"] = len(rest)
        calling = sum(1 for change in rest if change.get("mentions_you"))
        if calling:
            out["not_shown_mentions_you"] = calling
        where.append(f"The rest: get_history with before={rest[-1]['revision'] + 1}, back to revision {since + 1} (calls to you: mentions_you).")
    if where:
        out["read_more"] = " ".join(where)
    return out
