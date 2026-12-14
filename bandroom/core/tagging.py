"""Writing tags and memos for the MCP tools and the studio: one function per change, both callers alike. Each answers
with the tag by its name as the song keeps it, however the call spelled it.

A tool names an existing tag by its name (``tag``); the studio by what stays when it is renamed, the revision it was
made at (``tag_id``, from the tag the person saw: ``in_studio``). Either is found inside the write, so a rename or a
new tag of that name meanwhile does not move the change to another tag. The answer is the one every write to the song
gets (``answers.write_answer``)."""

from __future__ import annotations

import inspect
from typing import Any, Callable

from bandroom.core import tags
from bandroom.core.answers import write_answer
from bandroom.core.events import EventStore
from bandroom.core.inputs import track_named
from bandroom.core.state import MEMO_DELETED, MEMO_RESTORED, MEMO_WRITTEN, TAG_CREATED, TAG_DELETED, TAG_RESTORED, TAG_UPDATED
from bandroom.core.tool_input import supplied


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
    track_ids: list[int] | None = None,
    from_bar: int | None = None,
    to_bar: int | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Make a tag on tracks by their names (``tracks``) or, from the studio's selection, their ids (``track_ids``)."""
    def decide(_log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
        named = tracks if track_ids is None else [track_named(state, track, where="tracks") for track in track_ids]
        return {"location": _location(named, from_bar, to_bar), **supplied({"tag": tag, "text": text, "status": status})}

    appended = store.append(author, TAG_CREATED, decide)
    return write_answer(appended)


def _named(tag: str | None, tag_id: int | None) -> Callable[[dict[str, Any]], str | None]:
    """The tag a change names, as found in the state the write sees."""
    return lambda state: tag if tag_id is None else tags.tag_named(state, tag_id)


def set_tag(
    store: EventStore,
    author: str,
    tag: str | None,
    *,
    tag_id: int | None = None,
    new_name: str | None = None,
    tracks: list[str] | None = None,
    from_bar: int | None = None,
    to_bar: int | None = None,
    whole_song: bool = False,
) -> dict[str, Any]:
    def decide(_log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {"tag": _named(tag, tag_id)(state)}
        if whole_song:
            payload["location"] = None
        elif tracks is not None or from_bar is not None or to_bar is not None:
            payload["location"] = _location(tracks, from_bar, to_bar)
        if new_name is not None:
            payload["new_name"] = new_name
        return payload

    appended = store.append(author, TAG_UPDATED, decide)
    return write_answer(appended)


def _named_change(store: EventStore, author: str, type_: str, tag: str | None, tag_id: int | None, **fields: Any) -> dict[str, Any]:
    """A change to the tag a call names (by name, or by ``tag_id``) and the fields it gives: a deletion or restore."""
    return write_answer(store.append(author, type_, lambda _log, state: {"tag": _named(tag, tag_id)(state), **fields}))


def delete_tag(store: EventStore, author: str, tag: str | None, *, tag_id: int | None = None) -> dict[str, Any]:
    return _named_change(store, author, TAG_DELETED, tag, tag_id)


def restore_tag(store: EventStore, author: str, tag: str | None, *, tag_id: int | None = None) -> dict[str, Any]:
    return _named_change(store, author, TAG_RESTORED, tag, tag_id)


def write_memo(store: EventStore, author: str, tag: str | None, text: str, *, tag_id: int | None = None,
               memo: int | None = None, status: str | None = None) -> dict[str, Any]:
    def decide(_log: list[Any], state: dict[str, Any]) -> dict[str, Any]:
        return {"tag": _named(tag, tag_id)(state), "text": text, **supplied({"memo": memo, "status": status})}

    appended = store.append(author, MEMO_WRITTEN, decide)
    return write_answer(appended)


def delete_memo(store: EventStore, author: str, tag: str | None, memo: int, *, tag_id: int | None = None) -> dict[str, Any]:
    return _named_change(store, author, MEMO_DELETED, tag, tag_id, memo=memo)


def restore_memo(store: EventStore, author: str, tag: str | None, memo: int, *, tag_id: int | None = None) -> dict[str, Any]:
    return _named_change(store, author, MEMO_RESTORED, tag, tag_id, memo=memo)


def create_tag_in_studio(
    store: EventStore, author: str, *, text: str | None = None, tag: str | None = None, tracks: list[int] | None = None,
    from_bar: int | None = None, to_bar: int | None = None, status: str | None = None,
) -> dict[str, Any]:
    """The person's new tag in the studio: on the tracks of their selection, by the ids it holds them by."""
    return create_tag(store, author, text=text, tag=tag, track_ids=tracks, from_bar=from_bar, to_bar=to_bar, status=status)


def in_studio(action: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """A tag or memo action as the studio sends it: its ``tag`` is the revision the tag the person saw was made at
    (``tag_id``). The arguments it takes are the action's own (the studio refuses any other)."""
    def act(store: EventStore, author: str, tag: int, **given: Any) -> dict[str, Any]:
        return action(store, author, None, tag_id=tag, **given)

    params = [p for name, p in inspect.signature(action).parameters.items() if name != "tag_id"]
    act.__signature__ = inspect.Signature(params)  # type: ignore[attr-defined]  # what call_as_person reads
    return act
