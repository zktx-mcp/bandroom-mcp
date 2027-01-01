"""The answer of a write to the song, made in one place for the tools and the studio alike.

A write answers its revision and a summary of what changed, made from what the event store hands on (``Appended``:
the event's type, the state before and after it, the payload recorded, and which kept things the call reached as the
rules decided it from what was given): what it changed, what it leaves kept but not
played (after a change to the structure, all of it; after another write, what it newly keeps and what is kept in the
lists and clips it wrote), what it brought back, the lyrics it left stale, the tracks it left bending past their
bend range and those it left ending later than their track end says. A structure write also counts the notes each vocal
keeps expression for but does not sing.
The answer has a bound on its size, ``ANSWER_BYTES``: where those lists would take it past that, each is given by whose its things
are (the song's, each track's; the stale lyrics, those tracks and the notes not sung that expression is kept for by how many), with how many and where to read them, and nothing is cut. Why a write changed nothing and where a wrong input
is are the rules' (``rules.prepare``), from what was submitted.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bandroom.core import tags
from bandroom.core.destinations import users
from bandroom.core.events import Appended
from bandroom.core.layout import Layout, song_layout
from bandroom.core.rules import SONG_INFO_FIELDS
from bandroom.core.state import (
    ANNOTATION_EVENTS, TRACK_LOCKS_SET, WORK_LOCK_SET, CLIPS_WRITTEN, EFFECTS_SET, EXPRESSION_WRITTEN, LYRICS_WRITTEN, MEMO_DELETED, MIDI_IMPORTED, MIDI_PATCHED, MIX_SET, SONG_INFO_SET, STRUCTURE_SET, TAG_DELETED,
    TRACK_CREATED, TRACK_DELETED, TRACK_UPDATED, expression_key, ordered_tracks,
)
from bandroom.core.views import (
    NotPlayed, beyond_range, classified, clip_brief, describe_track, effects_view, lines, lyrics_written, returned_items, section_list, song_written, track_ends_unmet,
    vocal_changes,
)
from bandroom.jsonutil import json_text

ANSWER_BYTES = 2048  # what a write answers stays within 2 KB on the reference song (``reference_song`` in tests/conftest.py)


def write_answer(appended: Appended) -> dict[str, Any]:
    """The answer of a write to the song: its revision, what it changed, and what it keeps and brought back."""
    before, after = appended.before, appended.after
    layout = song_layout(after)  # the song as the write left it, laid out once for the whole answer
    out: dict[str, Any] = {"revision": appended.revision, **_CHANGED[appended.type](appended, layout)}
    stale, by_track = vocal_changes(before, after, structure=appended.type == STRUCTURE_SET)
    if stale:
        out["lyrics_stale"] = stale
    if by_track:
        out["expression"] = {"not_sung": {"count": sum(by_track.values()), "by_track": by_track, "read_more": _READ["not_sung"]}}
    earlier = song_layout(before)
    # the tracks that bend wider than the bend range where the bends play: the one the answer describes, as it is, and
    # those the write left so
    beyond = beyond_range(after, layout)
    if appended.type in (TRACK_CREATED, TRACK_UPDATED) and out["track"] in beyond:
        out["bends_beyond_range"] = beyond.pop(out["track"])
    if beyond:
        beyond_before = beyond_range(before, earlier)
        beyond = {name: found for name, found in beyond.items() if beyond_before.get(name) != found}
    if beyond:
        out["tracks_beyond_bend_range"] = beyond
    # the tracks the write left ending with an event later than their track end, but the one the answer describes, which says so itself
    unmet = track_ends_unmet(after)
    if appended.type in (TRACK_CREATED, TRACK_UPDATED, SONG_INFO_SET):
        unmet.pop(out.get("track") if appended.type != SONG_INFO_SET else None, None)
    if unmet:
        unmet_before = track_ends_unmet(before)
        unmet = {name: found for name, found in unmet.items() if unmet_before.get(name) != found}
    if unmet:
        out["track_ends_unmet"] = [{**({"conductor": True} if name is None else {"track": name}), **found} for name, found in unmet.items()]
    # A whole-clip write changes neither the layout nor the tracks. Only the clips it reached can
    # change what plays in their sections, including what transposition puts out of range.
    clip_reached = appended.reached if appended.type == CLIPS_WRITTEN else None
    now = classified(after, layout, clip_reached=clip_reached)
    then = classified(before, earlier, clip_reached=clip_reached)
    kept = now.kept
    if appended.type != STRUCTURE_SET:  # the structure decides where everything plays, so all that is kept is its answer
        kept_before = {item.key for item in then.kept}
        within = appended.reached
        kept = [item for item in kept if item.key not in kept_before or (within is not None and within(item.key))]
    back = returned_items(then, now)
    listed = {name: items for name, items in (("not_played", kept), ("returned", back)) if items}
    out.update({name: lines(items) for name, items in listed.items()})
    if answer_size(out) > ANSWER_BYTES:
        out.update({name: _by_owner(items, _READ[name]) for name, items in listed.items()})
        if stale:
            out["lyrics_stale"] = {"count": len(stale), "read_more": _READ["lyrics_stale"]}
        if beyond:
            out["tracks_beyond_bend_range"] = {"count": len(beyond), "read_more": _READ["tracks_beyond_bend_range"]}
        if unmet:
            out["track_ends_unmet"] = {"count": len(unmet), "read_more": _READ["track_ends_unmet"]}
        if by_track:
            del out["expression"]["not_sung"]["by_track"]
        elif appended.type in (LYRICS_WRITTEN, EXPRESSION_WRITTEN) and (unsung := out.get("expression", {}).get("not_sung")):
            out["expression"]["not_sung"] = {"count": len(unsung), "read_more": _READ["not_sung"]}
    return out


def answer_text(answer: dict[str, Any]) -> str:
    """An answer as the agent reads it: compact JSON text, other than ASCII kept."""
    return json_text(answer, compact=True, ensure_ascii=False, exact=True)


def answer_size(answer: dict[str, Any]) -> int:
    return len(answer_text(answer).encode("utf-8"))


# Where the things of each list are read in full, when the answer gives them by whose they are.
_READ = {
    "not_played": "get_state lists what is kept: detail='song' the song's (not_played), detail='track' a track's, detail='clip' a clip's.",
    "returned": "What came back plays again where it is written: get_state detail='song', 'track' or 'clip' shows it.",
    "lyrics_stale": "get_state detail='song' lists every vocal track's lyrics with how its fit stands; stale ones need a new fit.",
    "tracks_beyond_bend_range": "get_state detail='track' says of a track where (bends_beyond_range).",
    "track_ends_unmet": "get_state detail='track' says of a track where it ends (track_end_unmet), detail='song' of the conductor track.",
    "not_sung": "get_state detail='lyrics' lists what is kept for notes that are not sung (expression.not_sung).",
}


def _by_owner(items: list[NotPlayed], read: str) -> dict[str, Any]:
    """Things kept or brought back, given by whose they are: how many in all, how many are the song's own (``song``),
    how many each track's, by its name (``by_track``), and where they are read. The song's are never counted under a
    name, so a track may be called anything, song included."""
    tracks: dict[str, int] = {}
    for item in items:
        if item.owner is not None:
            tracks[item.owner] = tracks.get(item.owner, 0) + 1
    song = sum(1 for item in items if item.owner is None)
    return {
        "count": len(items),
        **({"song": song} if song else {}),
        **({"by_track": tracks} if tracks else {}),
        "read_more": read,
    }


def _structure(appended: Appended, layout: Layout) -> dict[str, Any]:
    return {"sections": section_list(layout), "bar_count": layout.total_bars,
            **{field: appended.payload[field] for field in ("deleted", "warnings") if field in appended.payload}}


def _song_info(appended: Appended, layout: Layout) -> dict[str, Any]:
    song = song_written(appended.after, layout)  # what it keeps is the answer's own (``write_answer``)
    return {k: song[k] for k in (*SONG_INFO_FIELDS, "track_end_unmet", "shared_addresses", "starting_values", "bar_count", "seconds") if k in song}


def _effects(appended: Appended, layout: Layout) -> dict[str, Any]:
    """Every effect as the song holds it now, and the parameters that went with a type another one replaced
    (``parameters_gone``: their names, by effect)."""
    before, after = (state.get("effects") or {} for state in (appended.before, appended.after))
    gone = {effect: names for effect, held in before.items()
            if effect in after and held.get("type") != after[effect].get("type")
            and (names := [name for name in held.get("parameters", {}) if name not in after[effect].get("parameters", {})])}
    return {"effects": effects_view(appended.after), **({"parameters_gone": gone} if gone else {})}


def _track(appended: Appended, layout: Layout) -> dict[str, Any]:
    return describe_track(appended.after, appended.payload.get("new_name", appended.payload["track"]))


def _track_deleted(appended: Appended, layout: Layout) -> dict[str, Any]:
    return {"deleted": appended.payload["track"], "tracks": [name for name, _ in ordered_tracks(appended.after)]}


def _clips(appended: Appended, layout: Layout) -> dict[str, Any]:
    after = appended.after
    track = appended.payload["track"]  # as the song keeps it
    return {"track": track, "written": [{"section": entry["clip"]["section"], **clip_brief(after, layout, track, entry["clip"])} for entry in appended.payload["clips"]]}


def _lyrics(appended: Appended, layout: Layout) -> dict[str, Any]:
    """The vocal track's lyrics as the write left them (``lyrics_written``); cleared words stand as no fit."""
    return lyrics_written(appended.after, appended.payload["track"])


