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
from typing import Any

from bandroom.core.layout import song_layout
from bandroom.core.state import ordered_tracks
from bandroom.errors import BandroomError

MAX_MEMO = 10_000
STATUSES = ("open", "done")
_NAME_RE = re.compile(r"[\w-]{1,40}")
MENTION_RE = re.compile(r"#([\w-]{1,40})")
AGENT_MENTION_RE = re.compile(r"@([\w.-]+)")


# --- checks shared by the rules -------------------------------------------


def _require(cond: bool, code: str, message: str, *, where: str | None = None, hint: str | None = None) -> None:
    if not cond:
        raise BandroomError(code, message, where=where, hint=hint)


def _tag(state: dict[str, Any], p: dict[str, Any], *, deleted_ok: bool = False) -> tuple[str, dict[str, Any]]:
    name = p.get("tag")
    tags = state.get("tags", {})
    _require(isinstance(name, str) and name in tags, "TAG_MISSING", f"No tag {name!r}", where="tag", hint=_tag_hint(state))
    tag = tags[name]
    if not deleted_ok:
        _require(not tag["deleted"], "TAG_DELETED", f"Tag {name!r} was deleted", where="tag", hint=f"restore_tag(tag='{name}') brings it back with its memos.")
    return name, tag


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


def _name(state: dict[str, Any], name: Any, *, where: str) -> str:
    _require(
        isinstance(name, str) and bool(_NAME_RE.fullmatch(name)),
        "BAD_TAG",
        f"Invalid tag name {name!r}",
        where=where,
        hint="Up to 40 letters (any script), digits, '_' or '-', no spaces: bass_hook, intro-idea.",
    )
    _require(name not in state.get("tags", {}), "TAG_EXISTS", f"Tag {name!r} already exists", where=where, hint="Choose another name. A deleted tag keeps its name; restore_tag brings it back.")
    return name


def _text(p: dict[str, Any], key: str, *, where: str) -> str:
    text = p.get(key)
    _require(isinstance(text, str) and text.strip() != "", "BAD_MEMO", "A memo needs text", where=where, hint="Write what the tag is about; it may be long, with line breaks.")
    _require(len(text) <= MAX_MEMO, "BAD_MEMO", f"A memo is at most {MAX_MEMO} characters", where=where, hint="Split it into replies.")
    return text


def _status(p: dict[str, Any]) -> str | None:
    status = p.get("status")
    _require(status is None or status in STATUSES, "BAD_MEMO", f"Unknown status {status!r}", where="status", hint="Use 'open', 'done', or leave it out.")
    return status


# --- locations ------------------------------------------------------------


def location_from_bars(state: dict[str, Any], tracks: Any, from_bar: Any, to_bar: Any) -> dict[str, Any]:
    """A location from song bars (as the studio's selection gives them), kept by track and section id."""
    known = ordered_tracks(state)
    names = [name for name, _ in known]
    tracks = [] if tracks is None else tracks
    _require(isinstance(tracks, list) and all(isinstance(t, str) for t in tracks), "BAD_LOCATION", "'tracks' must be a list of track names", where="tracks")
    missing = [t for t in tracks if t not in names]
    _require(not missing, "TRACK_MISSING", f"Unknown tracks {missing}", where="tracks", hint=f"Tracks: {', '.join(names) or 'none'}.")
    layout = song_layout(state)
    whole = lambda b: isinstance(b, int) and not isinstance(b, bool)  # noqa: E731
    _require(
        whole(from_bar) and whole(to_bar) and 1 <= from_bar <= to_bar <= layout.total_bars,
        "BAD_LOCATION",
        f"Bars must satisfy 1 <= from_bar <= to_bar <= {layout.total_bars}",
        where="from_bar",
        hint="Bars count over the whole song, from 1; get_state shows where each section starts.",
    )
    ids = state["structure"]["section_ids"]
    return {
        "tracks": [{"id": track["id"], "name": name} for name, track in known if name in tracks],
        "sections": [
            {"id": ids[span.occurrence.name], "name": span.occurrence.name, "occurrence": span.occurrence.number, "from_bar": span.from_bar, "to_bar": span.to_bar}
            for span in layout.split(from_bar, to_bar)
        ],
    }


