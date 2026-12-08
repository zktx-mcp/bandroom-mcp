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
SPECIAL_ACTORS = ("human", "system")


def empty_state() -> dict[str, Any]:
    return {
        "format": STATE_FORMAT,
        "seq": 0,
        "project": None,
        "palette": {},
        "skeleton": None,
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
    seq: int,
    actor: str,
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
            raise BandroomError("NO_HISTORY", f"Event {seq} restores an earlier state, which needs the event log", where=f"seq {seq}")
        restored = state_at(payload["to_seq"])
        state.clear()
        state.update(restored)
        state["seq"] = seq
        return
    handler = _HANDLERS.get(type_)
    if handler is None:
        raise BandroomError("UNKNOWN_EVENT", f"Event {seq} has unknown type {type_!r}", where=f"seq {seq}")
    handler(state, seq, actor, payload)
    state["seq"] = seq


def _project_created(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    state["project"] = {k: p[k] for k in ("title", "key", "bpm", "time_sig", "template")}


def _song_set(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    project = state["project"]
    for key in ("title", "key", "time_sig"):
        if key in p:
            project[key] = p[key]
    for key in ("meter_changes", "key_changes"):  # held only while there are some
        if key in p:
            if p[key]:
                project[key] = p[key]
            else:
                project.pop(key, None)


def _palette_added(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    item = state["palette"].setdefault(p["item_id"], {"kind": p["kind"], "versions": {}})
    item["versions"][str(p["version"])] = {"body": p["body"], "note": p.get("note", ""), "added_by": actor, "seq": seq}


def _skeleton_set(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    state["skeleton"] = {"sections": p["sections"], "harmony": p["harmony"], "tempo_map": p["tempo_map"]}
    # A new section may start as a copy of an existing one: every track's clip comes along under the new name.
    for target, source in (p.get("copies") or {}).items():
        for by_section in state["clips"].values():
            if source in by_section and target not in by_section:
                entry = by_section[source]
                by_section[target] = {**entry, "clip": {**entry["clip"], "section": target}, "seq": seq}
    # Clips of sections that left the song go with them (the rules only let a section leave when it is empty or copied).
    names = {section["name"] for section in p["sections"]}
    for by_section in state["clips"].values():
        for gone in [name for name in by_section if name not in names]:
            del by_section[gone]


def _tempo_set(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    state["skeleton"] = {**state["skeleton"], "tempo_map": p["tempo_map"]}


def _effects_set(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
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


def _track_created(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    state["tracks"][p["track_id"]] = {
        "instrument": p["instrument"],
        "persona": p["persona"],
        "owner": p["owner"],
        "order": seq,
    }
    for key in ("mix", "bend_range"):  # held only when given
        if key in p:
            state["tracks"][p["track_id"]][key] = p[key]


def _track_updated(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    track = state["tracks"][p["track_id"]]
    for key in ("instrument", "persona", "bend_range"):
        if key in p:
            track[key] = p[key]
    if "mix" in p:
        mix = {**track.get("mix", {}), **p["mix"]}
        mix = {k: v for k, v in mix.items() if v is not None}  # null takes a level back to the instrument's default
        if mix:
            track["mix"] = mix
        else:
            track.pop("mix", None)


def _clips_written(state: dict[str, Any], seq: int, actor: str, p: dict[str, Any]) -> None:
    track_clips = state["clips"].setdefault(p["track"], {})
    for entry in p["clips"]:
        clip = entry["clip"]
        track_clips[clip["section"]] = {
            "clip": clip,
            "compiled_hash": entry["compiled_hash"],
            "compiler": entry["compiler"],
            "written_by": actor,
            "seq": seq,
        }


_HANDLERS = {
    "project_created": _project_created,
    "song_set": _song_set,
    "palette_added": _palette_added,
    "skeleton_set": _skeleton_set,
    "tempo_set": _tempo_set,
    "effects_set": _effects_set,
    "track_created": _track_created,
    "track_updated": _track_updated,
    "clips_written": _clips_written,
}

EVENT_TYPES = (*_HANDLERS, REVERTED)


# --- queries ----------------------------------------------------------------


def latest_version(state: dict[str, Any], item_id: str) -> int | None:
    item = state["palette"].get(item_id)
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
    """Pin a palette reference to ``id@version`` or raise PALETTE_MISSING."""
    item_id, version = split_ref(str(ref))
    item = state["palette"].get(item_id)
    if item is None or (version is not None and str(version) not in item["versions"]):
        known = sorted(i for i, it in state["palette"].items() if it["kind"] == kind)
        raise BandroomError(
            "PALETTE_MISSING",
            f"Palette item {ref!r} does not exist",
            where=where,
            hint=f"Existing {kind} items: {', '.join(known) or 'none'}. For an instrument, give a General MIDI program number or name instead.",
        )
    if item["kind"] != kind:
        raise BandroomError("PALETTE_KIND", f"{item_id!r} is a {item['kind']}, not a {kind}", where=where)
    return f"{item_id}@{version if version is not None else latest_version(state, item_id)}"


def palette_body(state: dict[str, Any], ref: str) -> dict[str, Any]:
    item_id, version = split_ref(ref)
    item = state["palette"][item_id]
    return item["versions"][str(version if version is not None else latest_version(state, item_id))]["body"]


def performers(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Latest body of every performer (resource), keyed by resource id."""
    out = {}
    for item_id, item in sorted(state["palette"].items()):
        if item["kind"] == "performer":
            out[item_id] = palette_body(state, item_id)
    return out


def main_resource(state: dict[str, Any]) -> str | None:
    for resource_id, body in performers(state).items():
        if body.get("role") == "main":
            return resource_id
    return None


def clip_is_empty(clip: dict[str, Any]) -> bool:
    """A clip that plays nothing: no notes and no curves."""
    return not clip.get("notes") and not clip.get("controls") and not clip.get("bend") and not clip.get("pressure")


def track_is_empty(state: dict[str, Any], track_id: str) -> bool:
    return all(clip_is_empty(entry["clip"]) for entry in state["clips"].get(track_id, {}).values())


def setup_seq(state: dict[str, Any]) -> int:
    """The change that finished setting the song up: its main AI was registered. Going back stops here."""
    main = main_resource(state)
    if main is None:
        return 1
    return min(version["seq"] for version in state["palette"][main]["versions"].values())


def role_of(state: dict[str, Any], actor: str) -> str | None:
    if actor in SPECIAL_ACTORS:
        return actor
    body = performers(state).get(actor)
    return body.get("role") if body else None


def time_sig(state: dict[str, Any]) -> TimeSig:
    return parse_time_sig(state["project"]["time_sig"])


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


def bar_meters(project: dict[str, Any], total_bars: int) -> list[TimeSig]:
    """The time signature of each of the song's bars: the song's own, changed from each meter change's bar on."""
    current = parse_time_sig(project["time_sig"])
    changes = sorted(project.get("meter_changes") or [], key=lambda change: change["bar"])
    out, i = [], 0
    for bar in range(1, total_bars + 1):
        while i < len(changes) and changes[i]["bar"] <= bar:
            current = parse_time_sig(changes[i]["time_sig"])
            i += 1
        out.append(current)
    return out


def bar_table(state: dict[str, Any]) -> list[Bar]:
    """Every bar of the song in order. All song-wide bar and beat arithmetic goes through this table."""
    skeleton = state.get("skeleton")
    if not skeleton or not state.get("project"):
        return []
    total = sum(section["bars"] for section in skeleton["sections"])
    out, start = [], 0
    for n, meter in enumerate(bar_meters(state["project"], total), start=1):
        out.append(Bar(n, start, meter.numerator, meter.denominator))
        start += meter.ticks_per_bar
    return out


def section_grids(project: dict[str, Any], sections: list[dict[str, Any]]) -> dict[str, Grid]:
    """Each section's bars and their time signatures, from where the section first appears in the song."""
    meters = bar_meters(project, sum(section["bars"] for section in sections))
    out: dict[str, Grid] = {}
    bar = 0
    for section in sections:
        out.setdefault(section["name"], Grid(tuple(meters[bar : bar + section["bars"]])))
        bar += section["bars"]
    return out


def section_rooms(project: dict[str, Any], sections: list[dict[str, Any]]) -> dict[str, int]:
    """How far a section's notes may run, in ticks from the section's start.

    A note may continue past its section into whatever follows, but it must end
    by the end of the song wherever the section appears: the tightest
    appearance (the one nearest the end) sets the room.
    """
    meters = bar_meters(project, sum(section["bars"] for section in sections))
    starts, tick = [], 0
    for meter in meters:
        starts.append(tick)
        tick += meter.ticks_per_bar
    out: dict[str, int] = {}
    bar = 0
    for section in sections:
        room = tick - (starts[bar] if bar < len(starts) else tick)
        out[section["name"]] = min(out.get(section["name"], room), room)
        bar += section["bars"]
    return out


def repeat_meter_conflicts(project: dict[str, Any], sections: list[dict[str, Any]]) -> list[tuple[str, int, int]]:
    """Sections that repeat with different time signatures: (name, first start bar, other start bar)."""
    meters = bar_meters(project, sum(section["bars"] for section in sections))
    first: dict[str, tuple[int, tuple[TimeSig, ...]]] = {}
    out = []
    bar = 0
    for section in sections:
        these = tuple(meters[bar : bar + section["bars"]])
        if section["name"] in first and first[section["name"]][1] != these:
            out.append((section["name"], first[section["name"]][0], bar + 1))
        first.setdefault(section["name"], (bar + 1, these))
        bar += section["bars"]
    return out


def section_grid(state: dict[str, Any], name: str) -> Grid:
    """The bars of a section as clips count them. A section not in the song gets the song's starting time signature."""
    skeleton = state.get("skeleton") or {"sections": []}
    return section_grids(state["project"], skeleton["sections"]).get(name) or Grid((time_sig(state),))


def section_room(state: dict[str, Any], name: str) -> int:
    """How far notes in section ``name`` may run from its start (see ``section_rooms``). 0 for a section not in the song."""
    skeleton = state.get("skeleton") or {"sections": []}
    return section_rooms(state["project"], skeleton["sections"]).get(name, 0)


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
class SectionInstance:
    index: int
    name: str
    bars: int
    start_bar: int  # 1-based
    start_tick: int
    ticks: int


def section_layout(state: dict[str, Any]) -> list[SectionInstance]:
    skeleton = state.get("skeleton")
    if not skeleton or not state.get("project"):
        return []
    bars = bar_table(state)
    out: list[SectionInstance] = []
    bar = 1
    for i, section in enumerate(skeleton["sections"]):
        start = tick_at(bars, bar)
        end = tick_at(bars, bar + section["bars"])
        out.append(SectionInstance(i, section["name"], section["bars"], bar, start, end - start))
        bar += section["bars"]
    return out


def section_ticks(state: dict[str, Any], name: str) -> int | None:
    for inst in section_layout(state):
        if inst.name == name:
            return inst.ticks
    return None


def ordered_tracks(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return sorted(state["tracks"].items(), key=lambda kv: (kv[1]["order"], kv[0]))
