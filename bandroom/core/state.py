"""Project state: the result of replaying the event log from the start.

State is a plain JSON-compatible dict so it can be hashed and compared. Nothing
may depend on dict ordering: anything that needs an order carries it explicitly
(tracks have an ``id``, allocated in creation order) or is sorted when read.

``apply_event`` trusts its input. Events are validated and normalized once,
before they are recorded (see ``rules.py``); replay only re-applies them.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from bandroom.dsl.parse import tick_number
from bandroom.errors import BandroomError
from bandroom.jsonutil import decimal_whole, sha256_hex
from bandroom.midi.numbers import CENTS_PER_SEMITONE, DATA_BYTE_MIN, MAX_IN_128THS, SIGNED_7_BIT

SPECIAL_AUTHORS = ("human", "system")
# What a new song starts with where its creator gives nothing else: its key, tempo and time signature.
NEW_SONG = {"key": "C", "bpm": 120, "time_sig": "4/4"}
# Song info every song has, from its creation on, and `unset` never takes away: its title and starting values.
SONG_ALWAYS_SET = ("title", "key", "bpm", "time_sig")
# Lists of things placed at an address in a section, by the section's id. An entry with KEPT_SILENT is one a rebar found
# out of play: it keeps the address it was written at and stays silent even where the new bars have such a place, until
# another edit opens that place again (``core.signature``). Reads show it, so it is told from one written to play.
SONG_PLACED = ("markers", "cue_points", "texts", "system_exclusive", "sequencer_specific", "channel_prefixes", "file_events")
KEPT_SILENT = "kept_silent"
# Where a MIDI track of the file ends (its End of Track), an address held only when written: of the song for the
# conductor track, and of each instrument track.
TRACK_END = "track_end"
# Groups of settings held by name, each group only while something in it is set: a change lays its settings over the ones
# held, null takes one back to its default, and `unset` takes the group away. ``synthesizer``: what the song or a track
# sets on the synthesizer that no MIDI message carries (``export/synthesizer.py``).
SONG_GROUPS = ("synthesizer",)
# Song info with no value of its own until written: `unset` takes it away. ``metronome``: what the file's time signature
# events say of the metronome click where a section says nothing else.
SONG_UNSETTABLE = ("copyright", "sequence_number", "smpte_offset", "metronome", TRACK_END, *SONG_GROUPS)
TRACK_PLACED = ("instrument_changes", "mode_messages", "channel_messages", "texts", "system_exclusive", "sequencer_specific", "channel_prefixes", "file_events")
# Where an instrument track's messages go (``core.destinations``), from its creation on and never taken away: its MIDI port
# and its channel of that port, both counted from 1.
TRACK_DESTINATION = ("port", "channel")
# The further channels an instrument track sets up at its start, each ``{"channel"}`` with the ``port`` it names; held only
# while there are some.
SETUP_CHANNELS = "setup_channels"
# Whether an instrument track sends its instrument at its start: its program and banks, what makes its channel a drum part
# or a normal one for it, and the levels an instrument has by default. Held only as False: the track then plays whatever
# its channel has, and sends at its start what was written for it alone.
INSTRUMENT_AT_START = "instrument_at_start"
# Track fields held only when the track has them, shown only then, and taken away by `unset`: its bend range, tunings and
# groups of settings (``TRACK_GROUPS``: its GS and XG part settings and the synthesizer's), and the names it sends.
# One membership; a track shows the settings first, and `unset` lists the names first.
# A track's tuning and modulation depth range, sent as registered parameters (RPN 1, 2 and 5): each by its name, with
# (lowest, highest, whole numbers only). Their order is the order a track holds and shows them (``TRACK_TUNINGS``).
TUNING_SETTINGS = {
    "fine_tuning": (-CENTS_PER_SEMITONE, CENTS_PER_SEMITONE, False),
    "coarse_tuning": (*SIGNED_7_BIT, True),
    "modulation_depth_range": (DATA_BYTE_MIN, MAX_IN_128THS, False),  # semitones and 128ths of one (RPN 5's MSB and LSB)
}
TRACK_TUNINGS = tuple(TUNING_SETTINGS)
TRACK_GROUPS = ("gs", "xg", "synthesizer")
# What an entry of each of these lists says beside its address and ``tick_order``, but ``system_exclusive``'s
# (``export.exclusive_entries``): those the song and a track have alike, the song's and a track's. And which of a port and a
# channel an entry may name.
PLACED_TAKES = {"file_events": ("meta", "packet", "note_on", "note_off", "velocity", "data", "controller", "value", "channel_message"), "sequencer_specific": ("data",), "channel_prefixes": ("channel",)}
SONG_TAKES = {"markers": ("text",), "cue_points": ("text",), "texts": ("text",), **PLACED_TAKES}
TRACK_TAKES = {
    "texts": ("text", "kind"),
    "instrument_changes": ("instrument", "midi_instrument_name", "program_name"),
    "mode_messages": ("message", "channels", "on"),
    "channel_messages": ("controller", "program", "pitch_bend", "value", "program_name"),
    **PLACED_TAKES,
}
PLACED_ROUTES = {"file_events": TRACK_DESTINATION, **dict.fromkeys(("instrument_changes", "mode_messages", "channel_messages", "system_exclusive"), TRACK_DESTINATION), "channel_prefixes": ("port",)}
# A track's bend range is one of them: one that gives none sends none, and its channel keeps the range it has there, the
# synthesizer's own 2 semitones or another track's.
_TRACK_SETTINGS_HELD = ("bend_range", *TRACK_TUNINGS, *TRACK_GROUPS)
# The names a track sends at its start. ``midi_instrument_name`` stands in place of the instrument's own name in the file's
# instrument name event, and ``file_author`` in place of the author text; an empty one sends none.
TRACK_NAMES_HELD = ("program_name", "device_name", "midi_instrument_name", "file_author")
TRACK_EXTRAS = (*_TRACK_SETTINGS_HELD, *TRACK_NAMES_HELD)
TRACK_UNSETTABLE = (*TRACK_NAMES_HELD, TRACK_END, *_TRACK_SETTINGS_HELD)
# A vocal track (``kind`` VOCAL): it shares a track's name, id, order, owner, mix and mute, and holds instead of an
# instrument and clips what sings and what is sung. Its settings say what sings its words (``core.lyrics``): the
# voicebank and its color, the vocoder, and by language how it is pronounced and the lexicons, each held only when
# given and taken away by `unset`. Its words are written whole by write_lyrics and cleared by it alone: the text, its
# language and marks, and its fit. How its notes are sung is its ``expression``, written by write_expression alone and
# held only while there is some: neither its words nor its settings, so writing those keeps it (``core.expression``). A
# track made without a kind, or with INSTRUMENT, is an instrument track, which holds no kind.
INSTRUMENT, VOCAL = "instrument", "vocal"
VOCAL_SETTINGS = ("voice", "voice_color", "vocoder", "pronunciation", "lexicons")
WORDS = ("text", "language", "marks", "fit")
# The numbers in an instrument's body that choose its sound: program, bank (bank select MSB, CC0), bank LSB (CC32), and
# whether it is a drum kit.
PATCH_NUMBERS = ("program", "bank", "bank_lsb")
PATCH_FIELDS = (*PATCH_NUMBERS, "drums")


def require_project(state: dict[str, Any]) -> None:
    """Refuse a state whose project has not been created yet (NO_PROJECT)."""
    if state.get("song") is None:
        raise BandroomError("NO_PROJECT", "The project has not been created yet")


def written_entry(item: dict[str, Any]) -> dict[str, Any]:
    """A placed entry without whether a rebar left it silent (``KEPT_SILENT``): what is known of it across that."""
    return {key: value for key, value in item.items() if key != KEPT_SILENT}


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
# reply, whether it must change the song) names it from here.
PROJECT_CREATED, LIBRARY_ADDED = "project_created", "library_added"
SONG_INFO_SET, STRUCTURE_SET, EFFECTS_SET = "song_info_set", "structure_set", "effects_set"
TRACK_CREATED, TRACK_UPDATED, TRACK_DELETED, CLIPS_WRITTEN = "track_created", "track_updated", "track_deleted", "clips_written"
LYRICS_WRITTEN, EXPRESSION_WRITTEN = "lyrics_written", "expression_written"
MIX_SET = "mix_set"
WORK_LOCK_SET = "work_lock_set"
TRACK_LOCKS_SET = "track_locks_set"
MIDI_PATCHED = "midi_patched"
MIDI_IMPORTED = "midi_imported"
# Annotations: parts of the state about the song rather than the song itself (tags and their memos).
ANNOTATION_KEYS = ("tags",)
# The events that write that part: each tag and memo is deleted and restored by its own event.
TAG_CREATED, TAG_UPDATED, TAG_DELETED, TAG_RESTORED = "tag_created", "tag_updated", "tag_deleted", "tag_restored"
MEMO_WRITTEN, MEMO_DELETED, MEMO_RESTORED = "memo_written", "memo_deleted", "memo_restored"
ANNOTATION_EVENTS = (TAG_CREATED, TAG_UPDATED, TAG_DELETED, TAG_RESTORED, MEMO_WRITTEN, MEMO_DELETED, MEMO_RESTORED)


def apply_event(state: dict[str, Any], revision: int, author: str, type_: str, payload: dict[str, Any]) -> None:
    """Apply one event to ``state`` in place. The state keeps parts of ``payload`` as they are, and later events change
    them in place (a mix change in the mix that was written): give a payload no one else keeps."""
    handler = _HANDLERS.get(type_)
    if handler is None:
        raise BandroomError("UNKNOWN_EVENT", f"Event {revision} has unknown type {type_!r}", where=f"revision {revision}")
    handler(state, revision, author, payload)
    state["revision"] = revision


def _project_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["song"] = {k: p[k] for k in (*SONG_ALWAYS_SET, "template")}


def _song_info_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    song = state["song"]
    if (header := song.get("midi_file")) and "opening" in header:
        if "metronome" in p:
            header["opening"].setdefault("time_sig", 0)
        for field in (*SONG_ALWAYS_SET, "copyright", "sequence_number", "smpte_offset"):
            if field in p:
                header["opening"].setdefault(field, 0)
    for key in (*SONG_ALWAYS_SET, *SONG_UNSETTABLE):
        if key in p and key not in SONG_GROUPS:
            song[key] = p[key]
    for key in SONG_PLACED:  # held only while there are some
        if key in p:
            hold(song, key, p[key])
    for key in p.get("unset", []):
        song.pop(key, None)
    for key in SONG_GROUPS:
        if key in p:
            hold(song, key, merged_settings(song.get(key, {}), p[key]))


def add_to_library(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """Add a version of a library item: a library_added event, or an instrument a track change brings with it."""
    item = state["library"].setdefault(p["item_id"], {"kind": p["kind"], "versions": {}})
    item["versions"][str(p["version"])] = {"body": p["body"], "description": p.get("description", ""), "author": author, "revision": revision}


def rename_sections(state: dict[str, Any], renamed: dict[str, str]) -> None:
    """Give sections other names: ``renamed``, by the name each has. Its clips go by its name; everything else that
    belongs to it is held by its id."""
    structure = state["structure"]
    structure["sections"] = {renamed.get(name, name): section for name, section in structure["sections"].items()}
    structure["order"] = [renamed.get(name, name) for name in structure["order"]]
    for track, by_section in state["clips"].items():
        state["clips"][track] = {
            renamed.get(name, name): {**entry, "clip": {**entry["clip"], "section": renamed[name]}} if name in renamed else entry
            for name, entry in by_section.items()
        }


def _structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """The sections and their order as the change leaves them, with what it changed of what belongs to them: clips, by
    the fields that changed (a copied one: all of them), the lists placed on the song and its tracks, and the words and
    expression of the vocal tracks a copy took in."""
    if "renamed" in p:
        rename_sections(state, p["renamed"])
    state["structure"] = {key: p[key] for key in ("sections", "order")}
    for track, by_section in p.get("clips", {}).items():
        for section, update in by_section.items():
            state["clips"].setdefault(track, {}).setdefault(section, {}).update(update)
    for holder, fields in ((state["song"], p.get("song_positions", {})),
                           *((state["tracks"][track], fields) for track, fields in (*p.get("track_positions", {}).items(), *p.get("vocals", {}).items()))):
        for field, value in fields.items():
            hold(holder, field, value)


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


def next_track_id(state: dict[str, Any]) -> int:
    """One change can create several tracks. Their IDs survive renames and are never reused on deletion."""
    return state.get("last_track_id", 0) + 1


def _track_created(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    _library_entries(state, revision, author, p)
    state["last_track_id"] = track_id = next_track_id(state)
    if p.get("kind") == VOCAL:
        state["tracks"][p["track"]] = {"kind": VOCAL, "owner": p["owner"], "id": track_id}
        for key in ("mix", *VOCAL_SETTINGS):  # held only when given
            if key in p:
                state["tracks"][p["track"]][key] = p[key]
        return
    state["tracks"][p["track"]] = {
        "instrument": p["instrument"],
        "style": p["style"],
        "owner": p["owner"],
        "id": track_id,
        **{key: p[key] for key in TRACK_DESTINATION},
    }
    for key in ("mix", SETUP_CHANNELS, INSTRUMENT_AT_START, "file_track", "file_metadata", *TRACK_PLACED, *TRACK_UNSETTABLE):  # held only when given
        if key in p:
            state["tracks"][p["track"]][key] = p[key]


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    _library_entries(state, revision, author, p)
    track = state["tracks"][p["track"]]
    for key in ("instrument", "style", "bend_range", "owner", *TRACK_DESTINATION, *TRACK_NAMES_HELD, TRACK_END, *TRACK_TUNINGS, *VOCAL_SETTINGS):
        if key in p:
            track[key] = p[key]
    for key in (SETUP_CHANNELS, *TRACK_PLACED):  # held only while there are some
        if key in p:
            hold(track, key, p[key])
    if INSTRUMENT_AT_START in p:  # held only while the track leaves its instrument out
        if p[INSTRUMENT_AT_START]:
            track.pop(INSTRUMENT_AT_START, None)
        else:
            track[INSTRUMENT_AT_START] = False
    for key in p.get("unset", []):
        track.pop(key, None)
    for key in ("mix", *TRACK_GROUPS):  # null takes a mix level back to the instrument's default, a setting of a group to the synthesizer's
        if key in p:
            hold(track, key, merged_settings(track.get(key, {}), p[key]))
    if "new_name" in p:  # the track keeps its id, so its order among the tracks
        state["tracks"][p["new_name"]] = state["tracks"].pop(p["track"])
        if p["track"] in state["clips"]:
            state["clips"][p["new_name"]] = state["clips"].pop(p["track"])


def _track_deleted(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    removed = state["tracks"].pop(p["track"])
    if "file_track" in removed and TRACK_END in removed:
        sibling = next((track for _, track in instrument_tracks(state) if track.get("file_track") == removed["file_track"]), None)
        if sibling:
            sibling.setdefault(TRACK_END, removed[TRACK_END])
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
    """A vocal track's words written whole, or cleared (no words): its other settings, its mix and the audio kept
    for it stay as they are."""
    track = state["tracks"][p["track"]]
    for key in WORDS:
        track.pop(key, None)
    track.update(p["words"] or {})


def expression_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    """The numeric identity of a retained expression, including exact ticks stored as ratios in the log."""
    guide, section, start, pitch, duration = entry["note"]
    return guide, section, tick_number(start), pitch, tick_number(duration)


def _expression_written(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """The expression of some notes of a vocal track, each note's as it is from now on (none: the note's is taken
    away), in place of what the track holds for those notes; with ``replace``, of the whole track. In the order of the
    notes' keys (``core.expression.note_key``)."""
    track = state["tracks"][p["track"]]
    kept = {} if p.get("replace") else {expression_key(entry): entry for entry in track.get("expression", [])}
    kept.update({expression_key(entry): entry for entry in p["notes"]})
    hold(track, "expression", [kept[key] for key in sorted(kept) if kept[key]["set"]])


