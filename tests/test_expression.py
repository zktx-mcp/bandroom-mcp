"""A vocal track's expression: written for the notes it sings (``core.expression``), read from what its guide plays
(``core.guide_expression``), kept with each note through edits, and part of what the track is rendered from. What the
engine itself holds for a guide is read in ``tests/waiting/engine.py``: the held values here are given."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom import mcp_tools
from bandroom.core import guide_expression, singing, views
from bandroom.core.events import EventStore
from bandroom.core.expression import CONTROLS, CURVES, LEVELS, SINGLE, SOUNDS, TIMING, WITH_WORD, controls_of
from bandroom.core.held import Held
from bandroom.engine import vocal as singing_engine
from bandroom.errors import BandroomError
from bandroom.export.smf import sending
from bandroom.export.system_exclusive import CONTROL_DESTINATIONS, CONTROL_SOURCES

from .conftest import Session, error, nothing_held, payload, tool
from .test_lyrics import MELODY, fit_of, in_both, with_melody, write

# The melody of test_lyrics (C4 D4 E4 F4 a quarter each, then G4 a half), written in A (bars 1-2) and in A2 (bars 4-5):
# notes 1-5 and 6-10, each sung by a syllable of its own.
EVERY = [("la ", [n]) for n in range(1, 11)]
# In the first bars alone: a syllable held over notes 2 and 3, and note 4 not sung.
HELD = [("la ", [1]), ("li ", [2, 3]), ("lu\n", [5])]


def sung(store: EventStore, pieces: list[tuple[str, list[int]]] = EVERY, notes: list[dict[str, Any]] = MELODY, **more: Any) -> None:
    """The melody on the instrument track Vocal, and the vocal track "lead" fitted to it."""
    with_melody(store, notes)
    write(store, "lead", pieces, language="en", voice="singer", **more)


def express(store: EventStore, *items: dict[str, Any], author: str = "ai.main", **more: Any) -> None:
    """Write the expression of "lead" on the melody as it is now."""
    p = {"track": "lead", "melody": views.melody_view(store.state, "Vocal")["melody"], **more}
    store.append(author, "expression_written", {**p, "notes": list(items)} if items else p)


def read(store: EventStore) -> dict[str, Any]:
    return views.lyrics_view(store.state, "lead").get("expression", {})


def held(store: EventStore) -> dict[int, dict[str, Any]]:
    """What each note sung now is written with, by its number."""
    return {number: written for number, _, written in read(store).get("notes", [])}


def refusal(store: EventStore, *items: dict[str, Any], **more: Any) -> BandroomError:
    before = store.state["revision"]
    with pytest.raises(BandroomError) as refused:
        express(store, *items, **more)
    assert store.state["revision"] == before  # nothing was recorded
    return refused.value


# --- what it is written for --------------------------------------------------------------------------------------------


def test_what_is_written_stays_with_the_note_it_was_written_for(song: Session) -> None:
    """A note keeps its expression while it is sung, whatever its number, place or pitch in the song, and what was
    written for one that is not sung is kept, and is nobody else's."""
    store = song["store"]
    sung(store)
    express(store, {"notes": 7, "dyn": -60}, {"notes": [2, 3], "brec": 30})
    assert held(store) == {2: {"brec": 30}, 3: {"brec": 30}, 7: {"dyn": -60}}  # each section's apart
    # one section transposed: the fit is written again, the expression is not
    stale = payload(tool(song, "set_structure", {"sections": [{"name": "A2", "transpose": 2}]}))
    assert stale["lyrics_stale"] == ["lead"] and stale["expression"]["not_sung"]["by_track"] == {"lead": 3}
    assert "notes" not in read(store) and len(read(store)["not_sung"]) == 3  # no note is sung while the fit is stale
    write(store, "lead", EVERY, language="en")
    assert held(store) == {2: {"brec": 30}, 3: {"brec": 30}, 7: {"dyn": -60}}
    # the two sections, alike again, change places: the melody is the same, so the fit stands, and each has its own still
    payload(tool(song, "set_structure", {"sections": [{"name": "A2", "unset": ["transpose"]}]}))
    write(store, "lead", EVERY, language="en")
    moved = payload(tool(song, "set_structure", {"order": ["A2", "B", "A"]}))
    assert "expression" not in moved
    assert views.lyrics_view(store.state, "lead")["state"] == "current"
    assert held(store) == {2: {"dyn": -60}, 7: {"brec": 30}, 8: {"brec": 30}}

    # each section's second note rewritten: what was written for it in either is kept and named, and neither the new
    # note nor the render has any of it
    changed = [MELODY[0], {**MELODY[1], "pitch": "A4"}, *MELODY[2:]]
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": in_both(changed)}))
    text, syllables = fit_of(EVERY)
    fit = {"track": "Vocal", "melody": views.melody_view(store.state, "Vocal")["melody"], "syllables": syllables}
    answer = payload(tool(song, "write_lyrics", {"track": "lead", "text": text, "language": "en", "fit": fit}))
    assert answer["expression"]["notes"] == 1 and len(answer["expression"]["not_sung"]) == 2 and held(store) == {8: {"brec": 30}}
    apart = {entry["section"]: entry for entry in read(store)["not_sung"]}
    assert {section: (entry["guide"], entry["at"], entry["pitch"], entry["set"]) for section, entry in apart.items()} == {
        "A2": ("Vocal", "1:2:0", "D4", {"dyn": -60}), "A": ("Vocal", "1:2:0", "D4", {"brec": 30})}
    given = [one for phrase in singing.job(singing.line(store.state, "lead"))["phrases"] for segment in phrase for one in segment.get("expression", []) if one]
    assert given == [{"brec": 30}]
    # it can only be taken away, by its key or whole; the note as it was, sung again, has its own back
    assert refusal(store, {"not_sung": [apart["A2"]["key"]], "dyn": -10}).where == "notes[0]"
    express(store, {"not_sung": [apart["A2"]["key"]], "clear": True})
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": in_both(MELODY)}))
    write(store, "lead", EVERY, language="en")
    assert held(store) == {7: {"brec": 30}, 8: {"brec": 30}} and "not_sung" not in read(store)
    # the guide gone, it is still there to read and to take away
    store.append("ai.main", "track_deleted", {"track": "Vocal"})
    assert [entry["guide"] for entry in read(store)["not_sung"]] == [None, None]
    store.append("ai.main", "expression_written", {"track": "lead", "notes": [{"not_sung": "all", "clear": True}]})
    assert read(store) == {} and "expression" not in store.state["tracks"]["lead"]


