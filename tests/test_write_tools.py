"""An AI builds a song with the MCP tools alone: structure, tracks, notes."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from bandroom.core.tracks import create_track, set_track
from bandroom.errors import BandroomError
from bandroom.soundfont import request_sounds
from bandroom.workspace import MAIN_AGENT_ID

from .conftest import error, opened, payload, reference_clips, reference_song, tool
from .midi_view import exported, named, track


NOTES_A = [
    {"position": "1:1:7", "pitch": "C4", "duration": 444, "velocity": 82},
    {"position": "1:2:0", "pitch": "E4", "duration": "4n", "velocity": 74},
    {"position": "2:1:0", "pitch": "G4", "duration": "2n", "velocity": 90, "lyric": "la\n"},
]


def build(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute", "style": "airy"}))
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))


def test_ai_builds_a_song_from_nothing(empty) -> None:
    structure = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))
    assert [(s["section"], s["start_bar"], s["bars"]) for s in structure["sections"]] == [("A", 1, 2), ("B", 3, 1)] and structure["bar_count"] == 3
    lead = payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute", "style": "airy"}))
    assert lead["instrument_name"] == "Flute" and lead["drums"] is False and lead["owner"] == MAIN_AGENT_ID
    drums = payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    assert drums["drums"] is True and drums["instrument"].startswith("gm.drum_kit")
    clips = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    assert clips["written"] == [{"section": "A", "notes": 3, "range": "C4-G4", "note_lyrics": 1, "automation": []}]
    payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 36, "duration": "8n"}]}]}))

    # Off-grid ticks survive, and the song reads back as written.
    notes = payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]
    assert notes[0] == ["1:1:7", "C4", 444, 82]
    # The song's MIDI has every write: both tracks, the flute's program, the drum channel. No file was written for it.
    assert not Path(str(empty["ws"].exports_dir / "song.mid")).exists()
    midi = exported(empty)
    lead, drums = named(midi, "Lead"), named(midi, "Drums")
    assert midi.track_count == 3 and [m.program for _, m in lead if m.type == "program_change"] == [73]
    assert {m.channel for _, m in drums if m.type == "note_on"} == {9}


def test_clips_need_structure_and_tracks(empty) -> None:
    clip = {"section": "A", "kind": "notes", "notes": NOTES_A}
    assert error(tool(empty, "create_track", {"track": "Lead", "instrument": "Kazoo"}))["code"] == "BAD_INSTRUMENT"
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": 73}))
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))["code"] == "NO_STRUCTURE"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    assert error(tool(empty, "write_clips", {"track": "Bass", "clips": [clip]}))["code"] == "TRACK_MISSING"
    assert error(tool(empty, "create_track", {"track": "Lead", "instrument": 0}))["code"] == "TRACK_EXISTS"


def test_a_wrong_note_writes_nothing_and_says_where(empty) -> None:
    build(empty)
    revision = empty["store"].latest_revision()
    bad = [*NOTES_A, {"position": "3:1:0", "pitch": "C4", "duration": "4n"}]  # bar 3 of a 2-bar section
    err = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "B", "kind": "notes", "notes": NOTES_A[:1]}, {"section": "A", "kind": "notes", "notes": bad}]}))
    assert err["code"] == "COMPILE_ERROR" and err["where"] == "Lead@A.notes[3]" and err["hint"]
    assert empty["store"].latest_revision() == revision  # the good clip in the same call was not written either


def test_structure_changes_keep_the_notes_a_shorter_or_missing_section_has_no_place_for(empty) -> None:
    build(empty)
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert shorter["not_played"] == ["chords.A: bar 2", "Lead@A: notes[2]"]  # the note in bar 2
    gone = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 4}], "order": ["B"]}))
    assert gone["not_played"] == ["chords.A: all (section A is out of the song)", "Lead@A: all (section A is out of the song)"]
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}, {"name": "B", "bars": 2, "tempo_map": [{"bar": 1, "bpm": 80}]}], "order": ["A", "B"]}))
    assert [(s["section"], s["bars"]) for s in longer["sections"]] == [("A", 4), ("B", 2)] and "not_played" not in longer
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]["notes"] == NOTES_A


def test_only_the_main_ai_builds(empty) -> None:
    """A player agent's writes, as the write rules take them: every MCP call is the main agent's, so a player is one
    only in the work's record."""
    build(empty)
    store = empty["store"]
    store.append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    revision = store.latest_revision()
    with pytest.raises(BandroomError) as refused:
        store.append("ai.second", "structure_set", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]})
    assert refused.value.code == "NOT_MAIN"
    with pytest.raises(BandroomError) as refused:
        create_track(store, "ai.second", "Bass", 33, sounds=request_sounds(store.ws))
    assert refused.value.code == "NOT_MAIN"
    with pytest.raises(BandroomError) as refused:
        store.append("ai.second", "clips_written", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": NOTES_A}]})
    assert refused.value.code == "NOT_OWNER" and "ai.main" in refused.value.hint  # who owns the track
    assert store.latest_revision() == revision


def test_writing_a_tracks_clips_on_a_full_song_takes_under_300_ms(empty) -> None:
    reference_song(empty)
    set_track(empty["store"], "human", "Piano", owner=MAIN_AGENT_ID)  # the person hands it to the main agent
    assert empty["store"].state["structure"] and len(empty["store"].state["tracks"]) == 8
    clips = reference_clips(drums=False)
    took = []
    for velocity in (90, 91, 92):  # each call changes a note, so each compiles and saves the track again
        clips[0]["notes"][0]["velocity"] = velocity
        start = time.perf_counter()
        payload(tool(empty, "write_clips", {"track": "Piano", "clips": clips}))  # the whole call: compile, record, answer
        took.append(time.perf_counter() - start)
    assert min(took) < 0.3, f"write_clips took {[round(t * 1000) for t in took]} ms"


def rebar(empty, section, time_sig):
    return payload(tool(empty, "set_structure", {
        "sections": [{"name": section, "time_sig": time_sig}],
        "time_sig_resolution": [{"section": section, "choice": "rebar"}],
    }))


def write_hits(empty, entries):
    markers = [{**address, "text": text} for address, text, _ in entries]
    changes = [{**address, "instrument": instrument} for address, _, instrument in entries]
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "set_song_info", {"markers": markers}))
    payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": changes}))
    return markers, [{**address, "instrument": f"gm.{instrument.lower()}@1"} for address, _, instrument in entries]


