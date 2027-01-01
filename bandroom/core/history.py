"""History: what was changed, by whom and when, read only. The event log only grows: every change stays in it."""

from __future__ import annotations

from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.state import ANNOTATION_EVENTS, TRACK_LOCKS_SET, WORK_LOCK_SET, FIRST_MEMO, MEMO_WRITTEN, TAG_CREATED, find_memo
from bandroom.core.tags import mentions_agent, shown as tag_shown, tags_by_revision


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
    row = {"revision": event.revision, "author": event.author, "type": event.type, "target": event.target}
    if event.type in (WORK_LOCK_SET, TRACK_LOCKS_SET):
        row.update(event.payload)  # work_locked or the owner given to all tracks
    return row


HISTORY_PAGE = 9  # changes in one answer unless more are asked for: a page of the largest rows fits in 2 KB (tests/test_server.py checks it)


def history(store: EventStore, limit: int = HISTORY_PAGE, before: int | None = None, reader: str | None = None) -> dict[str, Any]:
    """The latest changes (before revision ``before`` when given), newest first; a change to a tag or memo says where
    it is now (``tag``, ``deleted``), and a memo someone else wrote that calls ``reader`` says so (``mentions_you``),
    as in changes_by_others. How many are older and the page that goes on from here."""
    events, state = store.read(before=before, limit=limit)
    tags_now = tags_by_revision(state)
    rows = [_told({**_brief(event), "time": event.ts}, event, reader, tags_now) for event in reversed(events)]
    out: dict[str, Any] = {"revision": state["revision"], "changes": rows}
    older = events[0].revision - 1 if events else 0  # revisions run from 1 without gaps: these are all before the page
    if older:
        out["older"] = older
        out["read_more"] = f"More: get_history with before={events[0].revision}, or limit=0 for all."
    return out


MEMO_TEXT = "get_tags(tag or target, deleted=true) for memos."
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
        where.append(f"get_history before={rest[-1]['revision'] + 1}, back to revision {since + 1} (mentions_you).")
    if where:
        out["read_more"] = " ".join(where)
    return out