def test_a_copy_in_place_of_a_section_leaves_a_locked_vocal_track_as_it_is(song: Session) -> None:
    """A copy that leaves the vocal track out writes nothing in it: on the same melody its words are still sung, and what
    was written for the section now out of the song is kept, not given to the copy."""
    store = song["store"]
    sung(store)
    express(store, {"notes": 2, "dyn": -20}, {"notes": 7, "dyn": -60})
    store.append("human", "track_updated", {"track": "lead", "owner": "human"})
    lead = store.state["tracks"]["lead"]
    refused = error(tool(song, "set_structure", {"sections": [{"name": "C", "copy_of": "A"}], "order": ["A", "B", "C"]}))
    assert (refused["code"], refused["where"]) == ("NOT_OWNER", "sections[0].copy_tracks")
    answer = payload(tool(song, "set_structure", {"sections": [{"name": "C", "copy_of": "A", "copy_tracks": ["Vocal"]}], "order": ["A", "B", "C"]}))
    summary = answer["expression"]["not_sung"]
    assert summary["count"] == 1 and summary["by_track"] == {"lead": 1} and "lyrics" in summary["read_more"]
    assert "lyrics_stale" not in answer and store.state["tracks"]["lead"] == lead
    lyrics = payload(tool(song, "get_state", {"detail": "lyrics", "track": "lead"}))
    assert lyrics["state"] == "current" and held(store) == {2: {"dyn": -20}}
    kept, = lyrics["expression"]["not_sung"]
    assert kept["key"][1] == store.state["structure"]["sections"]["A2"]["id"] and kept["set"] == {"dyn": -60} and kept["section"] is None
    job = singing.job(singing.line(store.state, "lead"))
    assert [s["expression"] for p in job["phrases"] for s in p if "expression" in s] == [[{"dyn": -20}]]


def copied(song: Session, *rows: dict[str, Any]) -> dict[str, Any]:
    """Copy sections to the end of the song (A, B, A2), in one call."""
    return payload(tool(song, "set_structure", {"sections": list(rows), "order": ["A", "B", "A2", *(row["name"] for row in rows)]}))


def words(store: EventStore) -> tuple[str, list[list[Any]]]:
    """The text of "lead" and its syllables, each [end, notes]."""
    lead = store.state["tracks"]["lead"]
    return lead["text"], lead["fit"]["syllables"]


@pytest.mark.parametrize("owner", ["human", "ai.main"])
def test_a_copy_of_bars_a_named_vocal_track_does_not_sing_leaves_it_as_it_is(song: Session, owner: str) -> None:
    """Naming it is no reason to write it: its fit goes stale by its guide's new notes, as after any other change."""
    store = song["store"]
    sung(store, [("la ", [6])])  # in A2 alone
    express(store, {"notes": 6, "dyn": -60})
    if owner == "human":
        store.append("human", "track_updated", {"track": "lead", "owner": "human"})
    lead = store.state["tracks"]["lead"]
    row = {"name": "C", "copy_of": "A", "copy_tracks": ["Vocal", "lead"]}
    answer = payload(tool(song, "set_structure", {"sections": [row], "order": ["A", "C", "B", "A2"]}))
    assert store.state["tracks"]["lead"] == lead and answer["lyrics_stale"] == ["lead"]


def test_a_syllable_held_into_the_next_section_is_held_on_in_their_copies(song: Session) -> None:
    store = song["store"]
    sung(store, [("la ", [1]), ("li ", [5, 6])])
    express(store, {"notes": 6, "dyn": -60})
    answer = copied(song, {"name": "C", "copy_of": "A"}, {"name": "D", "copy_of": "A2"})
    assert words(store) == ("la li la li ", [[3, [1]], [6, [5, 6]], [9, [11]], [12, [15, 16]]])
    assert held(store) == {6: {"dyn": -60}, 16: {"dyn": -60}} and "warnings" not in answer


def not_copied(song: Session, *rows: dict[str, Any]) -> str:
    """Why a copy that names the vocal track is refused, with nothing written."""
    revision = song["store"].state["revision"]
    refused = error(tool(song, "set_structure", {"sections": list(rows), "order": ["A", "B", "A2", *(row["name"] for row in rows)]}))
    assert (refused["code"], refused["where"]) == ("BAD_LYRICS", "sections[0].copy_tracks") and "lead" in refused["message"]
    assert song["store"].state["revision"] == revision
    return refused["message"]


