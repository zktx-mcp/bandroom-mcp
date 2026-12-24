"""Tags and memos: names on parts of the song, and free-form notes under them.

A tag marks some tracks over some bars, or the whole song when it has no
location. It holds memos: the first one says what the tag is about, the rest
are replies. The person and every agent may write them; an agent changes or
deletes only the tags it made and the memos whose text it wrote, the person
anything. A memo's ``author`` is who wrote its current text: once the person
rewrites an agent's memo, it is the person's to change. An agent does not
delete a tag that holds a memo of the person's, deleted or not, since a memo
comes back only with its tag. They are about the song, not in it: each is
deleted and restored on its own, and the MIDI file does not carry them.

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
from collections.abc import Callable, Hashable, Iterator
from typing import Any

from bandroom.core.layout import Layout, Occurrence, among, bar_labels, bars_text, section_names_by_id, song_layout
from bandroom.core.inputs import find_name, name_key, require_new_name, song_bars, track_names
from bandroom.core.state import (
    MEMO_DELETED, MEMO_RESTORED, MEMO_WRITTEN, TAG_CREATED, TAG_DELETED, TAG_RESTORED, TAG_UPDATED, find_memo, next_memo_number,
    track_names_by_id,
)
from bandroom.dsl.parse import shifted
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


def tags_by_revision(state: dict[str, Any]) -> dict[int, tuple[str, dict[str, Any]]]:
    """Every tag (deleted ones too) by the revision it was made at (its id: what stays when it is renamed), with its
    name now."""
    return {tag["revision"]: (name, tag) for name, tag in state.get("tags", {}).items()}


def tag_made_at(state: dict[str, Any], created_at_revision: Any) -> str | None:
    """The name, now, of the tag made at ``created_at_revision``; None when no tag was made there."""
    found = tags_by_revision(state).get(created_at_revision) if isinstance(created_at_revision, Hashable) else None
    return found[0] if found else None


def tag_named(state: dict[str, Any], created_at_revision: Any) -> str:
    """The name, now, of the tag made at ``created_at_revision`` (``tag_made_at``); TAG_MISSING when no tag was made
    there."""
    name = tag_made_at(state, created_at_revision)
    require(name is not None, "TAG_MISSING", f"No tag made at revision {created_at_revision!r}", where="tag", hint=_tag_hint(state))
    return name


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
    return f"Tags: {', '.join(live_tags(state)[:30]) or 'none'}. get_tags lists them."


def _may_change(author: str, holder: str, what: str) -> None:
    """Whether ``author`` may change, delete or restore a tag or memo: the person may, and whoever made the tag or
    wrote the memo's text (``holder``: the ``author`` of either). A change of a memo's status alone leaves it with
    whoever wrote its text."""
    if author != "human" and author != holder:
        raise BandroomError(
            "NOT_AUTHOR",
            f"This {what} was {'written' if what == 'memo' else 'made'} by {holder}",
            hint="An agent changes only the tags it made and the memos whose text it wrote. Reply with write_memo instead, or ask the person.",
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
             "from_bar": shifted(first, o.start_bar, 1), "to_bar": shifted(last, o.start_bar, 1)}
            for o, first, last in layout.crossing(from_bar, to_bar)
        ],
    }


def located(state: dict[str, Any], layout: Layout, entry: dict[str, Any]) -> tuple[Occurrence, int, int] | None:
    """The occurrence a location's section entry names (by its section's id and the occurrence's number), when the
    song plays it and reaches the entry's first bar, with the first and last of the entry's bars it plays (counted in
    the occurrence; the last as far as it reaches); None when that music is no longer in the song. Where the tag is
    now and how its range moves under a rebar both start here."""
    name = section_names_by_id((state.get("structure") or {}).get("sections", {})).get(entry["id"])
    occurrences = layout.of(name) if name else []
    if not among(len(occurrences), entry["occurrence"]):
        return None
    occurrence = occurrences[shifted(entry["occurrence"], 1, 0)]
    return (occurrence, entry["from_bar"], min(entry["to_bar"], occurrence.bars)) if among(occurrence.bars, entry["from_bar"]) else None


def describe_location(state: dict[str, Any], layout: Layout, location: dict[str, Any] | None) -> dict[str, Any] | None:
    """Where a location is in the song now (laid out as ``layout``): its stretches of song bars and labels, or ``missing`` when its music is gone."""
    if location is None:
        return None
    section_names = section_names_by_id((state.get("structure") or {}).get("sections", {}))
    track_names = track_names_by_id(state)
    tracks = [track_names.get(track["id"], track["name"]) for track in location["tracks"]]
    gone = [track["name"] for track in location["tracks"] if track["id"] not in track_names]
    sections, spans, lost = [], [], False
    for entry in location["sections"]:
        name = section_names.get(entry["id"])
        sections.append({"section": name or entry["name"], **{k: entry[k] for k in ("occurrence", "from_bar", "to_bar")}})
        found = located(state, layout, entry)
        if found is None:
            lost = True  # the section, or this occurrence of it, is no longer in the song
            continue
        occurrence, first, last = found
        spans.append((shifted(first, 1, occurrence.start_bar), shifted(last, 1, occurrence.start_bar)))
    # the tracks by name as the song calls them now, and by id: what the studio joins a tag to a track by
    out: dict[str, Any] = {"tracks": tracks, "track_ids": [track["id"] for track in location["tracks"]], "sections": sections}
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
    out["labels"] = bar_labels(tracks, texts)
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


def tag_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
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


def tag_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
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


def _deletion(deleting: bool, *, of_memo: bool) -> Callable[[dict[str, Any], int, str, dict[str, Any]], tuple[str | None, dict[str, Any]]]:
    """The rule that deletes (``deleting``) or restores a tag, or one of its memos (``of_memo``): whoever may change it
    may (``_may_change``), and only a deleted one is restored. Only a live tag's memos are deleted or restored, so an
    agent does not delete a tag holding a memo of the person's, even a deleted one the person could restore."""
    def prepare(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        name, tag = tag_of(state, p.get("tag"), deleted_ok=not deleting and not of_memo)
        target = _memo(tag, name, p.get("memo"), deleted_ok=not deleting) if of_memo else tag
        what = "memo" if of_memo else "tag"
        if not deleting:
            called = f"Memo {target['memo']} of {name!r}" if of_memo else f"Tag {name!r}"
            require(target["deleted"], "NO_CHANGE", f"{called} is not deleted", where=what)
        _may_change(author, target["author"], what)
        if deleting and not of_memo and author != "human":
            held = [m["memo"] for m in tag["memos"] if m["author"] == "human"]
            require(
                not held, "NOT_AUTHOR", f"Tag {name!r} holds the person's memo {', '.join(map(str, held))}", where="tag",
                hint="Only the person deletes a tag holding their memo. Ask the person, or reply with write_memo.",
            )
        return name, {**_recorded(name, tag), **({"memo": target["memo"]} if of_memo else {})}
    return prepare


def _memo(tag: dict[str, Any], name: str, number: Any, *, deleted_ok: bool = False) -> dict[str, Any]:
    memo = find_memo(tag["memos"], number) if is_whole(number) else None
    require(memo is not None, "MEMO_MISSING", f"Tag {name!r} has no memo {number!r}", where="memo", hint=f"Its memos: {', '.join(str(m['memo']) for m in tag['memos']) or 'none'}.")
    if not deleted_ok:
        require(not memo["deleted"], "MEMO_DELETED", f"Memo {number} of {name!r} was deleted", where="memo", hint="restore_memo brings it back.")
    return memo


def memo_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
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
        out["memo"] = next_memo_number(tag["memos"])
        if status:
            out["status"] = status
    return name, out


PREPARERS = {
    TAG_CREATED: tag_created,
    TAG_UPDATED: tag_updated,
    TAG_DELETED: _deletion(True, of_memo=False),
    TAG_RESTORED: _deletion(False, of_memo=False),
    MEMO_WRITTEN: memo_written,
    MEMO_DELETED: _deletion(True, of_memo=True),
    MEMO_RESTORED: _deletion(False, of_memo=True),
}


# --- reading ---------------------------------------------------------------


def view(state: dict[str, Any], name: str, *, with_deleted: bool = False) -> dict[str, Any]:
    """One tag with its memos and where it is in the song now."""
    return _view(state, song_layout(state), name, with_deleted=with_deleted)


def shown(item: dict[str, Any], *, with_deleted: bool) -> bool:
    """Whether a tag or a memo is shown: a deleted one only when the deleted ones are asked for."""
    return with_deleted or not item["deleted"]


def live_tags(state: dict[str, Any]) -> list[str]:
    """The names of the tags not deleted."""
    return [name for name, tag in state.get("tags", {}).items() if shown(tag, with_deleted=False)]


def _view(state: dict[str, Any], layout: Layout, name: str, *, with_deleted: bool) -> dict[str, Any]:
    tag = state["tags"][name]
    memos = [m for m in tag["memos"] if shown(m, with_deleted=with_deleted)]
    known = {name_key(n): n for n in state.get("tags", {})}
    live = set(live_tags(state))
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


def authors(tag: dict[str, Any], *, with_deleted: bool) -> list[str]:
    """Whose a tag is, as get_tags filters by author: who made it and who wrote the text one of its memos shown holds
    (a memo's ``author``; the deleted ones too, ``with_deleted``)."""
    return sorted({tag["author"], *(m["author"] for m in tag["memos"] if shown(m, with_deleted=with_deleted))})


def listing(state: dict[str, Any], layout: Layout, *, track: str | None = None, author: str | None = None, with_deleted: bool = False) -> list[dict[str, Any]]:
    """The tags (laid out as ``layout``), with their memos: all, or those on a track or by an author (who made the tag
    or wrote the text of one of the memos shown)."""
    out = []
    on = None if track is None else find_name(state["tracks"], track)
    for name, tag in state.get("tags", {}).items():
        if not shown(tag, with_deleted=with_deleted):
            continue
        if track is not None and not (tag["location"] and on is not None and state["tracks"][on]["id"] in [t["id"] for t in tag["location"]["tracks"]]):
            continue
        if author is None or author in authors(tag, with_deleted=with_deleted):
            out.append(_view(state, layout, name, with_deleted=with_deleted))
    return out


def mentions_agent(text: str, agent: str) -> bool:
    """Whether ``text`` calls ``agent`` as @agent_id. A period that ends the written id ends a sentence (no id ends in
    one): "@ai.main." calls ai.main. Any other character that can continue the written id (a letter, a digit, '_',
    '-', or a period before more of it) makes it another name."""
    return agent in (token.rstrip(".") for token in AGENT_MENTION_RE.findall(text))
