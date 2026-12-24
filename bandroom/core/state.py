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
from bandroom.jsonutil import decimal_whole, sha256_hex
from bandroom.midi.numbers import CENTS_PER_SEMITONE, DATA_BYTE_MIN, MAX_IN_128THS, SIGNED_7_BIT

SPECIAL_AUTHORS = ("human", "system")
# What a new song starts with where its creator gives nothing else: its key, tempo and time signature.
NEW_SONG = {"key": "C", "bpm": 120, "time_sig": "4/4"}
# Song info every song has, from its creation on, and `unset` never takes away: its title and starting values.
SONG_ALWAYS_SET = ("title", "key", "bpm", "time_sig")
# Lists of things placed on the song's bars. A rebar records not_played on a kept entry so that its written address
# can stay the same even when the new grid would play it.
SONG_PLACED = ("markers", "cue_points", "texts", "system_exclusive", "sequencer_specific")
SONG_UNSETTABLE = ("copyright", "sequence_number", "smpte_offset")  # song info with no default value: `unset` takes it away
TRACK_PLACED = ("instrument_changes", "mode_messages", "texts", "system_exclusive", "sequencer_specific")
# Track fields held only when the track has them, shown only then, and taken away by `unset` (they have no default
# value): its tunings and GS part settings, and the names it sends. One membership; a track shows the settings first,
# and `unset` lists the names first.
# A track's tuning and modulation depth range, sent as registered parameters (RPN 1, 2 and 5): each by its name, with
# (lowest, highest, whole numbers only). Their order is the order a track holds and shows them (``TRACK_TUNINGS``).
TUNING_SETTINGS = {
    "fine_tuning": (-CENTS_PER_SEMITONE, CENTS_PER_SEMITONE, False),
    "coarse_tuning": (*SIGNED_7_BIT, True),
    "modulation_depth_range": (DATA_BYTE_MIN, MAX_IN_128THS, False),  # semitones and 128ths of one (RPN 5's MSB and LSB)
}
TRACK_TUNINGS = tuple(TUNING_SETTINGS)
_TRACK_SETTINGS_HELD = (*TRACK_TUNINGS, "gs")
TRACK_NAMES_HELD = ("program_name", "device_name")
TRACK_EXTRAS = (*_TRACK_SETTINGS_HELD, *TRACK_NAMES_HELD)
TRACK_UNSETTABLE = (*TRACK_NAMES_HELD, *_TRACK_SETTINGS_HELD)
# The numbers in an instrument's body that choose its sound: program, bank (bank select MSB, CC0), bank LSB (CC32), and
# whether it is a drum kit.
PATCH_NUMBERS = ("program", "bank", "bank_lsb")
PATCH_FIELDS = (*PATCH_NUMBERS, "drums")


def require_project(state: dict[str, Any]) -> None:
    """Refuse a state whose project has not been created yet (NO_PROJECT)."""
    if state.get("song") is None:
        raise BandroomError("NO_PROJECT", "The project has not been created yet")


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


def hold(holder: dict[str, Any], key: str, value: Any) -> None:
    """Keep ``value`` at ``key`` while it holds something; an empty one takes the key away, as if never set."""
    if value:
        holder[key] = value
    else:
        holder.pop(key, None)


def merged_settings(current: dict[str, Any], changed: dict[str, Any]) -> dict[str, Any]:
    """Settings with ``changed`` laid over ``current``; a setting given as None goes back to its default (is dropped)."""
    return {k: v for k, v in {**current, **changed}.items() if v is not None}


def next_revision(state: dict[str, Any]) -> int:
    """The revision the next event recorded on ``state`` gets."""
    return state["revision"] + 1


