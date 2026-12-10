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

from bandroom.dsl.compile_notes import CLIP_FIELDS
from bandroom.errors import BandroomError
from bandroom.jsonutil import sha256_hex

SPECIAL_AUTHORS = ("human", "system")
# Track fields held only when the track has them, shown only then.
# Lists of things placed on the song's bars: the song's own and each track's. They stay on their bars when the song
# changes, so a shortened song may keep some on bars or beats it no longer has; those are kept but not played.
SONG_PLACED = ("time_sig_changes", "key_changes", "markers", "cue_points", "texts", "system_exclusive", "sequencer_specific")
SONG_UNSETTABLE = ("copyright", "sequence_number", "smpte_offset")  # song info with no default value: `unset` takes it away
TRACK_PLACED = ("instrument_changes", "mode_messages", "texts", "system_exclusive", "sequencer_specific")
TRACK_EXTRAS = ("fine_tuning", "coarse_tuning", "modulation_depth_range", "gs", "instrument_changes", "mode_messages", "system_exclusive", "sequencer_specific", "program_name", "device_name", "texts")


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
    for key in ("title", "key", "time_sig"):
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
    _restate_compiled(state, p)


def _restate_compiled(state: dict[str, Any], p: dict[str, Any]) -> None:
    """Clips compiled again for new bars (a new structure or new time signatures) record what they compile to now."""
    for track, by_section in (p.get("compiled") or {}).items():
        for section, compiled in by_section.items():
            state["clips"][track][section].update(compiled)


def add_to_library(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """Add a version of a library item: a library_added event, or an instrument a track change brings with it."""
    item = state["library"].setdefault(p["item_id"], {"kind": p["kind"], "versions": {}})
    item["versions"][str(p["version"])] = {"body": p["body"], "description": p.get("description", ""), "author": author, "revision": revision}


def _structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    old_ids = (state.get("structure") or {}).get("section_ids", {})
    names = list(dict.fromkeys(section["name"] for section in p["sections"]))
    copies = p.get("copy_of") or {}
    # A section keeps its id under its name. A copy whose source leaves the song is that section renamed: it takes the
    # source's id, and with it the tags on it. Any other new section gets a new id.
    ids = {}
    for i, name in enumerate(names):
        source = copies.get(name)
        if name in old_ids:
            ids[name] = old_ids[name]
        elif source is not None and source not in names and old_ids[source] not in ids.values():
            ids[name] = old_ids[source]
        else:
            ids[name] = f"{revision}.{i}"
    state["structure"] = {"sections": p["sections"], "section_ids": ids, "chords": p["chords"], "tempo_map": p["tempo_map"]}
    # A new section may start as a copy of an existing one: every track's clip comes along under the new name.
    for target, source in copies.items():
        for by_section in state["clips"].values():
            if source in by_section and target not in by_section:
                entry = by_section[source]
                by_section[target] = {**entry, "clip": {**entry["clip"], "section": target}, "revision": revision}
    # Clips of sections that left the song go with them (the rules only let a section leave when it is empty or copied).
    for by_section in state["clips"].values():
        for gone in [name for name in by_section if name not in names]:
            del by_section[gone]
    _restate_compiled(state, p)


def _tempo_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["structure"] = {**state["structure"], "tempo_map": p["tempo_map"]}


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
    "tempo_set": _tempo_set,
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


def clip_is_empty(clip: dict[str, Any]) -> bool:
    """A clip that plays nothing: none of its fields but where it is and what kind holds anything."""
    return not any(clip.get(field) for field in CLIP_FIELDS - {"section", "kind"})


def track_is_empty(state: dict[str, Any], track_name: str) -> bool:
    """Whether the track plays nothing: no notes and no automation in any clip."""
    return all(clip_is_empty(entry["clip"]) for entry in state["clips"].get(track_name, {}).values())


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