@pytest.mark.parametrize("pieces", [[("one ", [1]), ("two\n", [5])], [("one ", [1]), ("two\n", [4, 5])]])
def test_a_copy_whose_bars_leave_a_word_without_one_of_its_notes_is_refused(song: Session, pieces: list[tuple[str, list[int]]]) -> None:
    """Note 5, in the second bar, is all a word is sung on, or holds one on: a copy that plays one bar would lose it."""
    store = song["store"]
    sung(store, pieces)
    short = {"name": "C", "copy_of": "A", "bars": 1}
    assert "'two'" in not_copied(song, short)
    # as it is, then the bars: the fit is for the whole copy, there again when all of it plays
    copied(song, {"name": "C", "copy_of": "A"})
    whole = words(store)
    assert whole[1] == [[4, [1]], [8, pieces[1][1]], [12, [11]], [16, [n + 10 for n in pieces[1][1]]]]
    assert payload(tool(song, "set_structure", {"sections": [{"name": "C", "bars": 1}]}))["lyrics_stale"] == ["lead"]
    payload(tool(song, "set_structure", {"sections": [{"name": "C", "bars": 2}]}))
    assert views.lyrics_view(store.state, "lead")["state"] == "current" and words(store) == whole


def test_expression_goes_with_its_own_note_where_the_copy_has_another_meter(song: Session) -> None:
    """Two notes alike, a beat apart: in bars of three beats the second is where counting ticks would look for the first."""
    store = song["store"]
    sung(store, [("one ", [1]), ("two\n", [2])], [{"position": f"2:{beat}:0", "pitch": "D4", "duration": "4n"} for beat in (1, 2)])
    express(store, {"notes": 1, "dyn": -30})
    copied(song, {"name": "C", "copy_of": "A", "time_sig": "3/4"})
    assert words(store)[1] == [[4, [1]], [8, [2]], [12, [5]], [16, [6]]]
    assert held(store) == {1: {"dyn": -30}, 5: {"dyn": -30}} and "not_sung" not in read(store)


def test_a_stale_fit_is_not_taken_for_nothing_sung_in_a_section_out_of_the_order(song: Session) -> None:
    store = song["store"]
    sung(store, [("la ", [1])])
    payload(tool(song, "set_structure", {"order": ["B", "A2"]}))
    order = ["B", "A2", "C"]
    for tracks in ({}, {"copy_tracks": ["Vocal", "lead"]}):
        refused = error(tool(song, "set_structure", {"sections": [{"name": "C", "copy_of": "A", **tracks}], "order": order}))
        assert (refused["code"], refused["where"]) == ("BAD_LYRICS", "sections[0].copy_tracks")
    lead = store.state["tracks"]["lead"]
    payload(tool(song, "set_structure", {"sections": [{"name": "C", "copy_of": "A", "copy_tracks": ["Vocal"]}], "order": order}))
    # a section its guide has nothing written in holds none of its words, whatever its fit
    payload(tool(song, "set_structure", {"sections": [{"name": "D", "copy_of": "B", "copy_tracks": ["Vocal", "lead"]}], "order": [*order, "D"]}))
    assert store.state["tracks"]["lead"] == lead


def test_a_copy_of_notes_that_only_hold_a_syllable_on_tells_them(song: Session) -> None:
    store = song["store"]
    sung(store, [("la ", [4, 5])])
    express(store, {"notes": 5, "dyn": -60})
    answer = copied(song, {"name": "C", "copy_of": "A", "copy_bars": [2, 2]})
    assert words(store) == ("la ", [[3, [4, 5]]])
    told, = answer["warnings"]
    assert "the note at 1:1:0 of C" in told
    kept, = read(store)["not_sung"]
    assert (kept["section"], kept["set"]) == ("C", {"dyn": -60})  # its expression is there for a fit that sings it


def test_structure_counts_kept_expression_without_a_fit_even_in_a_short_answer(song: Session) -> None:
    store = song["store"]
    sung(store)
    express(store, {"notes": [2, 7], "dyn": -40})
    write(store, "lead", text=None)
    payload(tool(song, "set_structure", {"sections": [{"name": "B", "bars": 85}]}))
    payload(tool(song, "set_song_info", {"markers": [{"section": "B", "bar": i, "text": f"mark {i}"} for i in range(4, 84)]}))
    reply = tool(song, "set_structure", {"sections": [{"name": "B", "bars": 1}]})
    summary = payload(reply)["expression"]["not_sung"]
    assert summary["count"] == 2 and "by_track" not in summary and "lyrics" in summary["read_more"]
    assert len(reply["content"][0]["text"].encode()) <= 2048


def test_a_note_the_songs_end_cuts_short_keeps_all_that_is_written_for_it(song: Session) -> None:
    """The engine is given it with the note as it is performed, so that what is past its end can wait there for a longer song."""
    store = song["store"]
    sung(store, [("la ", [1]), ("la ", [2])], [{"position": "2:3:0", "pitch": "C4", "duration": "1n"}])  # held on into the section after it
    written = {"dyn": [[0, 0], [1920, 100]], "accent": 30}
    express(store, {"notes": 1, **written})
    for order, performed in ((["A2", "B", "A"], 960), (["A", "B", "A2"], 1920)):
        payload(tool(song, "set_structure", {"order": order}))
        given = [(note[1] - note[0], one) for phrase in singing.job(singing.line(store.state, "lead"))["phrases"] for segment in phrase
                 for note, one in zip(segment["notes"], segment.get("expression", [])) if one]
        assert given == [(performed, written)]