def read_hits(empty):
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    return song["markers"], lead["instrument_changes"]


def hit_messages(empty):
    midi = exported(empty)
    markers = [(at, m.text) for at, m in track(midi, 0) if m.type == "marker" and m.text.startswith("hit")]
    programs = [(at, m.program) for at, m in named(midi, "Lead") if m.type == "program_change"]
    return markers, programs


def silent(entries):
    """Entries as a read gives them once a rebar left them without a place."""
    return [{**entry, "kept_silent": True} for entry in entries]


def test_rebar_does_not_play_a_kept_entry_from_past_the_bars_that_play(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "order": ["A"]}))
    markers, changes = write_hits(empty, [({"section": "A", "bar": 4, "beat": 2}, "hit", "Oboe")])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert read_hits(empty) == (markers, changes)  # out of reach, and not silent of itself

    redrawn = rebar(empty, "A", "2/4")
    assert redrawn["bar_count"] == 4
    off = ["markers[0] at bar 4 of A", "Lead.instrument_changes[0] at bar 4 of A"]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    assert read_hits(empty) == (silent(markers), silent(changes))
    assert hit_messages(empty) == ([], [(0, 73)])
    # the new grid has bar 4 beat 2, yet the marker stays silent there: an empty list keeps it, and the refusal names it
    # and how to take it away without saying the song has no place for it
    kept = error(tool(empty, "set_song_info", {"markers": []}))
    assert kept["code"] == "NO_CHANGE" and "markers[0] at bar 4 of A" in kept["hint"], kept
    assert "unset takes a kept list" in kept["hint"] and "no place" not in kept["hint"], kept
    # the mark of silence is only for an entry that is silent, sent back as read
    refused = error(tool(empty, "set_song_info", {"markers": silent([{**markers[0], "text": "another"}])}))
    assert (refused["code"], refused["where"]) == ("BAD_META", "markers[0].kept_silent")

    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}]}))
    assert restored["returned"] == off and read_hits(empty) == (markers, changes)
    tick = (3 * 2 + 1) * 480
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


