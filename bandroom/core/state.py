"""Project state: the result of replaying the event log from the start.

State is a plain JSON-compatible dict so it can be hashed and stored as a
checkpoint. Nothing may depend on dict ordering: a checkpoint is stored with
sorted keys, so anything that needs an order carries it explicitly (tracks have
an ``order`` field) or is sorted when read.

``apply_event`` trusts its input. Events are validated and normalized once,
before they are recorded (see ``rules.py``); replay only re-applies them.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from collections.abc import Callable
from typing import Any

from bandroom.dsl.parse import Grid, TimeSig, parse_time_sig
from bandroom.errors import BandroomError
from bandroom.jsonutil import sha256_hex

STATE_FORMAT = 1
# The version of the event payloads this Bandroom writes and reads. Each event records the one it was written
# with (column `v`); a log holding a later version was written by a newer Bandroom and is not opened, because
# this one would read it wrongly. 2: track_updated takes new_name and owner; track_deleted.
PAYLOAD_VERSION = 2
SPECIAL_AUTHORS = ("human", "system")


def empty_state() -> dict[str, Any]:
    return {
        "format": STATE_FORMAT,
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
    provides; the log itself stays append-only.
    """
    if type_ == REVERTED:
        if state_at is None:
            raise BandroomError("NO_HISTORY", f"Event {revision} reverts to an earlier revision, which needs the event log", where=f"revision {revision}")
        earlier = state_at(payload["to_revision"])
        state.clear()
        state.update(earlier)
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
    for key in ("time_sig_changes", "key_changes"):  # held only while there are some
        if key in p:
            if p[key]:
                song[key] = p[key]
            else:
                song.pop(key, None)