def test_a_line_over_a_passage_is_shared_out_among_its_notes(store: EventStore) -> None:
    sung(store, HELD)
    # from bar 1 to the end of note 5: each note has its own part of the one line, and note 4, not sung, none
    express(store, {"from": 1, "to": 5, "dyn": [["1:1:0", -100], ["1:3:0", 0], ["2:3:0", 60]]})
    assert held(store) == {1: {"dyn": [[0, -100], [480, -50]]}, 2: {"dyn": [[0, -50], [480, 0]]}, 3: {"dyn": [[0, 0], [480, 15]]}, 5: {"dyn": [[0, 30], [960, 60]]}}
    # single notes each have the whole line, or a value of their own; one value throughout is kept as that value
    express(store, {"notes": [1, 2], "tenc": [[0, 10], [240, -10]]}, {"from": 1, "to": 2, "bend": {"each": [[[0, 0], [480, 50]], 20]}, "accent": {"each": [10, -10]}},
            {"notes": 5, "voic": [[0, 5], [100, 5]]})
    line = [[0, 10], [240, -10]]
    assert held(store)[1] == {"dyn": [[0, -100], [480, -50]], "tenc": line, "bend": [[0, 0], [480, 50]], "accent": 10}
    assert held(store)[2] == {"dyn": [[0, -50], [480, 0]], "tenc": line, "bend": 20, "accent": -10} and held(store)[5]["voic"] == 5
    # a write changes the controls it gives on the notes it names: null takes one away, clear all of a note's
    express(store, {"notes": 1, "dyn": None, "bend": None}, {"notes": 2, "dyn": -20}, {"notes": 5, "clear": True, "accent": 5}, {"notes": 3, "clear": True})
    assert held(store) == {1: {"tenc": line, "accent": 10}, 2: {"dyn": -20, "tenc": line, "bend": 20, "accent": -10}, 5: {"accent": 5}}
    # cut between two whole values a line keeps the one it has there, so each part is the line that was written however many
    # points said it, and a part can be written as it is read
    parts = {3: [[0, -238], [480, -238.5]], 5: [[0, -239], [960, -240]]}
    for accent, over in enumerate(([[0, -238], [1920, -240]], [[0, -238], [960, -239], [1920, -240]]), 1):
        express(store, {"from": 3, "to": 5, "dyn": over}, {"notes": 1, "accent": accent})
        assert {number: held(store)[number]["dyn"] for number in parts} == parts
    express(store, {"notes": 1, "dyn": parts[3]})
    assert held(store)[1]["dyn"] == parts[3]
    express(store, {"notes": 5, "dyn": [parts[3][1]]})  # such a value held all through a note
    read_back = held(store)[5]["dyn"]
    express(store, {"notes": 1, "dyn": read_back})
    assert held(store)[1]["dyn"] == read_back == [[0, -238.5]]


def test_colors_fixed_pitch_and_single_sounds_each_stay_beside_what_is_written_next(store: EventStore) -> None:
    sung(store, HELD)
    express(store, {"notes": 1, "colors": {"Power": 40, "Soft": 10}, "fixed_pitch": 0})
    express(store, {"notes": 1, "colors": {"Soft": None}, "fixed_pitch": [[100, 50], [200, 50]]})
    assert held(store)[1] == {"colors": {"Power": 40}, "fixed_pitch": [[[0, 0], [100, 0]], [[100, 50], [200, 50]], [[200, 0], [480, 0]]]}
    express(store, {"notes": 1, "colors": {"Power": None}, "fixed_pitch": None}, {"from": 1, "to": 2, "fixed_pitch": [[400, 10], [500, 10]]})
    assert held(store) == {1: {"fixed_pitch": [[[400, 10], [480, 10]]]}, 2: {"fixed_pitch": [[[0, 10], [20, 10]]]}}
    # a word's sounds are its first note's own: a note held on from it has what a passage over both says with the word
    express(store, {"notes": [1, 2], "fixed_pitch": None}, {"from": 2, "to": 3, "vel": 110}, {"notes": 2, "sounds": [{"index": 0, "sound": "l", "vel": 120}]})
    express(store, {"notes": 2, "vel": None, "sounds": [{"index": 0, "sound": "l", "offset": -10}, {"index": 1, "sound": "i", "vol": 80}]})
    on = {WITH_WORD: {"vel": 110}}
    assert held(store) == {2: {"sounds": [{"index": 0, "sound": "l", "vel": 120, "offset": -10}, {"index": 1, "sound": "i", "vol": 80}]}, 3: on}
    express(store, {"notes": 2, "sounds": [{"index": 0, "sound": "l", "vel": None, "offset": None}]})
    assert held(store) == {2: {"sounds": [{"index": 1, "sound": "i", "vol": 80}]}, 3: on}


def test_a_stretch_of_fixed_pitch_changes_only_what_it_covers(store: EventStore) -> None:
    """A write over a part of a note leaves the pitch fixed in the rest of it, to the tick."""
    sung(store, HELD)
    first, beside = [[0, 0], [100, 100]], [[101, 20], [300, 20]]
    express(store, {"notes": 1, "fixed_pitch": first}, {"notes": 1, "fixed_pitch": beside})
    assert held(store)[1]["fixed_pitch"] == [first, beside]
    express(store, {"notes": 1, "fixed_pitch": [[0, 0], [480, 48]]}, {"notes": 1, "fixed_pitch": [[10, 90], [478, 90]]})
    assert held(store)[1]["fixed_pitch"] == [[[0, 0], [10, 1]], [[10, 90], [478, 90]], [[478, 47.8], [480, 48]]]
    # a step in the rest is where it was, wherever the rest begins now
    express(store, {"notes": 1, "fixed_pitch": None}, {"notes": 1, "fixed_pitch": [[0, 0], [119, 0], [120, 500], [480, 500]]}, {"notes": 1, "fixed_pitch": [[0, 0], [23, 0]]})
    assert held(store)[1]["fixed_pitch"] == [[[0, 0], [23, 0]], [[23, 0], [119, 0], [120, 500], [480, 500]]]