def describe_location(state: dict[str, Any], location: dict[str, Any] | None) -> dict[str, Any] | None:
    """Where a location is in the song now: its stretches of song bars and labels, or ``missing`` when its music is gone."""
    if location is None:
        return None
    layout = song_layout(state)
    section_names = {section_id: name for name, section_id in (state.get("structure") or {}).get("section_ids", {}).items()}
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
    texts = [f"{first}-{last}" if last > first else str(first) for first, last in ranges]
    out["ranges"] = ranges
    out["bars"] = ", ".join(texts)
    out["labels"] = [f"{t}@{text}" for t in tracks for text in texts] or [f"@{text}" for text in texts]
    return out


def auto_name(state: dict[str, Any], location: dict[str, Any] | None) -> str:
    """A name for a new tag: its first track and section, or 'song' for the whole song; numbered when taken."""
    if location is None:
        base = "song"
    else:
        parts = [entry["name"] for entry in [*location["tracks"][:1], *location["sections"][:1]]]
        base = "_".join(parts) or "tag"
    tags = state.get("tags", {})
    name, n = base[:36], 2
    while name in tags:
        name, n = f"{base[:36]}_{n}", n + 1
    return name


# --- rules: each returns (target, normalized payload) -----------------------


def _location(state: dict[str, Any], p: dict[str, Any]) -> dict[str, Any] | None:
    location = p.get("location")
    if location is None:
        return None
    _require(isinstance(location, dict), "BAD_LOCATION", "'location' must be an object or null", where="location")
    return location_from_bars(state, location.get("tracks"), location.get("from_bar"), location.get("to_bar"))


