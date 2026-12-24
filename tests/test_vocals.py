"""What the song plays of the whole vocal render each lyrics part keeps, and what is switched off (``core.vocals``),
decided from the state at the revision the work was read at; and the sung line's mix, written with the lyrics
(``write_lyrics`` mix)."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom.core import history
from bandroom.core.events import EventStore
from bandroom.core.lyrics import VOCAL_MIX, fitted, vocal_mix
from bandroom.core.phrases import line_input, phrases
from bandroom.core.views import timeline
from bandroom.core.vocals import LINE_CURRENT, LINE_NONE, LINE_STALE, UNREADABLE, Work, mute_rows, muted, not_ready, unready, vocals
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.tempo import time_map

from .conftest import nothing_held
from .test_singing import MARKS, SPLIT, rewrite_lead, write_lead


def input_now(store: EventStore, name: str = "lead") -> str:
    """What the lyrics part is rendered from as it is now (``core.phrases.line_input``)."""
    state = store.state
    decided = sending(state)
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    return line_input(lyrics.record, phrases(lyrics, time_map(state, decided.layout)))


def row(id_: int, lyrics: str, track: int, made_from: str) -> dict[str, Any]:
    return {"id": id_, "lyrics": lyrics, "track": track, "input": made_from, "identity": f"{id_:064x}", "rate": 44100, "hop": 512, "start": 54,
            "frames": 10, "sha256": f"{id_:064x}", "made": "2026-12-01T00:00:00.000Z"}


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
    assert input_now(store) == sung  # the same render plays on
    rewrite_lead(store)  # a whole write: a mix left out is the default again
    assert "mix" not in store.state["lyrics"]["lead"]
    for wrong, where in (({"send": 3}, "mix"), ({"volume": 128}, "mix.volume"), ({"pan": "left"}, "mix.pan"), ([90], "mix")):
        with pytest.raises(BandroomError) as refused:
            rewrite_lead(store, mix=wrong)
        assert (refused.value.code, refused.value.where) == ("BAD_MIX", where)


def test_a_part_plays_the_render_of_its_input_now_on_its_track(store: EventStore) -> None:
    write_lead(store, SPLIT)
    track = store.state["tracks"]["Vocal"]["id"]
    now = input_now(store)
    # as the work gives them (engine/work.mjs): the one render each lyrics part keeps
    other = row(4, "other", track, now)
    found = part(store, work_of(store, [row(3, "lead", track, now), other]))
    # its own render, of its input and track now: never another part's (4), though it is newer and of the same input
    assert (found.line, found.current["id"], found.input, found.needs) == (LINE_CURRENT, 3, now, ())
    summary = found.summary()
    assert (summary["current"]["id"], summary["current"]["seconds"], summary["current"]["samples"]) == (3, 54 * 512 / 44100, 5120)
    assert (summary["input"], summary["mix"], summary["own_mix"]) == (now, VOCAL_MIX, [])
    # its render of another input, or fitted to another track: stale, playing none; none at all: none; the work not
    # read: not known, never none
    for made in (row(2, "lead", track, "0" * 64), row(5, "lead", track + 1, now)):
        stale = part(store, work_of(store, [made, other]))
        assert (stale.line, stale.current) == (LINE_STALE, None)
        assert "current" not in stale.summary()
    assert part(store, work_of(store, [other])).line == LINE_NONE
    assert part(store, None).line == UNREADABLE
    # what the part was rendered with, apart from any render it keeps: its own only, and none known unread
    told = Work(store.state["revision"], (other,), {}, {}, known={"lead": {"fact": "value"}, "other": {"another": "value"}})
    assert (part(store, told).known, part(store, None).known) == ({"fact": "value"}, {})
    # a read paired with another state is refused
    with pytest.raises(BandroomError):
        vocals(store.state, sending(store.state), Work(store.state["revision"] - 1, (), {}, {}))


def test_a_change_where_the_part_is_sung_stales_all_of_it(store: EventStore) -> None:
    write_lead(store, SPLIT)
    track = store.state["tracks"]["Vocal"]["id"]
    rows = [row(1, "lead", track, input_now(store))]
    # another hint for the last syllable, sung in the second phrase only: nothing of the render plays
    rewrite_lead(store, SPLIT, marks=[*MARKS[:2], {"from": 6, "to": 8, "hint": "en/aa"}])
    changed = part(store, work_of(store, rows))
    assert (changed.line, changed.current) == (LINE_STALE, None)


def test_a_tempo_change_stales_the_line_and_keeps_the_fit_and_undo_finds_it_again(store: EventStore) -> None:
    write_lead(store)
    track = store.state["tracks"]["Vocal"]["id"]
    rows = [row(1, "lead", track, input_now(store))]
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bpm": 120}]})
    changed = part(store, work_of(store, rows))
    assert (changed.fit, changed.line, changed.needs) == ("current", LINE_STALE, ())
    history.undo(store, "ai.main")
    assert part(store, work_of(store, rows)).current["id"] == 1  # the render the part keeps, made for that state, plays again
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


def test_the_song_is_not_ready_for_a_part_switched_on_without_its_current_render(store: EventStore) -> None:
    """The one decision Play waits by and the WAV export refuses by (``unready``), told with the song read: null when
    the work could not be read, which is not none."""
    write_lead(store)
    track = store.state["tracks"]["Vocal"]["id"]
    stale = work_of(store, [row(1, "lead", track, "0" * 64)])
    read = lambda work: timeline(store.state, nothing_held(store.state["revision"]), work)["unready"]  # noqa: E731
    assert (read(work_of(store, [])), read(stale), read(work_of(store, [row(1, "lead", track, input_now(store))])), read(None)) == (["lead"], ["lead"], [], None)
    assert read(work_of(store, [], {("lyrics", "lead"): True})) == []  # switched off: nothing to wait for
    refused = not_ready(unready([part(store, stale)], []))
    assert refused.code == "VOCALS_NOT_CURRENT" and "lead on Vocal: its render is out of date" in refused.message
    assert refused.affected == [{"lyrics": "lead", "track": "Vocal", "line": LINE_STALE, "needs": []}]