def test_a_passage_gives_a_words_sounds_to_each_word_and_once_to_one_sung_over_its_notes(store: EventStore) -> None:
    """Which syllables go on with a word only the engine knows: a note written for together with the one before it says
    so, and is no instruction of its own when the first is changed or cleared."""
    sung(store)
    express(store, {"from": 1, "to": 3, "clr": "Power", "vel": 120, "dyn": -10})
    shared = {"clr": "Power", "vel": 120}
    assert held(store) == {1: {**shared, "dyn": -10}, 2: {"dyn": -10, WITH_WORD: shared}, 3: {"dyn": -10, WITH_WORD: shared}}
    express(store, {"notes": 1, "clear": True}, {"notes": 2, "vel": None, "dyn": None}, {"notes": 3, "clr": "Soft", "dyn": None})
    now = {2: {WITH_WORD: {"clr": "Power"}}, 3: {"clr": "Soft", WITH_WORD: {"vel": 120}}}
    assert held(store) == now
    given = [one for phrase in singing.job(singing.line(store.state, "lead"))["phrases"] for segment in phrase for one in segment.get("expression") or [] if one]
    assert given == list(now.values()) and controls_of(given) == ["vel", "clr"]
    # written last stands, for single sounds as well: a value is in one of the two places
    single = {"index": 0, "sound": "l"}
    express(store, {"notes": [2, 3], "clr": "Power", "sounds": [{**single, "vol": 80, "alt": 1}]}, {"notes": 3, "sounds": [{**single, "vol": 90}]})
    assert held(store) == {2: {"clr": "Power", "sounds": [{**single, "vol": 80, "alt": 1}]},
                           3: {"sounds": [{**single, "vol": 90}], WITH_WORD: {"vel": 120, "clr": "Power", "sounds": [{**single, "alt": 1}]}}}
    # what a note not sung any more holds so is taken away like the rest of it
    write(store, "lead", [("la ", [1]), ("la ", [2])], language="en")
    express(store, {"not_sung": "all", "sounds": None, "clr": None})
    assert [entry["set"] for entry in read(store)["not_sung"]] == [{WITH_WORD: {"vel": 120}}]
    express(store, {"not_sung": "all", "vel": None}, {"from": 1, "to": 2, "clr": None, "sounds": None})
    assert read(store) == {}


def test_a_note_that_goes_on_with_a_syllable_now_keeps_what_a_write_does_not_name(store: EventStore) -> None:
    """What it was written with when it began a word is there when it begins one again: a passage over it changes the
    values it gives and no other, null takes one away, and nothing new is written on it by itself."""
    sung(store)
    first, second = {"index": 0, "sound": "l"}, {"index": 1, "sound": "a"}
    express(store, {"notes": 3, "clr": "Soft", "vel": 120, "sounds": [{**first, "vol": 75}, {**second, "offset": 16}]})
    write(store, "lead", HELD, language="en")
    for item in ({"notes": 3, "vel": 90}, {"from": 3, "to": 3, "vel": 90}, {"notes": 3, "sounds": [{**first, "vol": None, "vel": 90}]}):
        assert "Note 3 goes on with the syllable note 2 begins" in refusal(store, item).message
    express(store, {"from": 2, "to": 3, "sounds": [{**first, "vel": 120}]})
    now = {"clr": "Soft", "vel": 120, "sounds": [{**first, "vol": 75}, {**second, "offset": 16}], WITH_WORD: {"sounds": [{**first, "vel": 120}]}}
    assert held(store) == {2: {"sounds": [{**first, "vel": 120}]}, 3: now}
    express(store, {"from": 2, "to": 3, "vel": 90}, {"from": 3, "to": 5, "clr": "Power"})  # the second begins after the syllable does
    now = {"clr": "Soft", "sounds": now["sounds"], WITH_WORD: {"vel": 90, "sounds": [{**first, "vel": 120}]}}
    assert held(store)[3] == now and held(store)[5] == {"clr": "Power"}
    write(store, "lead", EVERY, language="en")
    assert held(store)[3] == now
    write(store, "lead", HELD, language="en")
    express(store, {"notes": 3, "clr": None, "sounds": [{**first, "vol": None}]})
    assert held(store)[3] == {"sounds": [{**second, "offset": 16}], WITH_WORD: now[WITH_WORD]}
    express(store, {"from": 2, "to": 3, "sounds": None, "vel": None})
    assert held(store) == {5: {"clr": "Power"}}


@pytest.mark.parametrize(("item", "where"), [
    ({"notes": 4, "dyn": 0}, "notes[0].notes"),  # a note the track does not sing
    ({"from": 4, "to": 4, "dyn": 0}, "notes[0]"),
    ({"notes": 1, "from": 1, "to": 2, "dyn": 0}, "notes[0]"),
    ({"notes": 1}, "notes[0]"),  # nothing written
    ({"notes": 1, "dyn": 121}, "notes[0].dyn"),
    ({"notes": 1, "dyn": [[0, 0], [481, 0]]}, "notes[0].dyn[1]"),  # past the note
    ({"notes": 1, "dyn": [[10, 0], [10, 5]]}, "notes[0].dyn[1]"),
    ({"notes": 1, "bend": {"each": [1, 2]}}, "notes[0].bend"),  # one note named, two values
    ({"notes": 3, "vel": 100}, "notes[0].vel"),  # a held note begins no word
    ({"notes": 1, "vibrato": {"depth": 20}}, "notes[0].vibrato.length"),
    ({"notes": 1, "vibrato": {"length": 50, "in": 60, "out": 50}}, "notes[0].vibrato"),
    ({"notes": 1, "glide": [[0, None], [10, None]]}, "notes[0].glide[1]"),  # only the first point is the note before's pitch
    ({"notes": 1, "fixed_pitch": [[0, 0], [4, 0]]}, "notes[0].fixed_pitch"),  # shorter than the engine's grid
    ({"notes": 1, "sounds": [{"index": 0, "sound": "a"}]}, "notes[0].sounds[0]"),
    ({"notes": 1, "clr": 7}, "notes[0].clr"),
    ({"notes": 1, "tuning": {"from_guide": "bend"}}, "notes[0].tuning"),
])  # fmt: skip
def test_what_cannot_be_sung_as_written_is_refused_where_it_is(store: EventStore, item: dict[str, Any], where: str) -> None:
    sung(store, HELD)
    refused = refusal(store, item)
    assert (refused.code, refused.where) == ("BAD_EXPRESSION", where)


