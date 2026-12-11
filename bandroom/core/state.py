"""Project state: the result of replaying the event log from the start.

State is a plain JSON-compatible dict so it can be hashed and compared. Nothing
may depend on dict ordering: anything that needs an order carries it explicitly
(tracks have an ``id``, the revision that created them) or is sorted when read.

``apply_event`` trusts its input. Events are validated and normalized once,
before they are recorded (see ``rules.py``); replay only re-applies them.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from bandroom.errors import BandroomError
from bandroom.jsonutil import sha256_hex

SPECIAL_AUTHORS = ("human", "system")
# Track fields held only when the track has them, shown only then.
# Lists of things placed on the song's bars. A rebar records not_played on a kept entry so that its written address
# can stay the same even when the new grid would play it.
SONG_PLACED = ("markers", "cue_points", "texts", "system_exclusive", "sequencer_specific")
SONG_UNSETTABLE = ("copyright", "sequence_number", "smpte_offset")  # song info with no default value: `unset` takes it away
TRACK_PLACED = ("instrument_changes", "mode_messages", "texts", "system_exclusive", "sequencer_specific")
TRACK_EXTRAS = ("fine_tuning", "coarse_tuning", "modulation_depth_range", "gs", "program_name", "device_name")


def written_entry(item: dict[str, Any]) -> dict[str, Any]:
    """The entry as written, without its stored playback state."""
    return {key: value for key, value in item.items() if key != "not_played"}


def empty_state() -> dict[str, Any]:
    return {
        "revision": 0,
        "song": None,
        "library": {},
        "structure": None,
        "tracks": {},
        "clips": {},
    }


def state_hash(state: dict[str, Any]) -> str:
    return sha256_hex(state)


def clone(state: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(state)


# --- reducer --------------------------------------------------------------


REVERTED = "reverted"
# Annotations: parts of the state about the song rather than the song itself (tags and their memos). A revert leaves them as they are.
ANNOTATION_KEYS = ("tags",)
# The events that write that part. Undo and redo step over them: they change nothing a revert would take back.
ANNOTATION_EVENTS = ("tag_created", "tag_updated", "tag_deleted", "tag_restored", "memo_written", "memo_deleted", "memo_restored")


def apply_event(
    state: dict[str, Any],
    revision: int,
    author: str,
    type_: str,
    payload: dict[str, Any],
    *,
    state_at: Callable[[int], dict[str, Any]] | None = None,
) -> None:
    """Apply one event to ``state`` in place.

    A ``reverted`` event puts the song back as it was after an earlier event.
    That earlier state comes from ``state_at``, which whoever replays the log
    provides; the log itself stays append-only. What is kept about the song
    rather than in it (the annotations: tags and their memos) stays as it is.
    """
    if type_ == REVERTED:
        if state_at is None:
            raise BandroomError("NO_HISTORY", f"Event {revision} reverts to an earlier revision, which needs the event log", where=f"revision {revision}")
        earlier = state_at(payload["to_revision"])
        annotations = {key: state[key] for key in ANNOTATION_KEYS if key in state}
        state.clear()
        state.update({k: v for k, v in earlier.items() if k not in ANNOTATION_KEYS})
        state.update(annotations)  # tags point at tracks and sections by id, so they find them by any name
        state["revision"] = revision
        return
    handler = _HANDLERS.get(type_)
    if handler is None:
        raise BandroomError("UNKNOWN_EVENT", f"Event {revision} has unknown type {type_!r}", where=f"revision {revision}")
    handler(state, revision, author, payload)
    state["revision"] = revision


def _project_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["song"] = {k: p[k] for k in ("title", "key", "bpm", "time_sig", "template")}


def _song_info_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    song = state["song"]
    for key in ("title", "key", "bpm", "time_sig"):
        if key in p:
            song[key] = p[key]
    for key in SONG_UNSETTABLE:
        if key in p:
            song[key] = p[key]
    for key in SONG_PLACED:  # held only while there are some
        if key in p:
            if p[key]:
                song[key] = p[key]
            else:
                song.pop(key, None)
    for key in p.get("unset", []):
        song.pop(key, None)


def add_to_library(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """Add a version of a library item: a library_added event, or an instrument a track change brings with it."""
    item = state["library"].setdefault(p["item_id"], {"kind": p["kind"], "versions": {}})
    item["versions"][str(p["version"])] = {"body": p["body"], "description": p.get("description", ""), "author": author, "revision": revision}


def _structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["structure"] = {key: p[key] for key in ("sections", "occurrences", "occurrence_settings")}
    copies = p.get("copy_of", {})
    renamed = p.get("renamed", {})
    for by_section in state["clips"].values():
        copied = {
            name: {**by_section[source], "clip": {**by_section[source]["clip"], "section": name}, "revision": revision}
            for name, source in copies.items() if source in by_section
        }
        for source in renamed:
            by_section.pop(source, None)
        by_section.update(copied)
    for track, by_section in p.get("clips", {}).items():
        for section, update in by_section.items():
            state["clips"][track][section].update(update)
    for field, entries in p.get("song_positions", {}).items():
        if entries:
            state["song"][field] = entries
        else:
            state["song"].pop(field, None)
    for track, fields in p.get("track_positions", {}).items():
        for field, entries in fields.items():
            if entries:
                state["tracks"][track][field] = entries
            else:
                state["tracks"][track].pop(field, None)


def _effects_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    effects = {name: dict(settings) for name, settings in (state.get("effects") or {}).items() if name not in p.get("unset", [])}
    for effect, changed in p.items():
        if effect == "unset":
            continue
        merged = {**effects.get(effect, {}), **changed}
        merged = {k: v for k, v in merged.items() if v is not None}  # null takes a setting back to its default
        if merged:
            effects[effect] = merged
        else:
            effects.pop(effect, None)
    if effects:
        state["effects"] = effects
    else:  # nothing set: the state is as if effects had never been touched
        state.pop("effects", None)


def _track_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    for entry in p.get("library", []):
        add_to_library(state, revision, author, entry)
    state["tracks"][p["track"]] = {
        "instrument": p["instrument"],
        "style": p["style"],
        "owner": p["owner"],
        "id": revision,
    }
    for key in ("mix", "bend_range", "fine_tuning", "coarse_tuning", "modulation_depth_range", "gs"):  # held only when given
        if key in p:
            state["tracks"][p["track"]][key] = p[key]


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    for entry in p.get("library", []):
        add_to_library(state, revision, author, entry)
    track = state["tracks"][p["track"]]
    for key in ("instrument", "style", "bend_range", "owner", "program_name", "device_name", "fine_tuning", "coarse_tuning", "modulation_depth_range"):
        if key in p:
            track[key] = p[key]
    for key in TRACK_PLACED:  # held only while there are some
        if key in p:
            if p[key]:
                track[key] = p[key]
            else:
                track.pop(key, None)
    for key in p.get("unset", []):
        track.pop(key, None)
    for key in ("mix", "gs"):  # null takes a mix level back to the instrument's default, a GS setting to the synthesizer's
        if key in p:
            merged = {k: v for k, v in {**track.get(key, {}), **p[key]}.items() if v is not None}
            if merged:
                track[key] = merged
            else:
                track.pop(key, None)
    if "new_name" in p:  # the track keeps its id, so its order among the tracks and its tags
        state["tracks"][p["new_name"]] = state["tracks"].pop(p["track"])
        if p["track"] in state["clips"]:
            state["clips"][p["new_name"]] = state["clips"].pop(p["track"])


def _track_deleted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    del state["tracks"][p["track"]]
    state["clips"].pop(p["track"], None)


def _clips_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    track_clips = state["clips"].setdefault(p["track"], {})
    for entry in p["clips"]:
        clip = entry["clip"]
        track_clips[clip["section"]] = {
            "clip": clip,
            "compiled_hash": entry["compiled_hash"],
            "compiler": entry["compiler"],
            "author": author,
            "revision": revision,
        }


# --- tags and memos: about the song, kept apart from what a revert changes ----


def _tag_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    memos = []
    if p.get("text"):
        memos.append({"memo": 1, "text": p["text"], "author": author, "revision": revision, "status": p.get("status"), "deleted": False})
    state.setdefault("tags", {})[p["tag"]] = {
        "location": p["location"],
        "author": author,
        "revision": revision,
        "deleted": False,
        "memos": memos,
    }


def _tag_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    tags = state["tags"]
    tag = tags[p["tag"]]
    if "location" in p:
        tag["location"] = p["location"]
    if "new_name" in p:
        tags[p["new_name"]] = tags.pop(p["tag"])


def _tag_deleted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["tags"][p["tag"]]["deleted"] = True


def _tag_restored(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["tags"][p["tag"]]["deleted"] = False


def _memo_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    memos = state["tags"][p["tag"]]["memos"]
    memo = next((m for m in memos if m["memo"] == p["memo"]), None)  # the rule numbered a new one
    if memo is not None:
        memo.update({"text": p["text"], "revision": revision})
        if "status" in p:
            memo["status"] = p["status"]
    else:
        memos.append({"memo": p["memo"], "text": p["text"], "author": author, "revision": revision, "status": p.get("status"), "deleted": False})


def _memo_deleted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    next(m for m in state["tags"][p["tag"]]["memos"] if m["memo"] == p["memo"])["deleted"] = True


def _memo_restored(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    next(m for m in state["tags"][p["tag"]]["memos"] if m["memo"] == p["memo"])["deleted"] = False


_HANDLERS = {
    "project_created": _project_created,
    "song_info_set": _song_info_set,
    "library_added": add_to_library,
    "structure_set": _structure_set,
    "effects_set": _effects_set,
    "track_created": _track_created,
    "track_updated": _track_updated,
    "track_deleted": _track_deleted,
    "tag_created": _tag_created,
    "tag_updated": _tag_updated,
    "tag_deleted": _tag_deleted,
    "tag_restored": _tag_restored,
    "memo_written": _memo_written,
    "memo_deleted": _memo_deleted,
    "memo_restored": _memo_restored,
    "clips_written": _clips_written,
}

EVENT_TYPES = (*_HANDLERS, REVERTED)


# --- queries ----------------------------------------------------------------


def latest_version(state: dict[str, Any], item_id: str) -> int | None:
    item = state["library"].get(item_id)
    if not item:
        return None
    return max(int(v) for v in item["versions"])


def split_ref(ref: str) -> tuple[str, int | None]:
    if "@" in ref:
        item_id, _, version = ref.rpartition("@")
        if not version.isdigit():
            return ref, None
        return item_id, int(version)
    return ref, None


def resolve_ref(state: dict[str, Any], ref: str, kind: str, *, where: str) -> str:
    """Pin a library reference to ``id@version`` or raise LIBRARY_MISSING."""
    item_id, version = split_ref(str(ref))
    item = state["library"].get(item_id)
    if item is None or (version is not None and str(version) not in item["versions"]):
        known = sorted(i for i, it in state["library"].items() if it["kind"] == kind)
        raise BandroomError(
            "LIBRARY_MISSING",
            f"Library item {ref!r} does not exist",
            where=where,
            hint=f"Existing {kind} items: {', '.join(known) or 'none'}. For an instrument, give a General MIDI program number or name instead.",
        )
    if item["kind"] != kind:
        raise BandroomError("LIBRARY_KIND", f"{item_id!r} is a {item['kind']}, not a {kind}", where=where)
    return f"{item_id}@{version if version is not None else latest_version(state, item_id)}"


def library_body(state: dict[str, Any], ref: str) -> dict[str, Any]:
    item_id, version = split_ref(ref)
    item = state["library"][item_id]
    return item["versions"][str(version if version is not None else latest_version(state, item_id))]["body"]


def is_drums(state: dict[str, Any], ref: str) -> bool:
    """Whether the library's instrument ``ref`` is a drum kit."""
    return bool(library_body(state, ref).get("drums", False))


def agents(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Latest body of every agent, keyed by agent id."""
    out = {}
    for item_id, item in sorted(state["library"].items()):
        if item["kind"] == "agent":
            out[item_id] = library_body(state, item_id)
    return out


def main_agent(state: dict[str, Any]) -> str | None:
    for agent_id, body in agents(state).items():
        if body.get("role") == "main":
            return agent_id
    return None


def created_at_revision(state: dict[str, Any]) -> int:
    """The change that finished setting the song up: its main agent was registered. A revert stops here."""
    main = main_agent(state)
    if main is None:
        return 1
    return min(version["revision"] for version in state["library"][main]["versions"].values())


def role_of(state: dict[str, Any], author: str) -> str | None:
    if author in SPECIAL_AUTHORS:
        return author
    body = agents(state).get(author)
    return body.get("role") if body else None


def ordered_tracks(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The tracks in the order they were created."""
    return sorted(state["tracks"].items(), key=lambda kv: kv[1]["id"])