def tag_created(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """A new tag, with its first memo when given."""
    location = _location(state, p)
    name = _name(state, p["tag"], where="tag") if p.get("tag") is not None else auto_name(state, location)
    status = _status(p)
    out: dict[str, Any] = {"tag": name, "location": location}
    if p.get("text") is not None:
        out["text"] = _text(p, "text", where="text")
    _require(status is None or "text" in out, "BAD_MEMO", "A status belongs to a memo", where="status", hint="Give the memo's text with it, or leave status out.")
    if status:
        out["status"] = status
    return name, out


def tag_updated(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = _tag(state, p)
    _may_change(author, tag["author"], "tag")
    out: dict[str, Any] = {"tag": name}
    if "location" in p:
        location = _location(state, p)
        if location != tag["location"]:
            out["location"] = location
    if p.get("new_name") is not None and p["new_name"] != name:
        out["new_name"] = _name(state, p["new_name"], where="new_name")
    _require(len(out) > 1, "NO_CHANGE", f"Nothing to change on tag {name!r}", where="tag", hint="Give a different location or new_name.")
    return name, out


def tag_deleted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = _tag(state, p)
    _may_change(author, tag["author"], "tag")
    return name, {"tag": name}


def tag_restored(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = _tag(state, p, deleted_ok=True)
    _require(tag["deleted"], "NO_CHANGE", f"Tag {name!r} is not deleted", where="tag")
    _may_change(author, tag["author"], "tag")
    return name, {"tag": name}


def _memo(tag: dict[str, Any], name: str, number: Any, *, deleted_ok: bool = False) -> dict[str, Any]:
    memo = next((m for m in tag["memos"] if m["memo"] == number), None) if isinstance(number, int) and not isinstance(number, bool) else None
    _require(memo is not None, "MEMO_MISSING", f"Tag {name!r} has no memo {number!r}", where="memo", hint=f"Its memos: {', '.join(str(m['memo']) for m in tag['memos']) or 'none'}.")
    if not deleted_ok:
        _require(not memo["deleted"], "MEMO_DELETED", f"Memo {number} of {name!r} was deleted", where="memo", hint="restore_memo brings it back.")
    return memo


def memo_written(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """A new memo under a tag (a reply when the tag has memos already), or a change to one."""
    name, tag = _tag(state, p)
    text = _text(p, "text", where="text")
    status = _status(p)
    out: dict[str, Any] = {"tag": name, "text": text}
    if p.get("memo") is not None:
        memo = _memo(tag, name, p["memo"])
        _may_change(author, memo["author"], "memo")
        out["memo"] = memo["memo"]
        if "status" in p and status != memo["status"]:
            out["status"] = status
        _require(text != memo["text"] or "status" in out, "NO_CHANGE", f"Memo {memo['memo']} of {name!r} already says this", where="text")
    elif status:
        out["status"] = status
    return name, out


def memo_deleted(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = _tag(state, p)
    memo = _memo(tag, name, p.get("memo"))
    _may_change(author, memo["author"], "memo")
    return name, {"tag": name, "memo": memo["memo"]}


def memo_restored(state: dict[str, Any], author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    name, tag = _tag(state, p)
    memo = _memo(tag, name, p.get("memo"), deleted_ok=True)
    _require(memo["deleted"], "NO_CHANGE", f"Memo {memo['memo']} of {name!r} is not deleted", where="memo")
    _may_change(author, memo["author"], "memo")
    return name, {"tag": name, "memo": memo["memo"]}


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
    tag = state["tags"][name]
    memos = [m for m in tag["memos"] if with_deleted or not m["deleted"]]
    known = set(state.get("tags", {}))
    live = {n for n, t in state.get("tags", {}).items() if not t["deleted"]}
    out: dict[str, Any] = {
        "tag": name,
        "author": tag["author"],
        "created_at_revision": tag["revision"],
        "location": describe_location(state, tag["location"]),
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


def _mentions(text: str, known: set[str], live: set[str]) -> list[dict[str, Any]]:
    """The tags a memo names with #name, each with where its #name starts in the text (in characters); a deleted one
    is marked so it can be shown dimmed."""
    found: dict[str, list[int]] = {}
    for match in MENTION_RE.finditer(text):
        if match[1] in known:
            found.setdefault(match[1], []).append(match.start())
    return [{"tag": name, "at": at, **({} if name in live else {"deleted": True})} for name, at in found.items()]


def listing(state: dict[str, Any], *, track: str | None = None, author: str | None = None, with_deleted: bool = False) -> list[dict[str, Any]]:
    out = []
    for name, tag in state.get("tags", {}).items():
        if tag["deleted"] and not with_deleted:
            continue
        if author is not None and tag["author"] != author and not any(m["author"] == author for m in tag["memos"]):
            continue
        if track is not None and not (tag["location"] and track in state["tracks"] and state["tracks"][track]["id"] in [t["id"] for t in tag["location"]["tracks"]]):
            continue
        out.append(view(state, name, with_deleted=with_deleted))
    return out


def brief(state: dict[str, Any]) -> list[dict[str, Any]]:
    """One line per live tag for the song summary: where it is and the start of its first memo."""
    out = []
    for name, tag in state.get("tags", {}).items():
        if tag["deleted"]:
            continue
        location = describe_location(state, tag["location"])
        memos = [m for m in tag["memos"] if not m["deleted"]]
        where: dict[str, Any] = {"whole_song": True} if location is None else {"missing": True} if location.get("missing") else {"labels": location["labels"]}
        out.append({"tag": name, **where, "memos": len(memos), "first_line": memos[0]["text"].splitlines()[0][:120] if memos else ""})
    return out


def mentions_agent(text: str, agent: str) -> bool:
    return agent in AGENT_MENTION_RE.findall(text)