def test_it_is_written_by_the_tracks_owner_on_the_melody_the_track_is_fitted_to(store: EventStore) -> None:
    sung(store, HELD)
    assert refusal(store, {"notes": 1, "dyn": 0}, melody="another").where == "melody"
    with pytest.raises(BandroomError) as refused:
        store.append("ai.main", "expression_written", {"track": "Vocal", "notes": [{"notes": 1, "dyn": 0}]})
    assert refused.value.code == "NOT_VOCAL"
    store.append("human", "track_updated", {"track": "Vocal", "owner": "human"})
    express(store, {"notes": 1, "dyn": -10})  # the guide is only read: its lock is no matter
    store.append("human", "track_updated", {"track": "lead", "owner": "human"})
    assert refusal(store, {"notes": 1, "dyn": 0}).code == "NOT_OWNER"
    for track in ("lead", "Vocal"):
        store.append("human", "track_updated", {"track": track, "owner": "ai.main"})
    store.append("ai.main", "clips_written", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": MELODY[:4]}]})
    assert refusal(store, {"notes": 1, "dyn": 0}).where == "track"  # no note is sung until it is fitted again


# --- what it changes ---------------------------------------------------------------------------------------------------


def test_starting_over_replaces_the_tracks_expression_and_nothing_else(store: EventStore) -> None:
    sung(store, mix={"volume": 70}, vocoder="vocoder")
    plain, others = singing.line(store.state, "lead").input, {name: dict(track) for name, track in store.state["tracks"].items() if name != "lead"}
    was = dict(store.state["tracks"]["lead"])
    express(store, {"from": 1, "to": 10, "dyn": -30})
    express(store, {"notes": 3, "accent": 10}, replace=True)
    assert held(store) == {3: {"accent": 10}}
    assert {key: value for key, value in store.state["tracks"]["lead"].items() if key != "expression"} == was
    assert {name: track for name, track in store.state["tracks"].items() if name != "lead"} == others
    # none written is as if none had ever been: the render asked for is the same one
    express(store, replace=True)
    assert store.state["tracks"]["lead"] == was and singing.line(store.state, "lead").input == plain
    assert refusal(store, replace=True).code == "NO_CHANGE"


def test_only_what_is_written_for_the_notes_sung_asks_for_another_render(store: EventStore) -> None:
    sung(store, HELD)
    inputs = [singing.line(store.state, "lead").input]
    # none, written, is not the same as nothing written: the one is an instruction
    for item in ({"notes": 1, "vibrato": {"length": 0}}, {"notes": 1, "dyn": 0}, {"notes": 3, "dyn": -20}):
        express(store, item)
        inputs.append(singing.line(store.state, "lead").input)
    assert held(store) == {1: {"vibrato": {"length": 0}, "dyn": 0}, 3: {"dyn": -20}} and len(set(inputs)) == 4
    given = [segment.get("expression") for phrase in singing.job(singing.line(store.state, "lead"))["phrases"] for segment in phrase]
    assert given == [[{"vibrato": {"length": 0}, "dyn": 0}], [None, {"dyn": -20}], None]
    # note 3 sung no more: what is kept for it is no part of what the track is rendered from
    write(store, "lead", [("la ", [1]), ("li ", [2]), ("lu\n", [5])], language="en")
    kept = singing.line(store.state, "lead").input
    express(store, {"not_sung": "all", "clear": True})
    assert singing.line(store.state, "lead").input == kept


def test_the_lyrics_read_of_some_bars_gives_their_notes_alone(song: Session) -> None:
    sung(song["store"])
    express(song["store"], {"from": 1, "to": 10, "dyn": -30})
    whole, part = (payload(tool(song, "get_state", {"detail": "lyrics", "track": "lead", **bars})) for bars in ({}, {"bars": "4"}))
    assert [number for number, *_ in part["expression"]["notes"]] == [6, 7, 8, 9] == [number for _, [number], *_ in part["syllables"]]
    assert len(whole["expression"]["notes"]) == len(whole["syllables"]) == 10
    assert {key: value for key, value in part.items() if key not in ("expression", "syllables")} == {key: value for key, value in whole.items() if key not in ("expression", "syllables")}


# --- read from the guide -----------------------------------------------------------------------------------------------

STRUCK = [50, 90, 100, 90, 127]  # how hard the guide's notes are struck
ACCENT = {"source": "velocity", "map": [[1, -90], [90, 0], [127, 30]]}
SWELL = {"from_guide": {"source": "expression", "map": [[0, -240], [100, 0], [127, 40]]}}


def test_a_guides_velocities_become_accents_once_and_stay_when_it_changes(song: Session) -> None:
    store = song["store"]
    struck = [{**note, "velocity": velocity} for note, velocity in zip(MELODY, STRUCK)]
    sung(store, [("la ", [n]) for n in range(1, 6)], struck)
    melody = payload(tool(song, "get_state", {"detail": "melody", "track": "Vocal"}))
    assert [note[-1] for note in melody["notes"][:5]] == STRUCK
    written = {"track": "lead", "melody": melody["melody"], "notes": [
        {"from": 1, "to": 5, "accent": {"from_guide": ACCENT}}, {"notes": 1, "dyn": {"from_guide": [ACCENT, {"source": "velocity", "map": [[0, 10], [127, 10]]}]}}]}
    answer = payload(tool(song, "write_expression", written))
    assert (answer["written"], answer["taken_away"], answer["expression"]) == (5, 0, {"notes": 5})
    # each value as the map has it, straight between its pairs; two sources of one line added
    taken = {1: {"accent": -40, "dyn": -30}, 2: {"accent": 0}, 3: {"accent": 8}, 4: {"accent": 0}, 5: {"accent": 30}}
    assert held(store) == taken
    payload(tool(song, "write_clips", {"track": "Vocal", "clips": [{"section": "A", "kind": "notes", "notes": MELODY}]}))
    assert held(store) == taken  # the same notes struck otherwise: nothing written follows
    for source, control in (({"source": "volume", "map": [[0, 0], [127, 10]]}, "dyn"), ({"source": "wobble", "map": [[0, 0], [127, 10]]}, "dyn"),
                            ({"source": "bend", "map": [[-2, 0], [2, 10]]}, "accent"), ("velocity", "dyn")):
        told = error(tool(song, "write_expression", {**written, "notes": [{"notes": 1, control: {"from_guide": [source, ACCENT]}}]}))
        assert (told["code"], told["where"]) == ("BAD_EXPRESSION", f"notes[0].{control}")


@pytest.fixture(autouse=True)
def nothing_run(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """What the engine holds for a guide is its run, a wait on the host: none is made here. The revisions it was asked
    for."""
    asked: list[int] = []

    async def not_run(ws: Any, state: dict[str, Any], *, deadline: float | None = None) -> Held:
        asked.append(state["revision"])
        return nothing_held(state["revision"])

    monkeypatch.setattr(mcp_tools, "engine_held", not_run)
    return asked


def test_what_the_guide_plays_is_read_of_the_song_it_is_written_to(song: Session, monkeypatch: pytest.MonkeyPatch, nothing_run: list[int]) -> None:
    store = song["store"]
    sung(store, HELD)
    asks = {"track": "lead", "melody": views.melody_view(store.state, "Vocal")["melody"], "notes": [{"notes": 1, "dyn": SWELL}]}
    # what the engine could not give is said, never taken for a value
    told = error(tool(song, "write_expression", asks))
    assert (told["code"], told["where"]) == ("BAD_EXPRESSION", "notes[0].dyn") and "The engine is not run in this test" in told["message"]
    # the song edited while it was read: read again, of the song as it is; one that never holds still is given up
    moves: list[int] = []

    def moving(times: int) -> None:
        async def read_while_it_moves(ws: Any, state: dict[str, Any], *, deadline: float | None = None) -> Held:
            moves.append(state["revision"])
            if len(moves) <= times:
                store.append("human", "song_info_set", {"title": f"Take {len(moves)} of {times}"})
            return nothing_held(state["revision"])

        moves.clear()
        monkeypatch.setattr(mcp_tools, "engine_held", read_while_it_moves)

    moving(1)
    assert error(tool(song, "write_expression", asks))["code"] == "BAD_EXPRESSION" and len(moves) == 2 and moves[1] == moves[0] + 1
    moving(mcp_tools.HELD_TRIES)
    assert error(tool(song, "write_expression", asks))["code"] == "WORK_CONFLICT" and len(moves) == mcp_tools.HELD_TRIES
    assert read(store) == {}
    # a write that asks for nothing it holds does not run it
    payload(tool(song, "write_expression", {**asks, "notes": [{"notes": 1, "dyn": -10, "accent": {"from_guide": ACCENT}}]}))
    assert len(nothing_run) == 1 and len(moves) == mcp_tools.HELD_TRIES


# What a part of the synthesizer holds, as an engine run tells it.
PART = {"receives": 0, "rhythmic": False, "controllers": [0] * 128, "bend": 0, "bend_range": 2, "pressure": 0, "key_pressures": [0] * 128, "parameters": {},
        "custom_vibrato": {}, "scale_tuning": [0] * 12, "matrix": {"depths": [0] * len(CONTROL_SOURCES) * len(CONTROL_DESTINATIONS), "system": "gs"}}


def test_it_is_written_to_the_track_that_was_named_whatever_that_is_called_by_then(song: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    store = song["store"]
    sung(store, HELD)
    named = store.state["tracks"]["lead"]["id"]
    melody = views.melody_view(store.state, "Vocal")["melody"]
    write(store, "other", HELD, language="en", voice="singer")

    async def read_while_names_change(ws: Any, state: dict[str, Any], *, deadline: float | None = None) -> Held:
        if "old" not in store.state["tracks"]:
            store.append("human", "track_updated", {"track": "lead", "new_name": "old"})
            store.append("human", "track_updated", {"track": "other", "new_name": "lead"})
        channel = sending(state).tracks["Vocal"].to.channel
        part = {**PART, "receives": channel, "controllers": [40 if number == 11 else 0 for number in range(128)]}
        return Held(state["revision"], "", (), ({}, {0: part}), [], ())

    monkeypatch.setattr(mcp_tools, "engine_held", read_while_names_change)
    payload(tool(song, "write_expression", {"track": "lead", "melody": melody, "notes": [{"notes": 1, "dyn": SWELL}]}))
    assert {track["id"]: name for name, track in store.state["tracks"].items() if "expression" in track} == {named: "old"}


@pytest.mark.parametrize(("name", "expression", "elsewhere", "why"), [
    ("one part", [40], False, None),
    ("two parts alike", [40, 40], False, None),
    ("two parts apart", [40, 90], False, "the parts that receive it hold different values"),
    ("no part", [40], True, "no part of the synthesizer receives it"),
])  # fmt: skip
def test_a_guides_value_is_read_when_what_receives_it_holds_one(store: EventStore, name: str, expression: list[int], elsewhere: bool, why: str | None) -> None:
    sung(store, HELD)
    channel = sending(store.state).tracks["Vocal"].to.channel
    parts = {n: {**PART, "receives": channel + elsewhere, "controllers": [value if number == 11 else 0 for number in range(128)]} for n, value in enumerate(expression)}
    run = Held(store.state["revision"], name, (), ({}, parts), [], ())
    asks = {"track": "lead", "melody": views.melody_view(store.state, "Vocal")["melody"], "notes": [{"notes": [1], "dyn": SWELL}]}
    if why is None:
        assert guide_expression.resolved(store.state, run, "lead", asks)["notes"] == [{"notes": [1], "dyn": {"each": [-144]}}]
        return
    with pytest.raises(BandroomError) as refused:
        guide_expression.resolved(store.state, run, "lead", asks)
    assert refused.value.where == "notes[0].dyn" and why in refused.value.message


# --- the engine's own --------------------------------------------------------------------------------------------------


def test_every_control_and_its_range_are_the_engines_own() -> None:
    """The names a write takes are the ones the engine tells of, in its ranges: OpenUtau's, as the build asked it."""
    about = singing_engine.about()
    if about is None:
        pytest.skip("no singing engine is built for this computer")
    table = about["expressions"]
    assert set(table) == {*CONTROLS, *TIMING} - {SINGLE}  # sounds is a list of the others, by sound
    ranges = {name: (table[name]["min"], table[name]["max"]) for name in (*CURVES, *LEVELS, *SOUNDS) if table[name]["min"] is not None}
    assert ranges == {name: within for name, within in {**CURVES, **LEVELS, **SOUNDS}.items() if name != "tuning"}


@pytest.mark.parametrize("start,length,position", [("01", "8740", "1:1:1/2"), ("00", "8741", "1:1:0")])
def test_fractional_guide_times_keep_expression_on_reopen(empty, start, length, position):
    from .support import opened, smf
    from .test_midi_import import bring

    bring(empty, smf("", f"00 FF03 01 47 {start} 90 3c 50 {length} 80 3c 40", ppq=960))
    melody = payload(tool(empty, "get_state", {"detail": "melody", "track": "G"}))["melody"]
    payload(tool(empty, "create_track", {"track": "lead", "kind": "vocal", "voice": "singer"}))
    payload(tool(empty, "write_lyrics", {"track": "lead", "text": "la", "language": "en",
                                         "fit": {"track": "G", "melody": melody, "syllables": [[2, [1]]]}}))
    given = {"track": "lead", "melody": melody, "notes": [{"notes": 1, "accent": {"from_guide": ACCENT}}]}
    assert payload(tool(empty, "write_expression", given))["expression"] == {"notes": 1}
    with opened(empty["ws"]) as fresh:
        lyrics = payload(tool(fresh, "get_state", {"detail": "lyrics", "track": "lead"}))
        assert lyrics["expression"]["notes"] == [[1, position, {"accent": -10}]]
        refusal = error(tool(fresh, "sing", {"track": "lead"}))
        assert refusal["code"] == "CANNOT_SING" and "whole ticks" in refusal["message"]
        assert fresh["store"].state["revision"] == 6


def test_fractional_expression_and_tempo_only_block_rendering_when_used(song):
    store = song["store"]
    sung(store, [("la", [1])])
    express(store, {"notes": 1, "dyn": [[0, 0], ["1:1:239/2", -10], [480, 0]]})
    assert error(tool(song, "sing", {"track": "lead"}))["where"] == "expression"
    express(store, {"notes": 1, "clear": True})
    for tick in ("1/2", "480/2"):
        payload(tool(song, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 1, "tick": tick, "bpm": 60}]}]}))
        if tick == "1/2":
            assert error(tool(song, "sing", {"track": "lead"}))["where"] == "tempo"
    job = singing.job(singing.line(store.state, "lead"))
    assert job["tempos"][-1] == [240, 60] and job["phrases"][0][0]["notes"] == [[0, 480, 60]]


