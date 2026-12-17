"""History: what was changed, and reverting.

The event log only grows. A revert is itself a change: a ``reverted`` event
that puts the song as it was after an earlier event. So an undo can be undone,
and nothing is ever lost.

- **undo** steps back over the last change that is in effect.
- **redo** steps forward again, while nothing new was changed since the undo.
- **revert_to** goes to any earlier revision.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bandroom.core.events import Appended, EventStore
from bandroom.core.state import ANNOTATION_EVENTS, FIRST_MEMO, MEMO_WRITTEN, REVERTED, TAG_CREATED, created_at_revision, find_memo
from bandroom.core.tags import mentions_agent, shown as tag_shown, tags_by_revision
from bandroom.errors import BandroomError


def by_revision(log: list[Any]) -> dict[int, Any]:
    """The events of a log, by their revision."""
    return {event.revision: event for event in log}


def last_revision(log: list[Any]) -> int:
    """The last revision a log holds; 0 when it holds none."""
    return log[-1].revision if log else 0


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
        if event.type != REVERTED:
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
    events_at = by_revision(events)
    out: set[int] = set()
    revision = last_revision(events)
    while revision >= 1:
        event = events_at[revision]
        if event.type == REVERTED:
            revision = event.payload["to_revision"]
        elif event.type in ANNOTATION_EVENTS:  # not part of the song: a revert leaves it as it is
            revision -= 1
        else:
            out.add(revision)
            revision -= 1
    return out


@dataclass(frozen=True)
class Position:
    """Where the song stands in its history: the one calculation that undo, redo, revert and every answer about them
    read. ``latest`` is the log's last revision; ``here`` the latest ordinary change the song is made of (its "point");
    ``redo_to`` where a redo returns to, if one can; ``floor`` the revision the song was created at, which an undo
    does not go below."""

    latest: int
    here: int
    redo_to: int | None
    floor: int

    @property
    def can_undo(self) -> bool:
        return self.here > self.floor

    @property
    def can_redo(self) -> bool:
        return self.redo_to is not None

    def status(self) -> dict[str, Any]:
        return {"revision": self.latest, "can_undo": self.can_undo, "can_redo": self.can_redo}


def position(log: list[Any], state: dict[str, Any]) -> Position:
    """The song's place in its history, from the log (``EventStore.outline``) and the state after it."""
    events, point, redo = _trace(log)
    latest = last_revision(events)
    return Position(latest, point[latest], redo[-1] if redo else None, created_at_revision(state))


def status(store: EventStore) -> dict[str, Any]:
    return position(*store.read()).status()