def _expression(appended: Appended, layout: Layout) -> dict[str, Any]:
    """How many notes the write left with other expression than before (``written``) and with none any more
    (``taken_away``), and how the track stands (``lyrics_written``). It says nothing of the voice: what is recorded is
    what was asked for."""
    track = appended.payload["track"]
    before, after = ({expression_key(entry): entry["set"] for entry in state["tracks"][track].get("expression", [])} for state in (appended.before, appended.after))
    return {**lyrics_written(appended.after, track), "written": sum(1 for key, held in after.items() if before.get(key) != held),
            "taken_away": len(before.keys() - after.keys())}


def _mix(appended: Appended, layout: Layout) -> dict[str, Any]:
    """Each track the change set, instrument or vocal, with its mix as the song holds it now (``describe_track``)."""
    after = appended.after
    named = users(after)
    return {"tracks": {name: {key: held[key] for key in ("mix", "own_mix")}
                       for name in appended.payload.get("tracks", {}) for held in [describe_track(after, name, named=named)]}}


def _imported(appended: Appended, layout: Layout) -> dict[str, Any]:
    change = appended.payload
    return {"file": change["file"], "sha256": change["sha256"], "bar_count": layout.total_bars,
            **{field: change[field] for field in ("soundfont", "warnings") if field in change},
            "tracks": len(change["tracks"]), "owner": "human", "read_more": "get_state lists the locked tracks. Import does not verify the receiver. Use check_midi to check soundfont selections."}