def test_rebar_preserves_silence_at_an_address_shared_with_a_played_entry(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "order": ["A"]}))
    shared = {"section": "A", "bar": 3, "beat": 2}
    write_hits(empty, [({"section": "A", "bar": 2, "beat": 2}, "hit played", "Oboe"), (shared, "hit kept", "Clarinet")])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))

    redrawn = rebar(empty, "A", "2/4")  # the played entry's place is bar 3 beat 2 now
    off = ["markers[1] at bar 3 of A", "Lead.instrument_changes[1] at bar 3 of A"]
    assert redrawn["not_played"] == off and "returned" not in redrawn
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert song["not_played"] == off[:1] and lead["not_played"] == ["instrument_changes[1] at bar 3 of A"]
    assert payload(tool(empty, "get_state", {}))["not_played_count"] == 2
    markers, changes = song["markers"], lead["instrument_changes"]
    assert markers == [{**shared, "text": "hit played"}, *silent([{**shared, "text": "hit kept"}])]
    assert changes == [{**shared, "instrument": "gm.oboe@1"}, *silent([{**shared, "instrument": "gm.clarinet@1"}])]
    tick = (4 + 1) * 480  # the played event's original bar 2 beat 2 on 4/4
    assert hit_messages(empty) == ([(tick, "hit played")], [(0, 73), (tick, 68)])
    assert error(tool(empty, "set_song_info", {"markers": markers}))["code"] == "NO_CHANGE"
    assert error(tool(empty, "set_track", {"track": "Lead", "instrument_changes": changes}))["code"] == "NO_CHANGE"
    with opened(empty["ws"]) as replayed:
        assert payload(tool(replayed, "get_state", {"detail": "song"}))["not_played"] == off[:1]
        assert read_hits(replayed) == (markers, changes)

    # Take the place away and give it back with ordinary edits: both play there, in the order they are listed.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    assert restored["returned"] == [
        "markers[0] at bar 3 of A", "markers[1] at bar 3 of A",
        "Lead.instrument_changes[0] at bar 3 of A", "Lead.instrument_changes[1] at bar 3 of A",
    ] and "not_played" not in restored
    assert hit_messages(empty) == ([(tick, "hit played"), (tick, "hit kept")], [(0, 73), (tick, 68), (tick, 71)])


def test_repeated_rebars_keep_the_written_addresses_until_an_ordinary_edit_returns_them(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4, "time_sig": "3/4"}], "order": ["A"]}))
    markers, changes = write_hits(empty, [
        ({"section": "A", "bar": 3, "beat": 3}, "hit at three", "Clarinet"),
        ({"section": "A", "bar": 4, "beat": 2}, "hit at four", "Oboe"),
        ({"section": "A", "bar": 4, "beat": 2, "tick": 5}, "hit just after", "Flute"),
    ])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    off = [
        "markers[0] at bar 3 of A", "markers[1] at bar 4 of A", "markers[2] at bar 4 of A",
        "Lead.instrument_changes[0] at bar 3 of A", "Lead.instrument_changes[1] at bar 4 of A", "Lead.instrument_changes[2] at bar 4 of A",
    ]
    for time_sig in ("6/4", "3/4"):
        redrawn = rebar(empty, "A", time_sig)
        assert redrawn["not_played"] == off and "returned" not in redrawn
        assert read_hits(empty) == (silent(markers), silent(changes))
        assert hit_messages(empty) == ([], [(0, 73)])

    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}]}))
    assert restored["returned"] == off and read_hits(empty) == (markers, changes)
    third, fourth = (2 * 3 + 2) * 480, (3 * 3 + 1) * 480
    assert hit_messages(empty) == (
        [(third, "hit at three"), (fourth, "hit at four"), (fourth + 5, "hit just after")],
        [(0, 73), (third, 71), (fourth, 68), (fourth + 5, 73)],
    )


