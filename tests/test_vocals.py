"""What the song plays of the whole render each vocal track keeps, and what is switched off (``core.vocals``),
decided from the state at the revision the work was read at; and a vocal track's mix, set with the track
(``set_track`` mix)."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom.core.events import EventStore
from bandroom.core.lyrics import VOCAL_MIX, fitted, vocal_mix
from bandroom.core.phrases import line_input, phrases
from bandroom.core.views import timeline
from bandroom.core.vocals import LINE_NONE, RENDERED, UNREADABLE, Work, mute_rows, muted, not_ready, unready, vocals
from bandroom.dsl.parse import PPQ
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.tempo import TimeMap, time_map

from .conftest import nothing_held
from .test_lyrics import write
from .test_singing import MARKS, PIECES, SPLIT, rewrite_lead, write_lead


def input_now(store: EventStore, name: str = "lead") -> str:
    """What the vocal track is rendered from as it is now (``core.phrases.line_input``)."""
    state = store.state
    decided = sending(state)
    lyrics = next(found for found in fitted(state, decided) if found.name == name)
    times = time_map(state, decided.layout)
    return line_input(lyrics.record, phrases(lyrics, times), times)[0]


def times_of(changes: list[tuple[int, int]]) -> TimeMap:
    """The time of a song whose tempo changes are ``changes`` ([tick, microseconds a quarter note] each)."""
    out: list[tuple[int, float, int, float]] = []
    for tick, micros in changes:
        seconds = out[-1][1] + (tick - out[-1][0]) * out[-1][2] / 1_000_000 / PPQ if out else 0.0
        out.append((tick, seconds, micros, 60_000_000 / micros))
    return TimeMap(tuple(out), 100_000)


def test_what_is_sung_is_told_apart_by_the_time_inside_its_notes(store: EventStore) -> None:
    """The engine is given the notes' ticks and the song's tempo, so a tempo that moves the middle of a note and neither
    of its ends is another render to ask for, and one after the last note is not."""
    write_lead(store, SPLIT)
    lyrics = next(found for found in fitted(store.state, sending(store.state)) if found.name == "lead")
    even = times_of([(0, 500_000)])
    sung = phrases(lyrics, even)
    start, end = sung[0].segments[0].notes[0][:2]
    bent = times_of(sorted({0: 500_000, start: 600_000, (start + end) // 2: 400_000, end: 500_000}.items()))
    placed = [round(second, 9) for phrase in phrases(lyrics, bent) for segment in phrase.segments for note in segment.notes for second in note[3:]]
    assert placed == [round(second, 9) for phrase in sung for segment in phrase.segments for note in segment.notes for second in note[3:]]
    assert line_input(lyrics.record, phrases(lyrics, bent), bent)[0] != line_input(lyrics.record, sung, even)[0]
    last = sung[-1].segments[-1].notes[-1][1]
    after = times_of([(0, 500_000), (last, 400_000)])
    assert line_input(lyrics.record, phrases(lyrics, after), after)[0] == line_input(lyrics.record, sung, even)[0]


def row(id_: int, track: int, made_from: str) -> dict[str, Any]:
    """A render as the work gives it (``engine/work.mjs``): the one a vocal track (``track``, its id) keeps."""
    return {"id": id_, "track": track, "input": made_from, "identity": f"{id_:064x}", "rate": 44100,
            "length": 5120, "sha256": f"{id_:064x}", "made": "2026-12-01T00:00:00.000Z"}


def work_of(store: EventStore, renders: list[dict[str, Any]], mutes: dict[int, bool] | None = None) -> Work:
    return Work(store.state["revision"], tuple(renders), mutes or {}, {"renders": max([r["id"] for r in renders], default=0), "mutes": 0})


def part(store: EventStore, work: Work | None, name: str = "lead"):
    state = store.state
    return next(found for found in vocals(state, sending(state), work) if found.name == name)


def lead_id(store: EventStore) -> int:
    return store.state["tracks"]["lead"]["id"]


def test_the_mix_is_the_tracks_place_and_no_part_of_what_is_sung(store: EventStore) -> None:
    write_lead(store)
    sung = input_now(store)
    lead = lambda: store.state["tracks"]["lead"]  # noqa: E731
    assert vocal_mix(lead()) == VOCAL_MIX == {"volume": 100, "pan": 64, "reverb": 40, "chorus": 0, "delay": 0}
    # null: the default, not kept; a send of 0 is the track's own
    store.append("ai.main", "track_updated", {"track": "lead", "mix": {"volume": 90, "pan": None, "reverb": 0, "delay": 30}})
    assert lead()["mix"] == {"volume": 90, "reverb": 0, "delay": 30}
    assert vocal_mix(lead()) == {"volume": 90, "pan": 64, "reverb": 0, "chorus": 0, "delay": 30}
    assert input_now(store) == sung  # the same render plays on
    rewrite_lead(store, SPLIT)  # its words written again: the mix is the track's, not the words'
    assert lead()["mix"] == {"volume": 90, "reverb": 0, "delay": 30}
    for wrong, where in (({"send": 3}, "mix"), ({"volume": 128}, "mix.volume"), ({"reverb": -1}, "mix.reverb"), ({"pan": "left"}, "mix.pan"), ([90], "mix")):
        with pytest.raises(BandroomError) as refused:
            store.append("ai.main", "track_updated", {"track": "lead", "mix": wrong})
        assert (refused.value.code, refused.value.where) == ("BAD_MIX", where)


def test_a_vocal_track_plays_the_render_it_keeps_and_no_other_tracks(store: EventStore) -> None:
    write_lead(store, SPLIT)
    write(store, "other", PIECES)  # another vocal track on the same guide
    lead, other_id = lead_id(store), store.state["tracks"]["other"]["id"]
    now = input_now(store)
    # as the work gives them (engine/work.mjs): the one render each vocal track keeps
    other = row(4, other_id, now)
    found = part(store, work_of(store, [row(3, lead, now), other]))
    # its own render: never another track's (4), though it is newer and of the same input
    assert (found.line, found.current["id"], found.input, found.needs) == (RENDERED, 3, now, ())
    summary = found.summary()
    # one waveform from the song's start
    assert (summary["current"]["id"], summary["current"]["seconds"], summary["current"]["end"], summary["current"]["samples"]) == (3, 0.0, 5120 / 44100, 5120)
    assert (summary["track"], summary["id"], summary["guide"], summary["input"], summary["mix"], summary["own_mix"]) == ("lead", lead, "Vocal", now, VOCAL_MIX, [])
    # a render of what the track was before plays on as it was kept; none at all: none; the work not read: not known,
    # never none
    kept = part(store, work_of(store, [row(2, lead, "0" * 64), other]))
    assert (kept.line, kept.current["id"], kept.input) == (RENDERED, 2, now)
    assert part(store, work_of(store, [other])).line == LINE_NONE
    assert part(store, None).line == UNREADABLE
    # what the track was rendered with, apart from any render it keeps: its own only, and none known unread
    told = Work(store.state["revision"], (other,), {}, {}, known={lead: {"fact": "value"}, other_id: {"another": "value"}})
    assert (part(store, told).known, part(store, None).known) == ({"fact": "value"}, {})
    # a read paired with another state is refused
    with pytest.raises(BandroomError):
        vocals(store.state, sending(store.state), Work(store.state["revision"] - 1, (), {}, {}))


def test_a_change_where_the_track_is_sung_changes_what_sing_renders_and_not_what_plays(store: EventStore) -> None:
    write_lead(store, SPLIT)
    before = input_now(store)
    rows = [row(1, lead_id(store), before)]
    # another hint for the last syllable, sung in the second phrase only: the render kept plays on, whole
    rewrite_lead(store, SPLIT, marks=[*MARKS[:2], {"from": 6, "to": 8, "hint": "en/aa"}])
    changed = part(store, work_of(store, rows))
    assert (changed.line, changed.current["id"]) == (RENDERED, 1) and changed.input not in (None, before)
    # its words cleared: the vocal track stays, and so does the render it keeps
    store.append("ai.main", "lyrics_written", {"track": "lead"})
    cleared = part(store, work_of(store, rows))
    assert (cleared.fit, cleared.line, cleared.current["id"], cleared.input, cleared.needs) == ("none", RENDERED, 1, None, ("fit",))


def test_a_tempo_change_keeps_the_fit_and_a_melody_change_needs_a_new_one(store: EventStore) -> None:
    write_lead(store)
    rows = [row(1, lead_id(store), input_now(store))]
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bpm": 120}]})
    changed = part(store, work_of(store, rows))
    assert (changed.fit, changed.line, changed.needs) == ("current", RENDERED, ())
    # a melody change stales the fit, and says it needs one; what plays is the render kept
    store.append("ai.main", "clips_written", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "1n"}]}]})
    stale = part(store, work_of(store, rows))
    assert (stale.fit, stale.line, stale.needs, stale.input, stale.current["id"]) == ("stale", RENDERED, ("fit",), None, 1)


def test_mutes_are_of_what_the_song_has_now_and_are_checked_whole(store: EventStore) -> None:
    write_lead(store)
    track, lead = store.state["tracks"]["Vocal"]["id"], lead_id(store)
    every = sorted(t["id"] for t in store.state["tracks"].values())
    # a track never switched stands as its kind starts: a vocal track off, an instrument track on
    assert muted(store.state, work_of(store, [])) == [lead]
    # ids the song no longer has switch nothing off
    assert muted(store.state, work_of(store, [], {track: True, 999: True})) == sorted([track, lead])
    assert muted(store.state, work_of(store, [], {lead: False})) == []  # switched on, a vocal track stays on
    assert mute_rows(store.state, [track, track, lead], True) == [{"track": track, "muted": True}, {"track": lead, "muted": True}]
    assert mute_rows(store.state, every, False, every=True) == [{"track": t, "muted": False} for t in every]
    for tracks, on, all_, code in (([999], True, False, "TRACK_MISSING"), ([], True, False, "BAD_ARGUMENT"), ([track], "yes", False, "BAD_ARGUMENT"),
                                   ([True], True, False, "TRACK_MISSING"), ([track], False, True, "SONG_PARTS_CHANGED"), (every, False, "yes", "BAD_ARGUMENT")):
        with pytest.raises(BandroomError) as refused:
            mute_rows(store.state, tracks, on, every=all_)
        assert refused.value.code == code


def test_the_song_is_not_ready_for_a_vocal_track_switched_on_without_a_render(store: EventStore) -> None:
    """The one decision Play waits by and the WAV export refuses by (``unready``), told with the song read: null when
    the work could not be read, which is not none."""
    write_lead(store)
    lead = lead_id(store)
    on = {lead: False}
    old = work_of(store, [row(1, lead, "0" * 64)], on)  # a render of what the track was before: it plays
    read = lambda work: timeline(store.state, nothing_held(store.state["revision"]), work)["unready"]  # noqa: E731
    assert (read(work_of(store, [], on)), read(old), read(None)) == ([lead], [], None)
    assert read(work_of(store, [])) == []  # never switched on: a vocal track starts off, nothing to wait for
    refused = not_ready(unready([part(store, work_of(store, [], on))], []), locked=False)
    assert refused.code == "VOCALS_NOT_RENDERED" and "lead: not rendered" in refused.message
    assert refused.affected == [{"track": "lead", "line": LINE_NONE, "needs": []}]
