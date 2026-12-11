"""Tags and memos: names on parts of the song, and free-form notes under them.

A tag marks some tracks over some bars, or the whole song when it has no
location. It holds memos: the first one says what the tag is about, the rest
are replies. The person and every agent may write them; an agent changes or
deletes only what it wrote, the person anything. They are about the song, not
in it: a revert leaves them as they are, and the MIDI file does not carry them.

A location names tracks and sections by id, so a tag stays on the same music
when tracks are renamed and sections are added, moved or renamed:
``{"tracks": [{"id", "name"}], "sections": [{"id", "name", "occurrence",
"from_bar", "to_bar"}]}``, with bars counted inside the section. The names are
the ones they had when the tag was placed, for telling what a tag was on once
that music has left the song.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from typing import Any

from bandroom.core.layout import Layout, bars_text, song_layout
from bandroom.core.inputs import find_name, name_key, require_new_name, song_bars, track_names
from bandroom.errors import BandroomError, require
from bandroom.jsonutil import is_whole

STATUSES = ("open", "done")
AGENT_MENTION_RE = re.compile(r"@([\w.-]+)")


# --- names -----------------------------------------------------------------


def _name_end(text: str, start: int) -> int:
    """Where the tag name that starts at ``start`` in ``text`` ends (``start`` when none does). A tag name is letters
    and digits of any script, '_' and '-', each with the combining marks that follow it (nonspacing or spacing, as
    Unicode identifiers take them, UAX #31), so that a memo can name the tag as #name and letters written decomposed
    (as accented letters may come) stay inside it."""
    end = start
    while end < len(text) and (text[end].isalnum() or text[end] in "_-" or (end > start and unicodedata.category(text[end]) in ("Mn", "Mc"))):
        end += 1
    return end


def _mentioned(text: str) -> Iterator[tuple[int, str]]:
    """Each #name in a memo: where its '#' is (in characters) and the name as written."""
    at = text.find("#")
    while at != -1:
        end = _name_end(text, at + 1)
        if end > at + 1:
            yield at, text[at + 1 : end]
        at = text.find("#", at + 1)


# --- checks shared by the rules -------------------------------------------


def tag_of(state: dict[str, Any], given: Any, *, deleted_ok: bool = False) -> tuple[str, dict[str, Any]]:
    """The tag ``given`` calls (TAG_MISSING), by its name as the song keeps it, unless deleted (TAG_DELETED) where
    ``deleted_ok`` is false."""
    tags = state.get("tags", {})
    name = find_name(tags, given)
    require(name is not None, "TAG_MISSING", f"No tag {given!r}", where="tag", hint=_tag_hint(state))
    tag = tags[name]
    if not deleted_ok:
        require(not tag["deleted"], "TAG_DELETED", f"Tag {name!r} was deleted", where="tag", hint=f"restore_tag(tag='{name}') brings it back with its memos.")
    return name, tag


def _recorded(name: str, tag: dict[str, Any]) -> dict[str, Any]:
    """How a change to a tag names it: by its name then, and by what stays when it is renamed (``created_at_revision``),
    so the change can say later where that tag is now."""
    return {"tag": name, "created_at_revision": tag["revision"]}


def _tag_hint(state: dict[str, Any]) -> str:
    live = [name for name, tag in state.get("tags", {}).items() if not tag["deleted"]]
    return f"Tags: {', '.join(live[:30]) or 'none'}. get_tags lists them."


def _may_change(author: str, owner: str, what: str) -> None:
    if author != "human" and author != owner:
        raise BandroomError(
            "NOT_AUTHOR",
            f"This {what} was written by {owner}",
            hint="An agent changes only what it wrote. Reply with write_memo instead, or ask the person.",
        )


def _name(state: dict[str, Any], name: Any, *, where: str, keep: str | None = None) -> str:
    """A name for a new or renamed tag (``keep``, the tag being renamed, may keep its own)."""
    require(
        isinstance(name, str) and name != "" and _name_end(name, 0) == len(name),
        "BAD_TAG",
        f"Invalid tag name {name!r}",
        where=where,
        hint="Letters (any script, an accent after its letter), digits, '_' or '-', no spaces, so a memo can name it as #name: bass_hook, intro-idea.",
    )
    require_new_name(
        state.get("tags", {}), name, code="TAG_EXISTS", what="Tag", where=where, keep=keep,
        hint="Choose another name. A deleted tag keeps its name; restore_tag brings it back.",
    )
    return name


def _text(p: dict[str, Any], key: str, *, where: str) -> str:
    text = p.get(key)
    require(isinstance(text, str) and text.strip() != "", "BAD_MEMO", "A memo needs text", where=where, hint="Write what the tag is about; it may be long, with line breaks.")
    return text


def _status(p: dict[str, Any]) -> str | None:
    status = p.get("status")
    require(status is None or status in STATUSES, "BAD_MEMO", f"Unknown status {status!r}", where="status", hint="Use 'open', 'done', or leave it out.")
    return status


# --- locations ------------------------------------------------------------


def location_from_bars(state: dict[str, Any], tracks: Any, from_bar: Any, to_bar: Any) -> dict[str, Any]:
    """A location from song bars (as the studio's selection gives them), kept by track and section id."""
    names = track_names(state, [] if tracks is None else tracks, code="BAD_LOCATION")
    layout = song_layout(state)
    song_bars(layout.total_bars, from_bar, to_bar, code="BAD_LOCATION")
    sections = state["structure"]["sections"]
    return {
        "tracks": [{"id": state["tracks"][name]["id"], "name": name} for name in names],
        "sections": [
            {"id": sections[o.section]["id"], "name": o.section, "occurrence": o.number,
             "from_bar": max(o.start_bar, from_bar) - o.start_bar + 1,
             "to_bar": min(o.end_bar, to_bar) - o.start_bar + 1}
            for o in layout.occurrences if o.start_bar <= to_bar and o.end_bar >= from_bar
        ],
    }


def describe_location(state: dict[str, Any], layout: Layout, location: dict[str, Any] | None) -> dict[str, Any] | None:
    """Where a location is in the song now (laid out as ``layout``): its stretches of song bars and labels, or ``missing`` when its music is gone."""
    if location is None:
        return None
    section_names = {section["id"]: name for name, section in (state.get("structure") or {}).get("sections", {}).items()}
    track_names = {track["id"]: name for name, track in state["tracks"].items()}
    tracks = [track_names.get(track["id"], track["name"]) for track in location["tracks"]]
    gone = [track["name"] for track in location["tracks"] if track["id"] not in track_names]
    sections, spans, lost = [], [], False
    for entry in location["sections"]:
        name = section_names.get(entry["id"])
        sections.append({"section": name or entry["name"], **{k: entry[k] for k in ("occurrence", "from_bar", "to_bar")}})
        occurrences = layout.of(name) if name else []
        if entry["occurrence"] > len(occurrences) or entry["from_bar"] > occurrences[entry["occurrence"] - 1].bars:
            lost = True  # the section, or this occurrence of it, is no longer in the song
            continue
        occurrence = occurrences[entry["occurrence"] - 1]
        spans.append((occurrence.start_bar + entry["from_bar"] - 1, occurrence.start_bar + min(entry["to_bar"], occurrence.bars) - 1))
    out: dict[str, Any] = {"tracks": tracks, "sections": sections}
    if lost or gone:
        out["missing"] = True
        if gone:
            out["missing_tracks"] = gone
        return out
    ranges: list[list[int]] = []
    for first, last in sorted(spans):  # stretches that meet are one
        if ranges and first <= ranges[-1][1] + 1:
            ranges[-1][1] = max(ranges[-1][1], last)
        else:
            ranges.append([first, last])
    texts = [bars_text(first, last) for first, last in ranges]
    out["ranges"] = ranges
    out["bars"] = ", ".join(texts)
    out["labels"] = [f"{t}@{text}" for t in tracks for text in texts] or [f"@{text}" for text in texts]
    return out


def _fitted(text: str) -> str:
    """``text`` as a tag name: each stretch that cannot be in one becomes a single '_'."""
    out, at, gap = [], 0, False
    while at < len(text):
        end = _name_end(text, at)
        if end > at:
            out.append(text[at:end])
            at, gap = end, False
        else:
            if not gap:
                out.append("_")
            at, gap = at + 1, True
    return "".join(out)


def auto_name(state: dict[str, Any], location: dict[str, Any] | None) -> str:
    """A name for a new tag: its first track and section, or 'song' for the whole song; numbered when taken. What a tag
    name cannot hold (a space, say) becomes '_'."""
    if location is None:
        base = "song"
    else:
        parts = [entry["name"] for entry in [*location["tracks"][:1], *location["sections"][:1]]]
        base = _fitted("_".join(parts)) or "tag"
    tags = state.get("tags", {})
    name, n = base, 2
    while find_name(tags, name) is not None:
        name, n = f"{base}_{n}", n + 1
    return name


# --- rules: each returns (target, normalized payload) -----------------------


def _location(state: dict[str, Any], p: dict[str, Any]) -> dict[str, Any] | None:
    location = p.get("location")
    if location is None:
        return None
    require(isinstance(location, dict), "BAD_LOCATION", "'location' must be an object or null", where="location")
    return location_from_bars(state, location.get("tracks"), location.get("from_bar"), location.get("to_bar"))


def tag_created(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """A new tag, with its first memo when given."""
    location = _location(state, p)
    name = _name(state, p["tag"], where="tag") if p.get("tag") is not None else auto_name(state, location)
    status = _status(p)
    out: dict[str, Any] = {"tag": name, "location": location}
    if p.get("text") is not None:
        out["text"] = _text(p, "text", where="text")
    require(status is None or "text" in out, "BAD_MEMO", "A status belongs to a memo", where="status", hint="Give the memo's text with it, or leave status out.")
    if status:
        out["status"] = status
    return name, out


def tag_updated(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = tag_of(state, p.get("tag"))
    _may_change(author, tag["author"], "tag")
    out: dict[str, Any] = _recorded(name, tag)
    if "location" in p:
        location = _location(state, p)
        if location != tag["location"]:
            out["location"] = location
    if p.get("new_name") is not None and p["new_name"] != name:
        out["new_name"] = _name(state, p["new_name"], where="new_name", keep=name)
    require("location" in out or "new_name" in out, "NO_CHANGE", f"Nothing to change on tag {name!r}", where="tag", hint="Give a different location or new_name.")
    return name, out


def tag_deleted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = tag_of(state, p.get("tag"))
    _may_change(author, tag["author"], "tag")
    return name, _recorded(name, tag)


def tag_restored(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = tag_of(state, p.get("tag"), deleted_ok=True)
    require(tag["deleted"], "NO_CHANGE", f"Tag {name!r} is not deleted", where="tag")
    _may_change(author, tag["author"], "tag")
    return name, _recorded(name, tag)


def _memo(tag: dict[str, Any], name: str, number: Any, *, deleted_ok: bool = False) -> dict[str, Any]:
    memo = next((m for m in tag["memos"] if m["memo"] == number), None) if is_whole(number) else None
    require(memo is not None, "MEMO_MISSING", f"Tag {name!r} has no memo {number!r}", where="memo", hint=f"Its memos: {', '.join(str(m['memo']) for m in tag['memos']) or 'none'}.")
    if not deleted_ok:
        require(not memo["deleted"], "MEMO_DELETED", f"Memo {number} of {name!r} was deleted", where="memo", hint="restore_memo brings it back.")
    return memo


def memo_written(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """A new memo under a tag (a reply when the tag has memos already), numbered here, or a change to one."""
    name, tag = tag_of(state, p.get("tag"))
    text = _text(p, "text", where="text")
    status = _status(p)
    out: dict[str, Any] = {**_recorded(name, tag), "text": text}
    if p.get("memo") is not None:
        memo = _memo(tag, name, p["memo"])
        _may_change(author, memo["author"], "memo")
        out["memo"] = memo["memo"]
        if "status" in p and status != memo["status"]:
            out["status"] = status
        require(text != memo["text"] or "status" in out, "NO_CHANGE", f"Memo {memo['memo']} of {name!r} already says this", where="text")
    else:
        out["memo"] = max((m["memo"] for m in tag["memos"]), default=0) + 1
        if status:
            out["status"] = status
    return name, out


def memo_deleted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = tag_of(state, p.get("tag"))
    memo = _memo(tag, name, p.get("memo"))
    _may_change(author, memo["author"], "memo")
    return name, {**_recorded(name, tag), "memo": memo["memo"]}


def memo_restored(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = tag_of(state, p.get("tag"))
    memo = _memo(tag, name, p.get("memo"), deleted_ok=True)
    require(memo["deleted"], "NO_CHANGE", f"Memo {memo['memo']} of {name!r} is not deleted", where="memo")
    _may_change(author, memo["author"], "memo")
    return name, {**_recorded(name, tag), "memo": memo["memo"]}


PREPARERS = {
    "tag_created": tag_created,
    "tag_updated": tag_updated,
    "tag_deleted": tag_deleted,
    "tag_restored": tag_restored,
    "memo_written": memo_written,
    "memo_deleted": memo_deleted,
    "memo_restored": memo_restored,
}


# --- reading ---------------------------------------------------------------


def view(state: dict[str, Any], name: str, *, with_deleted: bool = False) -> dict[str, Any]:
    """One tag with its memos and where it is in the song now."""
    return _view(state, song_layout(state), name, with_deleted=with_deleted)


def _view(state: dict[str, Any], layout: Layout, name: str, *, with_deleted: bool) -> dict[str, Any]:
    tag = state["tags"][name]
    memos = [m for m in tag["memos"] if with_deleted or not m["deleted"]]
    known = {name_key(n): n for n in state.get("tags", {})}
    live = {n for n, t in state.get("tags", {}).items() if not t["deleted"]}
    out: dict[str, Any] = {
        "tag": name,
        "author": tag["author"],
        "created_at_revision": tag["revision"],
        "location": describe_location(state, layout, tag["location"]),
        "memos": [
            {
                **{k: m[k] for k in ("memo", "text", "author", "revision")},
                **({"status": m["status"]} if m["status"] else {}),
                **({"deleted": True} if m["deleted"] else {}),
                **({"mentions": found} if (found := _mentions(m["text"], known, live)) else {}),
            }
            for m in memos
        ],
    }
    if tag["deleted"]:
        out["deleted"] = True
    return out


def _mentions(text: str, known: dict[str, str], live: set[str]) -> list[dict[str, Any]]:
    """The tags a memo names with #name (``known``: tag names by ``name_key``), each with where its #name starts in the
    text (in characters) and, when the memo spells it otherwise, ``written_as``; a deleted one is marked so it can be
    shown dimmed."""
    found: dict[tuple[str, str], list[int]] = {}
    for at, written in _mentioned(text):
        if (name := known.get(name_key(written))) is not None:
            found.setdefault((name, written), []).append(at)
    return [
        {"tag": name, "at": at, **({} if written == name else {"written_as": written}), **({} if name in live else {"deleted": True})}
        for (name, written), at in found.items()
    ]


def listing(state: dict[str, Any], layout: Layout, *, track: str | None = None, author: str | None = None, with_deleted: bool = False) -> list[dict[str, Any]]:
    """The tags (laid out as ``layout``), with their memos: all, or those on a track or by an author (who made the tag
    or wrote one of the memos shown)."""
    out = []
    on = None if track is None else find_name(state["tracks"], track)
    for name, tag in state.get("tags", {}).items():
        if tag["deleted"] and not with_deleted:
            continue
        if track is not None and not (tag["location"] and on is not None and state["tracks"][on]["id"] in [t["id"] for t in tag["location"]["tracks"]]):
            continue
        shown = _view(state, layout, name, with_deleted=with_deleted)
        if author is None or author in {shown["author"], *(m["author"] for m in shown["memos"])}:
            out.append(shown)
    return out


def mentions_agent(text: str, agent: str) -> bool:
    return agent in AGENT_MENTION_RE.findall(text)
