"""What the song plays of the sung lines the work keeps, and what is switched off (``core.vocals``), decided from the
state at the revision the work was read at; and the sung line's mix, written with the lyrics (``write_lyrics`` mix)."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom.core import history
from bandroom.core.events import EventStore
from bandroom.core.lyrics import VOCAL_MIX, fitted, sung_input_hash, vocal_mix
from bandroom.core.vocals import LINE_CURRENT, LINE_NONE, LINE_STALE, UNREADABLE, Work, mute_rows, muted, vocals
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.tempo import time_map

from .test_singing import rewrite_lead, write_lead


def input_now(store: EventStore, name: str = "lead") -> str:
    state = store.state
    decided = sending(state)
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    return sung_input_hash(lyrics, time_map(state, decided.layout))


def row(id_: int, lyrics: str, track: int, made_from: str) -> dict[str, Any]:
    return {"id": id_, "lyrics": lyrics, "track": track, "input": made_from, "rate": 44100, "hop": 512, "start": 54, "frames": 10,
            "sha256": f"{id_:064x}", "made": "2026-12-01T00:00:00.000Z"}


def work_of(store: EventStore, renders: list[dict[str, Any]], mutes: dict[tuple[str, str], bool] | None = None) -> Work:
    return Work(store.state["revision"], tuple(renders), mutes or {}, {"renders": max([r["id"] for r in renders], default=0), "mutes": 0})


def part(store: EventStore, work: Work | None, name: str = "lead"):
    state = store.state
    return next(found for found in vocals(state, sending(state), work) if found.name == name)


def test_the_mix_is_the_lines_place_and_no_part_of_what_is_sung(store: EventStore) -> None:
    write_lead(store)
    sung = input_now(store)
    assert vocal_mix(store.state["lyrics"]["lead"]) == VOCAL_MIX == {"volume": 100, "pan": 64}
    rewrite_lead(store, mix={"volume": 90, "pan": None})  # null: the default, not kept
    assert store.state["lyrics"]["lead"]["mix"] == {"volume": 90}
    assert vocal_mix(store.state["lyrics"]["lead"]) == {"volume": 90, "pan": 64}
    assert input_now(store) == sung  # the same line plays on
    rewrite_lead(store)  # a whole write: a mix left out is the default again
    assert "mix" not in store.state["lyrics"]["lead"]
    for wrong, where in (({"send": 3}, "mix"), ({"volume": 128}, "mix.volume"), ({"pan": "left"}, "mix.pan"), ([90], "mix")):
        with pytest.raises(BandroomError) as refused:
            rewrite_lead(store, mix=wrong)
        assert (refused.value.code, refused.value.where) == ("BAD_MIX", where)


def test_a_part_plays_the_newest_line_of_its_own_input_now(store: EventStore) -> None:
    write_lead(store)
    track = store.state["tracks"]["Vocal"]["id"]
    now = input_now(store)
    # as the work gives them (engine/work.mjs): the newest row of each lyrics part, track and input
    rows = [row(2, "lead", track, "0" * 64), row(3, "lead", track, now), row(4, "other", track, now), row(5, "lead", track + 1, now)]
    found = part(store, work_of(store, rows))
    # its own row of its input and track now: not the newest of the project (5, 4), nor of the part (5)
    assert (found.line, found.current["id"], found.needs) == (LINE_CURRENT, 3, ())
    assert [line["id"] for line in found.lines] == [2, 3, 5]  # every line of the part, whichever plays: evidence of what it was sung with
    assert found.seconds == 54 * 512 / 44100 and found.samples == 5120
    summary = found.summary()
    assert summary["current"]["id"] == 3 and summary["mix"] == VOCAL_MIX and summary["own_mix"] == []
    # rows of another input only: stale; none at all: none; the work not read: not known, never none
    stale = part(store, work_of(store, [rows[0], rows[3]]))
    assert (stale.line, stale.current, [line["id"] for line in stale.lines]) == (LINE_STALE, None, [2, 5])  # kept, though it plays none
    assert part(store, work_of(store, [rows[2]])).line == LINE_NONE
    assert part(store, None).line == UNREADABLE
    # a read paired with another state is refused
    with pytest.raises(BandroomError):
        vocals(store.state, sending(store.state), Work(store.state["revision"] - 1, (), {}, {}))


def test_a_tempo_change_stales_the_line_and_keeps_the_fit_and_undo_finds_it_again(store: EventStore) -> None:
    write_lead(store)
    track = store.state["tracks"]["Vocal"]["id"]
    rows = [row(1, "lead", track, input_now(store))]
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bpm": 120}]})
    changed = part(store, work_of(store, rows))
    assert (changed.fit, changed.line, changed.needs) == ("current", LINE_STALE, ())
    history.undo(store, "ai.main")
    assert part(store, work_of(store, rows)).current["id"] == 1  # the line kept for that state plays again
    # a melody change stales the fit too, and says it needs one
    store.append("ai.main", "clips_written", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}]}]})
    stale = part(store, work_of(store, rows))
    assert (stale.fit, stale.line, stale.needs) == ("stale", LINE_STALE, ("fit",))


def test_mutes_are_of_what_the_song_has_now_and_are_checked_whole(store: EventStore) -> None:
    write_lead(store)
    track = store.state["tracks"]["Vocal"]["id"]
    work = work_of(store, [], {("track", str(track)): True, ("track", "999"): True, ("lyrics", "lead"): True, ("lyrics", "gone"): True})
    assert muted(store.state, work) == ([track], ["lead"])  # keys the song no longer has switch nothing off
    assert muted(store.state, work_of(store, [], {("track", str(track)): False})) == ([], [])
    assert mute_rows(store.state, [track, track], ["lead"], True) == [
        {"kind": "track", "key": str(track), "muted": True}, {"kind": "lyrics", "key": "lead", "muted": True}]
    for tracks, lyrics, on, code in (([999], [], True, "TRACK_MISSING"), ([track], ["gone"], False, "LYRICS_MISSING"), ([], [], True, "BAD_ARGUMENT"),
                                     ([track], [], "yes", "BAD_ARGUMENT"), ([True], [], True, "TRACK_MISSING")):
        with pytest.raises(BandroomError) as refused:
            mute_rows(store.state, tracks, lyrics, on)
        assert refused.value.code == code