def undo(store: EventStore, author: str) -> Appended:
    def choose(log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
        at = position(log, state)
        if not at.can_undo:
            raise BandroomError("NOTHING_TO_UNDO", "There is no change to undo", hint="The song is as it was created.")
        return {"to_revision": at.here - 1, "step": "undo"}
    return store.append(author, REVERTED, choose)


def redo(store: EventStore, author: str) -> Appended:
    def choose(log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
        at = position(log, state)
        if not at.can_redo:
            raise BandroomError("NOTHING_TO_REDO", "There is no undo to redo", hint="A redo is possible only right after an undo, before anything else changes.")
        return {"to_revision": at.redo_to, "step": "redo"}
    return store.append(author, REVERTED, choose)


def revert_to(store: EventStore, author: str, to_revision: int) -> Appended:
    def choose(log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
        # Going to where the last undo came from is a redo: the undos before it can still be undone one by one.
        step = "redo" if position(log, state).redo_to == to_revision else None
        return {"to_revision": to_revision, **({"step": step} if step else {})}
    return store.append(author, REVERTED, choose)


def reverted(log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
    """What the revert last in ``log`` changed, with ``state`` the state it made: the changes it undid and redid, and
    where the song stands in its history now."""
    event = log[-1]
    before, after = in_effect(log[:-1]), in_effect(log)
    events_at = by_revision(log)
    return {
        "reverted_to": event.payload["to_revision"],
        "was_at": event.revision - 1,  # revert(to_revision=was_at) takes this step back
        "undone": [_brief(events_at[revision]) for revision in sorted(before - after)],
        "redone": [_brief(events_at[revision]) for revision in sorted(after - before)],
        **position(log, state).status(),
    }


def _memo_text(event: Any) -> str | None:
    """The memo an event wrote, if it wrote one."""
    return event.payload.get("text") if event.type in (MEMO_WRITTEN, TAG_CREATED) else None


def _address(event: Any) -> tuple[int, int | None] | None:
    """What a change to a tag or memo is about, by what stays when the tag is renamed: the tag's
    ``created_at_revision`` and the memo's number (none for a change to the tag itself)."""
    if event.type not in ANNOTATION_EVENTS:
        return None
    if event.type == TAG_CREATED:
        return event.revision, FIRST_MEMO if event.payload.get("text") else None
    return event.payload["created_at_revision"], event.payload.get("memo")


def _told(row: dict[str, Any], event: Any, reader: str | None, tags_now: dict[int, tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """A row for a change, as told to ``reader``. A change to a tag or memo says where it is read now: ``tag`` when the
    tag was renamed since (``target`` is the name it had), ``deleted`` when the tag, or the memo, was deleted since
    (read it with deleted=true). A memo by someone else that calls the reader says so (``mentions_you``); its text is
    read with get_tags, never told here, since every answer carries the news."""
    address = _address(event)
    if address is not None:
        created, number = address
        name, tag = tags_now[created]
        memo = find_memo(tag["memos"], number)
        if name != row["target"]:
            row["tag"] = name
        if not tag_shown(tag, with_deleted=False) or (memo is not None and not tag_shown(memo, with_deleted=False)):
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
    events, state = store.read()
    effective = in_effect(events)
    listed = [event for event in events if before is None or event.revision < before]
    page = list(reversed(listed[-limit:] if limit > 0 else listed))
    written = by_revision(store.events(after=page[-1].revision - 1, until=page[0].revision)) if page else {}
    tags_now = tags_by_revision(state)
    rows = []
    for event in page:
        row = _told({**_brief(event), "time": event.ts}, written[event.revision], reader, tags_now)
        if event.type == REVERTED:
            row["reverted_to"] = event.payload["to_revision"]
            if event.payload.get("step"):
                row["step"] = event.payload["step"]
        elif event.type not in ANNOTATION_EVENTS:  # tags and memos stay whatever a revert does
            row["in_effect"] = event.revision in effective
        rows.append(row)
    at = position(events, state)
    status = at.status()
    out: dict[str, Any] = {"revision": status.pop("revision"), "changes": rows, **status, "created_at_revision": at.floor}
    if at.can_redo:
        out["redo_to"] = at.redo_to
    if len(listed) > len(rows):
        out["older"] = len(listed) - len(rows)
        out["read_more"] = f"More: get_history with before={rows[-1]['revision']}, or limit=0 for all."
    return out


MEMO_TEXT = "Memo text: get_tags with tag= its tag, else target; deleted=true if deleted."
CHANGES_SHOWN = 2  # changes by others told in one answer: every answer carries them, so they are bounded by how many are told


def changes_by_others(store: EventStore, author: str, since: int, state: dict[str, Any]) -> dict[str, Any] | None:
    """The changes made after revision ``since`` by anyone but ``author``, up to and including ``state``'s revision
    (where each tag is now is read from ``state``, so a change after it is not told here), or None if there are none.

    A memo written more than once is one change, told by its latest writing (whether it calls ``author`` too).
    ``CHANGES_SHOWN`` of the changes are told, oldest first: memos that call ``author`` are chosen before anything
    else, since they are addressed to it, then the latest. The others are counted (``not_shown``, and
    ``not_shown_mentions_you`` for the memos among them that call it) and read with get_history, from the revision
    given back to ``since``. ``read_more`` says where a memo's text is read and where the others are."""
    events = [event for event in store.events(after=since, until=state["revision"]) if event.author != author]
    if not events:
        return None
    latest = {_address(event): event for event in events if _memo_text(event)}
    events = [event for event in events if not _memo_text(event) or latest[_address(event)] is event]
    tags_now = tags_by_revision(state)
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
