"""Writing tags and memos for the MCP tools and the studio: one function per change, both callers alike. Each answers
with the tag by its name as the song keeps it, however the call spelled it."""

from __future__ import annotations

from typing import Any

from bandroom.core import tags
from bandroom.core.events import EventStore


def _location(tracks: list[str] | None, from_bar: int | None, to_bar: int | None) -> dict[str, Any] | None:
    """Song bars as given, or None for the whole song. A single bar may be given as from_bar alone."""
    if tracks is None and from_bar is None and to_bar is None:
        return None
    return {"tracks": tracks or [], "from_bar": from_bar, "to_bar": to_bar if to_bar is not None else from_bar}


def create_tag(
    store: EventStore,
    author: str,
    *,
    text: str | None = None,
    tag: str | None = None,
    tracks: list[str] | None = None,
    from_bar: int | None = None,
    to_bar: int | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"location": _location(tracks, from_bar, to_bar)}
    if tag is not None:
        payload["tag"] = tag
    if text is not None:
        payload["text"] = text
    if status is not None:
        payload["status"] = status
    appended = store.append(author, "tag_created", payload)
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload["tag"])}


def set_tag(
    store: EventStore,
    author: str,
    tag: str,
    *,
    new_name: str | None = None,
    tracks: list[str] | None = None,
    from_bar: int | None = None,
    to_bar: int | None = None,
    whole_song: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"tag": tag}
    if whole_song:
        payload["location"] = None
    elif tracks is not None or from_bar is not None or to_bar is not None:
        payload["location"] = _location(tracks, from_bar, to_bar)
    if new_name is not None:
        payload["new_name"] = new_name
    appended = store.append(author, "tag_updated", payload)
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload.get("new_name", appended.payload["tag"]))}


def delete_tag(store: EventStore, author: str, tag: str) -> dict[str, Any]:
    appended = store.append(author, "tag_deleted", {"tag": tag})
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload["tag"], with_deleted=True)}


def restore_tag(store: EventStore, author: str, tag: str) -> dict[str, Any]:
    appended = store.append(author, "tag_restored", {"tag": tag})
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload["tag"])}


def write_memo(store: EventStore, author: str, tag: str, text: str, *, memo: int | None = None, status: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"tag": tag, "text": text}
    if memo is not None:
        payload["memo"] = memo
    if status is not None:
        payload["status"] = status
    appended = store.append(author, "memo_written", payload)
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload["tag"])}


def delete_memo(store: EventStore, author: str, tag: str, memo: int) -> dict[str, Any]:
    appended = store.append(author, "memo_deleted", {"tag": tag, "memo": memo})
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload["tag"], with_deleted=True)}


def restore_memo(store: EventStore, author: str, tag: str, memo: int) -> dict[str, Any]:
    appended = store.append(author, "memo_restored", {"tag": tag, "memo": memo})
    return {"revision": appended.revision, **tags.view(appended.after, appended.payload["tag"])}