def clone(state: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(state)


# --- reducer --------------------------------------------------------------


# The kinds of event, each by its one name: every table and check that handles a kind (its reducer here, its rule, its
# reply, whether it must change the song, whether its payload is read with the log's outline) names it from here.
PROJECT_CREATED, LIBRARY_ADDED = "project_created", "library_added"
SONG_INFO_SET, STRUCTURE_SET, EFFECTS_SET = "song_info_set", "structure_set", "effects_set"
TRACK_CREATED, TRACK_UPDATED, TRACK_DELETED, CLIPS_WRITTEN = "track_created", "track_updated", "track_deleted", "clips_written"
LYRICS_WRITTEN = "lyrics_written"
MIX_SET = "mix_set"
REVERTED = "reverted"
# Annotations: parts of the state about the song rather than the song itself (tags and their memos). A revert leaves them as they are.
ANNOTATION_KEYS = ("tags",)
# The events that write that part. Undo and redo step over them: they change nothing a revert would take back.
TAG_CREATED, TAG_UPDATED, TAG_DELETED, TAG_RESTORED = "tag_created", "tag_updated", "tag_deleted", "tag_restored"
MEMO_WRITTEN, MEMO_DELETED, MEMO_RESTORED = "memo_written", "memo_deleted", "memo_restored"
ANNOTATION_EVENTS = (TAG_CREATED, TAG_UPDATED, TAG_DELETED, TAG_RESTORED, MEMO_WRITTEN, MEMO_DELETED, MEMO_RESTORED)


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
    state["song"] = {k: p[k] for k in (*SONG_ALWAYS_SET, "template")}


def _song_info_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    song = state["song"]
    for key in (*SONG_ALWAYS_SET, *SONG_UNSETTABLE):
        if key in p:
            song[key] = p[key]
    for key in SONG_PLACED:  # held only while there are some
        if key in p:
            hold(song, key, p[key])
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
        hold(state["song"], field, entries)
    for track, fields in p.get("track_positions", {}).items():
        for field, entries in fields.items():
            hold(state["tracks"][track], field, entries)


def _effects_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    effects = {name: dict(settings) for name, settings in (state.get("effects") or {}).items() if name not in p.get("unset", [])}
    for effect, changed in p.items():
        if effect != "unset":
            hold(effects, effect, merged_settings(effects.get(effect, {}), changed))
    hold(state, "effects", effects)  # nothing set: the state is as if effects had never been touched


def _library_entries(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """The library items a track event brings with it, added first."""
    for entry in p.get("library", []):
        add_to_library(state, revision, author, entry)


def _track_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    _library_entries(state, revision, author, p)
    state["tracks"][p["track"]] = {
        "instrument": p["instrument"],
        "style": p["style"],
        "owner": p["owner"],
        "id": revision,
    }
    for key in ("mix", "bend_range", *_TRACK_SETTINGS_HELD):  # held only when given
        if key in p:
            state["tracks"][p["track"]][key] = p[key]


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    _library_entries(state, revision, author, p)
    track = state["tracks"][p["track"]]
    for key in ("instrument", "style", "bend_range", "owner", *TRACK_NAMES_HELD, *TRACK_TUNINGS):
        if key in p:
            track[key] = p[key]
    for key in TRACK_PLACED:  # held only while there are some
        if key in p:
            hold(track, key, p[key])
    for key in p.get("unset", []):
        track.pop(key, None)
    for key in ("mix", "gs"):  # null takes a mix level back to the instrument's default, a GS setting to the synthesizer's
        if key in p:
            hold(track, key, merged_settings(track.get(key, {}), p[key]))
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


def _lyrics_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """Lyrics written whole under their name, or taken away (no record); the song holds ``lyrics`` only while it has some."""
    lyrics = {name: record for name, record in (state.get("lyrics") or {}).items() if name != p["lyrics"]}
    if p["record"] is not None:
        lyrics[p["lyrics"]] = p["record"]
    hold(state, "lyrics", lyrics)


def _mix_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """The person's mix of tracks and sung lines, in one change: each one's levels laid over the ones it has, as a
    track update lays them. A sung line keeps everything else it holds (its words, fit and voice choices)."""
    for name, levels in p.get("tracks", {}).items():
        track = state["tracks"][name]
        hold(track, "mix", merged_settings(track.get("mix", {}), levels))
    for name, levels in p.get("lyrics", {}).items():
        record = state["lyrics"][name]
        hold(record, "mix", merged_settings(record.get("mix", {}), levels))


# --- tags and memos: about the song, kept apart from what a revert changes ----


FIRST_MEMO = 1  # the number of a tag's first memo: the one written with the tag, or else its first reply


def next_memo_number(memos: list[dict[str, Any]]) -> int:
    """The number a new memo under a tag gets."""
    return max((m["memo"] for m in memos), default=FIRST_MEMO - 1) + 1


def find_memo(memos: list[dict[str, Any]], number: Any) -> dict[str, Any] | None:
    """The memo with this number among ``memos``; None when there is none."""
    return next((m for m in memos if m["memo"] == number), None)


def _new_memo(number: int, p: dict[str, Any], author: str, revision: int) -> dict[str, Any]:
    """A memo as its first writing leaves it: its ``author`` is who wrote the text it holds, and ``started_by`` who wrote
    it first, with whom the right to change, delete and restore it stays (``tags._may_change``). ``started_by`` is
    read from the event that wrote it first, on every replay; no answer shows it."""
    return {"memo": number, "text": p["text"], "author": author, "started_by": author, "revision": revision, "status": p.get("status"), "deleted": False}


def _tag_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    memos = [_new_memo(FIRST_MEMO, p, author, revision)] if p.get("text") else []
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


def _deleted(deleted: bool) -> Callable[[dict[str, Any], int, str, dict[str, Any]], None]:
    """The handler that deletes (or restores) the tag an event names, or its memo when it names one."""
    def apply(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
        tag = state["tags"][p["tag"]]
        (find_memo(tag["memos"], p["memo"]) if "memo" in p else tag)["deleted"] = deleted
    return apply


def _memo_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    memos = state["tags"][p["tag"]]["memos"]
    memo = find_memo(memos, p["memo"])  # the rule numbered a new one
    if memo is not None:
        if p["text"] != memo["text"]:  # who wrote the text it holds now; a change of status alone writes none
            memo["author"] = author
        memo.update({"text": p["text"], "revision": revision})
        if "status" in p:
            memo["status"] = p["status"]
    else:
        memos.append(_new_memo(p["memo"], p, author, revision))


_HANDLERS = {
    PROJECT_CREATED: _project_created,
    SONG_INFO_SET: _song_info_set,
    LIBRARY_ADDED: add_to_library,
    STRUCTURE_SET: _structure_set,
    EFFECTS_SET: _effects_set,
    TRACK_CREATED: _track_created,
    TRACK_UPDATED: _track_updated,
    TRACK_DELETED: _track_deleted,
    TAG_CREATED: _tag_created,
    TAG_UPDATED: _tag_updated,
    TAG_DELETED: _deleted(True),
    TAG_RESTORED: _deleted(False),
    MEMO_WRITTEN: _memo_written,
    MEMO_DELETED: _deleted(True),
    MEMO_RESTORED: _deleted(False),
    CLIPS_WRITTEN: _clips_written,
    LYRICS_WRITTEN: _lyrics_written,
    MIX_SET: _mix_set,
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
        item_id, _, written = ref.rpartition("@")
        version = decimal_whole(written)
        return (ref, None) if version is None else (item_id, version)
    return ref, None


def library_ref(item_id: str, version: int) -> str:
    """A library reference pinned to one version."""
    return f"{item_id}@{version}"


def pinned_version(state: dict[str, Any], item_id: str, version: int | None) -> int | None:
    """The version a reference names; the latest when it names none."""
    return version if version is not None else latest_version(state, item_id)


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
    return library_ref(item_id, pinned_version(state, item_id, version))


def library_body(state: dict[str, Any], ref: str) -> dict[str, Any]:
    item_id, version = split_ref(ref)
    item = state["library"][item_id]
    return item["versions"][str(pinned_version(state, item_id, version))]["body"]


def is_drums(state: dict[str, Any], ref: str) -> bool:
    """Whether the library's instrument ``ref`` is a drum kit."""
    return body_drums(library_body(state, ref))


def body_drums(body: dict[str, Any]) -> bool:
    """Whether an instrument's body is a drum kit."""
    return bool(body.get("drums", False))


def written_patch(body: dict[str, Any]) -> tuple[int, int, int]:
    """An instrument body's program, bank and bank LSB as written, a bank it leaves out being 0."""
    return body["program"], body.get("bank", 0), body.get("bank_lsb", 0)


def patch_numbers(patch: tuple[int, int, int]) -> dict[str, int]:
    """A patch (program, bank, bank LSB: ``written_patch`` or a route's) under its numbers' names (``PATCH_NUMBERS``)."""
    return dict(zip(PATCH_NUMBERS, patch))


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


def track_names_by_id(state: dict[str, Any]) -> dict[int, str]:
    """Each track's name now, by its id (what holds a track across renames)."""
    return {track["id"]: name for name, track in state["tracks"].items()}