def _midi(appended: Appended, layout: Layout) -> dict[str, Any]:
    """How many items the edit changed (one given what it had is none), deleted and copied; how many curves that were there
    its points joined (``joined``); and how many moves run on through the ranges it deleted, between points outside them
    (``passing``): the first few of each by name. What each item is now, the reads give."""
    counts = {name: appended.payload[name] for name in ("changed", "deleted", "copied") if name in appended.payload}
    named = {name: appended.payload[name] for name in ("joined", "passing") if appended.payload.get(name)}
    return {**counts, **{name: {"count": len(curves), "curves": curves[:CURVES_SHOWN]} for name, curves in named.items()}}


CURVES_SHOWN = 6  # how many of the curves an edit joined or left running through a range its answer names


def _tag(appended: Appended, layout: Layout) -> dict[str, Any]:
    """The tag the write was to, by its name as the song keeps it now (with its deleted memos after a deletion)."""
    name = appended.payload.get("new_name", appended.payload["tag"])
    return tags.view(appended.after, name, layout=layout, with_deleted=appended.type in (TAG_DELETED, MEMO_DELETED))


# What each write to the song changed, from what the event store handed on and the song it left (laid out).
_CHANGED: dict[str, Callable[[Appended, Layout], dict[str, Any]]] = {
    STRUCTURE_SET: _structure,
    SONG_INFO_SET: _song_info,
    EFFECTS_SET: _effects,
    TRACK_CREATED: _track,
    TRACK_UPDATED: _track,
    TRACK_DELETED: _track_deleted,
    CLIPS_WRITTEN: _clips,
    LYRICS_WRITTEN: _lyrics,
    EXPRESSION_WRITTEN: _expression,
    MIX_SET: _mix,
    **dict.fromkeys((WORK_LOCK_SET, TRACK_LOCKS_SET), lambda appended, layout: appended.payload),
    MIDI_PATCHED: _midi,
    MIDI_IMPORTED: _imported,
    **dict.fromkeys(ANNOTATION_EVENTS, _tag),
}