def test_a_silent_entry_asks_for_no_choice_and_returns_when_its_beat_does(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    markers, changes = write_hits(empty, [({"section": "A", "bar": 2, "beat": 4, "tick": 17}, "hit", "Oboe")])
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    rebar(empty, "A", "2/4")  # two bars, without a fourth beat
    off = ["markers[0] at bar 2 of A", "Lead.instrument_changes[0] at bar 2 of A"]
    for time_sig in ("3/4", "2/4"):
        narrow = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": time_sig}]}))
        assert narrow["not_played"] == off and "returned" not in narrow and "deleted" not in narrow
    restored = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "4/4"}]}))
    assert restored["returned"] == off and read_hits(empty) == (markers, changes)
    tick = (4 + 3) * 480 + 17
    assert hit_messages(empty) == ([(tick, "hit")], [(0, 73), (tick, 68)])


def test_rebar_of_a_section_out_of_the_song_keeps_its_silent_entries_where_they_were_written(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    markers, changes = write_hits(empty, [({"section": "B", "bar": 1, "beat": 4}, "hit early", "Clarinet"), ({"section": "B", "bar": 2}, "hit late", "Oboe")])
    payload(tool(empty, "set_structure", {"order": ["A"]}))
    redrawn = rebar(empty, "B", "2/4")
    assert redrawn["not_played"] == [
        "markers[0] at bar 1 of B", "markers[1] at bar 2 of B", "Lead.instrument_changes[0] at bar 1 of B", "Lead.instrument_changes[1] at bar 2 of B"]
    assert read_hits(empty) == (silent(markers), silent(changes))
    # B in the song again: what has its written place on the new bars plays there, what has none stays silent
    payload(tool(empty, "set_structure", {"order": ["A", "B"]}))
    assert hit_messages(empty) == ([(6 * 480, "hit late")], [(0, 73), (6 * 480, 68)])
    assert read_hits(empty) == ([*silent(markers[:1]), markers[1]], [*silent(changes[:1]), changes[1]])


@pytest.mark.parametrize(("field", "value"), [("tempo_map", {"bpm": 80}), ("key_changes", {"key": "G"})])
def test_delete_resolution_can_also_unset_the_affected_list(empty, field, value):
    payload(tool(empty, "set_structure", {
        "sections": [{"name": "A", "bars": 2, field: [{"bar": 1, **value}, {"bar": 2, "beat": 4, **value}]}],
        "order": ["A"],
    }))
    edit = {"sections": [{"name": "A", "time_sig": "3/4", "unset": [field]}]}
    before = empty["store"].latest_revision()
    refusal = error(tool(empty, "set_structure", edit))
    assert refusal["code"] == "TIME_SIG_RESOLUTION_REQUIRED"
    assert f"{field}[1]" in refusal["affected"][0]["items"][0]
    assert empty["store"].latest_revision() == before
    changed = payload(tool(empty, "set_structure", {
        **edit, "time_sig_resolution": [{"section": "A", "choice": "delete"}],
    }))
    assert changed["revision"] == before + 1
    assert changed["deleted"] == refusal["affected"][0]["items"]
    state = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert state["time_sig"] == "3/4" and field not in state


def test_a_trimmed_signature_change_is_reported_and_returns_on_extension(empty):
    change = {"bar": 3, "time_sig": "3/4"}
    payload(tool(empty, "set_structure", {
        "sections": [{"name": "A", "bars": 3, "time_sig_changes": [change]}],
        "order": ["A"],
    }))
    shortened = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert shortened["not_played"] == ["A: time_sig_changes[0]"]
    assert payload(tool(empty, "get_state"))["not_played_count"] == 1
    state = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert state["time_sig_changes"] == [change]
    extended = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    assert extended["returned"] == shortened["not_played"]
    assert "not_played" not in extended
    midi = exported(empty)
    assert [(t, m.numerator, m.denominator) for t, m in track(midi, 0) if m.type == "time_signature"] == [
        (0, 4, 4), (3840, 3, 4),
    ]


def test_one_kept_signature_change_is_changed_or_taken_away_at_its_bar(empty):
    payload(tool(empty, "set_structure", {
        "sections": [{"name": "A", "bars": 4, "time_sig_changes": [{"bar": 2, "time_sig": "2/4"}, {"bar": 3, "time_sig": "3/4"}, {"bar": 4, "time_sig": "5/4"}]}], "order": ["A"]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))

    def changes(*given):
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig_changes": [{"bar": 2, "time_sig": "2/4"}, *given]}]}))
        return payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))["time_sig_changes"]

    # the played change is sent back, and of the two that are kept only the one named changes
    assert changes({"bar": 3, "time_sig": "7/8"}) == [{"bar": 2, "time_sig": "2/4"}, {"bar": 3, "time_sig": "7/8"}, {"bar": 4, "time_sig": "5/4"}]
    assert changes({"bar": 3, "time_sig": None}) == [{"bar": 2, "time_sig": "2/4"}, {"bar": 4, "time_sig": "5/4"}]
    # null is for a kept one: a bar that plays leaves its change out of the list
    refused = error(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig_changes": [{"bar": 2, "time_sig": None}]}]}))
    assert (refused["code"], refused["where"]) == ("BAD_TIME_SIG", "sections[0].time_sig_changes[0].time_sig")


REBAR_A = {"time_sig_resolution": [{"section": "A", "choice": "rebar"}]}


def rebarred_to_three_four(empty) -> None:
    """A of two 4/4 bars, rebarred to 3/4."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    payload(tool(empty, "set_structure", {**REBAR_A, "sections": [{"name": "A", "time_sig": "3/4"}]}))


def test_rebar_uses_stored_signature_changes(empty):
    rebarred_to_three_four(empty)
    redrawn = payload(tool(empty, "set_structure", {**REBAR_A, "sections": [{"name": "A", "time_sig": "4/4"}]}))
    assert redrawn["bar_count"] == 3
    midi = exported(empty)
    assert [(t, m.numerator, m.denominator) for t, m in track(midi, 0) if m.type == "time_signature"] == [
        (0, 4, 4), (1920, 2, 4),
    ]


def test_rebar_with_the_signature_changes_cleared(empty):
    rebarred_to_three_four(empty)
    uniform = payload(tool(empty, "set_structure", {
        **REBAR_A, "sections": [{"name": "A", "time_sig": "4/4", "unset": ["time_sig_changes"]}],
    }))
    assert uniform["bar_count"] == 2
    assert "time_sig_changes" not in payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))


@pytest.mark.parametrize(("args", "code", "where"), [
    ({}, "BAD_PAYLOAD", "order"),
    ({"sections": [{"name": "B", "bars": 1}]}, "BAD_SECTION", "sections[0].name"),
    ({"order": ["Absent"]}, "BAD_SECTION", "order[0]"),
    ({"order": ["A", "A"]}, "BAD_SECTION", "order[1]"),
    ({"sections": [{"name": "A", "bars": 0}]}, "BAD_SECTION", "sections[0].bars"),
    ({"sections": [{"name": "A", "transpose": 1.5}]}, "BAD_PAYLOAD", "sections[0].transpose"),
    ({"sections": [{"name": "A", "tempo_map": [{"bar": 5, "bpm": 80}]}]}, "BAD_TEMPO", "sections[0].tempo_map[0].bar"),
    ({"sections": [{"name": "B", "copy_of": "Absent"}], "order": ["A", "B"]}, "BAD_SECTION", "sections[0].copy_of"),
    ({"sections": [{"name": "B", "copy_of": "A", "copy_bars": [2, 3]}], "order": ["A", "B"]}, "BAD_SECTION", "sections[0].copy_bars"),
    ({"sections": [{"name": "A", "copy_bars": [1, 1]}]}, "BAD_SECTION", "sections[0].copy_bars"),
    ({"sections": [{"name": "A", "pedal": []}]}, "UNKNOWN_ARGUMENT", "sections[0].pedal"),
])
def test_structure_errors_locate_the_value_and_give_a_next_step(empty, args, code, where):
    if args:
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    refusal = error(tool(empty, "set_structure", args))
    assert (refusal["code"], refusal["where"]) == (code, where)
    assert refusal["hint"] and "Piano, Lead Vox" not in refusal["hint"]


def test_a_tempo_a_client_sends_back_as_a_float_is_the_tempo_kept(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "tempo_map": [{"bar": 2, "beat": 3, "bpm": 90}]}], "order": ["A"]}))
    resent = {"name": "A", "tempo_map": [{"bar": 2, "beat": 3, "tick": 0, "bpm": 90.0}]}
    assert error(tool(empty, "set_structure", {"sections": [resent]}))["code"] == "NO_CHANGE"