def work_locked(state: dict[str, Any]) -> bool:
    return state.get("work_locked", False)


def _work_lock_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    hold(state, "work_locked", p["work_locked"])


def _track_locks_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    for track in state["tracks"].values():
        track["owner"] = p["owner"]


def _mix_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """The person's mix of tracks, in one change: each one's levels laid over the ones it has, as a track update lays
    them. A vocal track keeps everything else it holds (its words, fit and voice choices)."""
    for name, levels in p.get("tracks", {}).items():
        track = state["tracks"][name]
        hold(track, "mix", merged_settings(track.get("mix", {}), levels))


def _midi_imported(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """Replay the normalized score from the log alone, including the resource choices made on import."""
    _structure_set(state, revision, author, p["structure"])
    _song_info_set(state, revision, author, p["song"])
    if "midi_file" in p:
        state["song"]["midi_file"] = p["midi_file"]
    for part in p["tracks"]:
        _track_created(state, revision, author, part)
        _clips_written(state, revision, author, part)


def _midi_patched(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    """A partial MIDI edit: each clip, list and list of a section's marks it changed, as it is from then on."""
    _library_entries(state, revision, author, p)
    for track, by_section in p.get("clips", {}).items():
        for section, entry in by_section.items():
            state["clips"].setdefault(track, {})[section] = {**entry, "author": author, "revision": revision}
    for holder, fields in ((state["song"], p.get("song_positions", {})),
                           *((state["tracks"][track], fields) for track, fields in p.get("track_positions", {}).items()),
                           *((state["structure"]["sections"][section], fields) for section, fields in p.get("marks", {}).items())):
        for field, value in fields.items():
            hold(holder, field, value)


# --- tags and memos: about the song, not in it -------------------------------


FIRST_MEMO = 1  # the number of a tag's first memo: the one written with the tag, or later under a title-only tag


def next_memo_number(memos: list[dict[str, Any]]) -> int:
    """The number a new memo under a tag gets."""
    return max((m["memo"] for m in memos), default=FIRST_MEMO - 1) + 1


def find_memo(memos: list[dict[str, Any]], number: Any) -> dict[str, Any] | None:
    """The memo with this number among ``memos``; None when there is none."""
    return next((m for m in memos if m["memo"] == number), None)


def _new_memo(number: int, p: dict[str, Any], author: str, revision: int) -> dict[str, Any]:
    """A memo as its first writing leaves it: its ``author`` is who wrote the text it holds, with whom the right to
    change, delete and restore it stays (``tags._may_change``)."""
    return {"memo": number, "text": p["text"], "author": author, "revision": revision, "status": p.get("status"), "deleted": False}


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
    EXPRESSION_WRITTEN: _expression_written,
    MIX_SET: _mix_set,
    WORK_LOCK_SET: _work_lock_set,
    TRACK_LOCKS_SET: _track_locks_set,
    MIDI_PATCHED: _midi_patched,
    MIDI_IMPORTED: _midi_imported,
}

EVENT_TYPES = tuple(_HANDLERS)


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


def chosen_kit(body: dict[str, Any]) -> bool:
    """Whether an instrument's body is a drum kit named by its program alone, as a soundfont's own kits are chosen:
    where a soundfont keeps them (``sounds.DRUM_BANK``) is no number a bank select can send. A kit given with a bank is
    asked for by those numbers."""
    return body_drums(body) and written_patch(body)[1:] == (0, 0)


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


def role_of(state: dict[str, Any], author: str) -> str | None:
    if author in SPECIAL_AUTHORS:
        return author
    body = agents(state).get(author)
    return body.get("role") if body else None


def ordered_tracks(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The tracks, instrument and vocal, in the order they were created: the one order every view and selection
    shows them in."""
    return sorted(state["tracks"].items(), key=lambda kv: kv[1]["id"])


def is_vocal(track: dict[str, Any]) -> bool:
    """Whether a track is a vocal track: one that sings its own words and has no MIDI channel, instrument or clips. A
    track's kind is decided when it is made (``kind`` on its creation) and never changes."""
    return track.get("kind") == VOCAL


def instrument_tracks(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The instrument tracks in track order: the ones that have a channel, an instrument and clips."""
    return [(name, track) for name, track in ordered_tracks(state) if not is_vocal(track)]


def vocal_tracks(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The vocal tracks in track order."""
    return [(name, track) for name, track in ordered_tracks(state) if is_vocal(track)]


def track_names_by_id(state: dict[str, Any]) -> dict[int, str]:
    """Each track's name now, by its id (what holds a track across renames)."""
    return {track["id"]: name for name, track in state["tracks"].items()}