def _library_added(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    item = state["library"].setdefault(p["item_id"], {"kind": p["kind"], "versions": {}})
    item["versions"][str(p["version"])] = {"body": p["body"], "description": p.get("description", ""), "author": author, "revision": revision}


def _structure_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["structure"] = {"sections": p["sections"], "chords": p["chords"], "tempo_map": p["tempo_map"]}
    # A new section may start as a copy of an existing one: every track's clip comes along under the new name.
    for target, source in (p.get("copy_of") or {}).items():
        for by_section in state["clips"].values():
            if source in by_section and target not in by_section:
                entry = by_section[source]
                by_section[target] = {**entry, "clip": {**entry["clip"], "section": target}, "revision": revision}
    # Clips of sections that left the song go with them (the rules only let a section leave when it is empty or copied).
    names = {section["name"] for section in p["sections"]}
    for by_section in state["clips"].values():
        for gone in [name for name in by_section if name not in names]:
            del by_section[gone]


def _tempo_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    state["structure"] = {**state["structure"], "tempo_map": p["tempo_map"]}


def _effects_set(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    effects = {name: dict(settings) for name, settings in (state.get("effects") or {}).items()}
    for effect, changed in p.items():
        merged = {} if changed is None else {**effects.get(effect, {}), **changed}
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
    state["tracks"][p["track"]] = {
        "instrument": p["instrument"],
        "style": p["style"],
        "owner": p["owner"],
        "order": revision,
    }
    for key in ("mix", "bend_range"):  # held only when given
        if key in p:
            state["tracks"][p["track"]][key] = p[key]


def _track_updated(state: dict[str, Any], revision: int, author: str, p: dict[str, Any]) -> None:
    track = state["tracks"][p["track"]]
    for key in ("instrument", "style", "bend_range", "owner"):
        if key in p:
            track[key] = p[key]
    if "mix" in p:
        mix = {**track.get("mix", {}), **p["mix"]}
        mix = {k: v for k, v in mix.items() if v is not None}  # null takes a level back to the instrument's default
        if mix:
            track["mix"] = mix
        else:
            track.pop("mix", None)
    if "new_name" in p:  # the track keeps its place in the song's order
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


_HANDLERS = {
    "project_created": _project_created,
    "song_info_set": _song_info_set,
    "library_added": _library_added,
    "structure_set": _structure_set,
    "tempo_set": _tempo_set,
    "effects_set": _effects_set,
    "track_created": _track_created,
    "track_updated": _track_updated,
    "track_deleted": _track_deleted,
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
    """A clip that plays nothing: no notes and no automation."""
    return not clip.get("notes") and not clip.get("controllers") and not clip.get("bend") and not clip.get("pressure")


def track_is_empty(state: dict[str, Any], track_name: str) -> bool:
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


def time_sig(state: dict[str, Any]) -> TimeSig:
    return parse_time_sig(state["song"]["time_sig"])


@dataclass(frozen=True)
class Bar:
    """One bar of the song: where it starts and its time signature."""

    number: int  # 1-based, counted over the whole song
    start: int  # tick
    numerator: int
    denominator: int

    @property
    def beat_ticks(self) -> int:
        return TimeSig(self.numerator, self.denominator).ticks_per_beat

    @property
    def ticks(self) -> int:
        return self.numerator * self.beat_ticks

    @property
    def end(self) -> int:
        return self.start + self.ticks


def bar_time_sigs(song: dict[str, Any], total_bars: int) -> list[TimeSig]:
    """The time signature of each of the song's bars: the song's own, changed from each time_sig change's bar on."""
    current = parse_time_sig(song["time_sig"])
    changes = sorted(song.get("time_sig_changes") or [], key=lambda change: change["bar"])
    out, i = [], 0
    for bar in range(1, total_bars + 1):
        while i < len(changes) and changes[i]["bar"] <= bar:
            current = parse_time_sig(changes[i]["time_sig"])
            i += 1
        out.append(current)
    return out


def bar_table(state: dict[str, Any]) -> list[Bar]:
    """Every bar of the song in order. All song-wide bar and beat arithmetic goes through this table."""
    structure = state.get("structure")
    if not structure or not state.get("song"):
        return []
    total = sum(section["bars"] for section in structure["sections"])
    out, start = [], 0
    for n, time_sig in enumerate(bar_time_sigs(state["song"], total), start=1):
        out.append(Bar(n, start, time_sig.numerator, time_sig.denominator))
        start += time_sig.ticks_per_bar
    return out


def section_grids(song: dict[str, Any], sections: list[dict[str, Any]]) -> dict[str, Grid]:
    """Each section's bars and their time signatures, from the section's first occurrence in the song."""
    time_sigs = bar_time_sigs(song, sum(section["bars"] for section in sections))
    out: dict[str, Grid] = {}
    bar = 0
    for section in sections:
        out.setdefault(section["name"], Grid(tuple(time_sigs[bar : bar + section["bars"]])))
        bar += section["bars"]
    return out


def section_rooms(song: dict[str, Any], sections: list[dict[str, Any]]) -> dict[str, int]:
    """How far a section's notes may run, in ticks from the section's start.

    A note may continue past its section into whatever follows, but it must end
    by the end of the song wherever the section plays: the tightest
    occurrence (the one nearest the end) sets the room.
    """
    time_sigs = bar_time_sigs(song, sum(section["bars"] for section in sections))
    starts, tick = [], 0
    for time_sig in time_sigs:
        starts.append(tick)
        tick += time_sig.ticks_per_bar
    out: dict[str, int] = {}
    bar = 0
    for section in sections:
        room = tick - (starts[bar] if bar < len(starts) else tick)
        out[section["name"]] = min(out.get(section["name"], room), room)
        bar += section["bars"]
    return out


def repeat_time_sig_conflicts(song: dict[str, Any], sections: list[dict[str, Any]]) -> list[tuple[str, int, int]]:
    """Sections that repeat with different time signatures: (name, first start bar, other start bar)."""
    time_sigs = bar_time_sigs(song, sum(section["bars"] for section in sections))
    first: dict[str, tuple[int, tuple[TimeSig, ...]]] = {}
    out = []
    bar = 0
    for section in sections:
        these = tuple(time_sigs[bar : bar + section["bars"]])
        if section["name"] in first and first[section["name"]][1] != these:
            out.append((section["name"], first[section["name"]][0], bar + 1))
        first.setdefault(section["name"], (bar + 1, these))
        bar += section["bars"]
    return out


def section_grid(state: dict[str, Any], name: str) -> Grid:
    """The bars of a section as clips count them. A section not in the song gets the song's starting time signature."""
    structure = state.get("structure") or {"sections": []}
    return section_grids(state["song"], structure["sections"]).get(name) or Grid((time_sig(state),))


def section_room(state: dict[str, Any], name: str) -> int:
    """How far notes in section ``name`` may run from its start (see ``section_rooms``). 0 for a section not in the song."""
    structure = state.get("structure") or {"sections": []}
    return section_rooms(state["song"], structure["sections"]).get(name, 0)


def tick_at(bars: list[Bar], bar: int, beat: int = 1, tick: int = 0) -> int:
    """The tick of a song position. Bar len(bars)+1, beat 1 is the end of the song."""
    if bar == len(bars) + 1 and bars:
        return bars[-1].end + (beat - 1) * bars[-1].beat_ticks + tick
    row = bars[bar - 1]
    return row.start + (beat - 1) * row.beat_ticks + tick


def bar_at(bars: list[Bar], tick: int) -> Bar:
    """The bar a tick falls in (the last bar for ticks at or past the end)."""
    lo, hi = 0, len(bars) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if bars[mid].start <= tick:
            lo = mid
        else:
            hi = mid - 1
    return bars[lo]


@dataclass(frozen=True)
class SectionOccurrence:
    index: int
    name: str
    bars: int
    start_bar: int  # 1-based
    start_tick: int
    ticks: int


def section_layout(state: dict[str, Any]) -> list[SectionOccurrence]:
    structure = state.get("structure")
    if not structure or not state.get("song"):
        return []
    bars = bar_table(state)
    out: list[SectionOccurrence] = []
    bar = 1
    for i, section in enumerate(structure["sections"]):
        start = tick_at(bars, bar)
        end = tick_at(bars, bar + section["bars"])
        out.append(SectionOccurrence(i, section["name"], section["bars"], bar, start, end - start))
        bar += section["bars"]
    return out


def section_ticks(state: dict[str, Any], name: str) -> int | None:
    for occurrence in section_layout(state):
        if occurrence.name == name:
            return occurrence.ticks
    return None


def ordered_tracks(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return sorted(state["tracks"].items(), key=lambda kv: (kv[1]["order"], kv[0]))