def test_mixed_tick_keys_copy_and_clear_without_retargeting(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "G", "instrument": 0}))
    notes = [{"position": "1:1:1/3", "pitch": 60, "duration": "961/2"}, {"position": "1:3:0", "pitch": 64, "duration": 480}]
    payload(tool(empty, "write_clips", {"track": "G", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    melody = payload(tool(empty, "get_state", {"detail": "melody", "track": "G"}))["melody"]
    payload(tool(empty, "create_track", {"track": "lead", "kind": "vocal"}))
    payload(tool(empty, "write_lyrics", {"track": "lead", "text": "la la", "language": "en",
                                         "fit": {"track": "G", "melody": melody, "syllables": [[3, [1]], [5, [2]]]}}))
    for number in (1, 2):
        payload(tool(empty, "write_expression", {"track": "lead", "melody": melody, "notes": [{"notes": number, "dyn": -10 * number}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "copy_of": "A"}], "order": ["A", "B"]}))
    assert held(empty["store"]) == {1: {"dyn": -10}, 2: {"dyn": -20}, 3: {"dyn": -10}, 4: {"dyn": -20}}
    payload(tool(empty, "write_lyrics", {"track": "lead", "text": "new"}))
    kept = read(empty["store"])["not_sung"]
    assert kept[0]["at"] == "1:1:1/3" and kept[0]["ticks"] == "961/2"
    payload(tool(empty, "write_expression", {"track": "lead", "notes": [{"not_sung": [kept[0]["key"]], "clear": True}]}))
    assert read(empty["store"])["not_sung"] == kept[1:]
