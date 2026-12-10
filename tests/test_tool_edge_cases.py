"""Edges of the tools: reverting several steps, chords text, songs with many tracks, effects, reading."""

from __future__ import annotations

from bandroom.core.gm import close_programs
from bandroom.core.views import timeline
from bandroom.export.smf import export_bytes, track_channels

from .conftest import error, payload, tool
from .midi_view import exported, named


NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 960, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "chords": {"A": "C | G", "B": "F | G"}}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(song, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def history_rows(song, limit=20) -> list[dict]:
    return payload(tool(song, "get_history", {"limit": limit}))["changes"]


# --- reverting -------------------------------------------------------------


def test_several_undos_can_be_redone_one_by_one(empty) -> None:
    build(empty)
    for pan in (10, 20, 30):
        payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": pan}}))
    top = empty["store"].latest_revision()
    for _ in range(3):
        payload(tool(empty, "revert"))
    pans = []
    for _ in range(3):
        redo_to = payload(tool(empty, "get_history"))["redo_to"]
        back = payload(tool(empty, "revert", {"to_revision": redo_to}))
        assert len(back["redone"]) == 1
        pans.append(payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["mix"]["pan"])
    assert pans == [10, 20, 30]
    after = payload(tool(empty, "get_history", {"limit": 0}))
    assert after["can_redo"] is False and "redo_to" not in after
    assert {c["revision"] for c in after["changes"] if c.get("in_effect")} >= {top - 2, top - 1, top}


def test_any_revert_can_be_undone_with_was_at(empty) -> None:
    build(empty)
    before = empty["store"].latest_revision()
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": 20}}))
    gone = payload(tool(empty, "revert", {"to_revision": before}))
    assert [c["type"] for c in gone["undone"]] == ["tempo_set", "track_updated"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == []
    back = payload(tool(empty, "revert", {"to_revision": gone["was_at"]}))
    assert [c["type"] for c in back["redone"]] == ["tempo_set", "track_updated"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == [{"bar": 3, "bpm": 80}] and payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["mix"]["pan"] == 20
    # An undone change can be named directly as well.
    payload(tool(empty, "revert"))
    undone_revision = next(c["revision"] for c in history_rows(empty) if c.get("in_effect") is False)
    assert payload(tool(empty, "revert", {"to_revision": undone_revision}))["redone"]


def test_history_tells_tempo_from_structure(empty) -> None:
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}, {"name": "A", "bars": 2}]}))
    rows = history_rows(empty, 2)
    assert [(c["type"], c["target"]) for c in rows] == [("structure_set", "structure"), ("tempo_set", "tempo")]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["tempo_map"] == [{"bar": 3, "bpm": 80}]  # the structure kept the tempo
    assert error(tool(empty, "set_tempo", {"tempo_map": [{"bar": 9, "bpm": 80}]}))["code"] == "BAD_TEMPO"


def test_one_undo_takes_back_an_instrument_change_whole(empty) -> None:
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "instrument": "Oboe"}))  # the oboe joins the library with the change
    assert [c["type"] for c in history_rows(empty, 2)] == ["track_updated", "clips_written"]
    undone = payload(tool(empty, "revert"))
    assert [c["type"] for c in undone["undone"]] == ["track_updated"]
    assert payload(tool(empty, "get_state"))["tracks"][0]["instrument"] == "gm.flute@1"
    assert "gm.oboe@1" not in payload(tool(empty, "get_state", {"detail": "song"}))["library"]["instrument"]
    # The next undo is the write before it, not a leftover.
    assert [c["type"] for c in payload(tool(empty, "revert"))["undone"]] == ["clips_written"]
    # A new track with a new instrument is one step too.
    payload(tool(empty, "create_track", {"track": "Horn", "instrument": "French Horn"}))
    assert [c["type"] for c in payload(tool(empty, "revert"))["undone"]] == ["track_created"]


def test_nothing_earlier_reads_plainly_on_a_new_song(empty) -> None:
    assert error(tool(empty, "revert", {"to_revision": 1}))["code"] == "NOTHING_TO_UNDO"


# --- structure --------------------------------------------------------------


def test_names_are_any_text_and_a_section_any_length(empty) -> None:
    """Names with spaces and signs are called as given, and a section may run past 256 bars."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "Verse 1", "bars": 300}, {"name": "Chorus: big!", "bars": 2}]}))
    payload(tool(empty, "create_track", {"track": "Grand Piano", "instrument": "Acoustic Grand Piano"}))
    clips = [{"section": "Verse 1", "kind": "notes", "notes": [{**NOTE, "position": "300:1:0"}]}, {"section": "Chorus: big!", "kind": "notes", "notes": [NOTE]}]
    payload(tool(empty, "write_clips", {"track": "Grand Piano", "clips": clips}))
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "Chorus: big!"}))["start_bars"] == [301]
    assert [n[0] for n in payload(tool(empty, "get_state", {"detail": "notes", "section": "Verse 1", "track": "Grand Piano"}))["notes"]] == ["300:1:0"]
    assert [t for t, m in named(exported(empty), "Grand Piano") if m.type == "note_on"] == [299 * 1920, 300 * 1920]


def test_reading_notes_gives_them_all(empty) -> None:
    """Notes are read on request, so none are left out, however many."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 300}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    read = lambda: payload(tool(empty, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]  # noqa: E731
    assert read() == []  # no clip yet
    notes = [{**NOTE, "position": f"{n // 4 + 1}:{n % 4 + 1}:0", "duration": 120} for n in range(1200)]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": notes}]}))
    assert [n[0] for n in read()] == [note["position"] for note in notes]


def test_sections_from_the_summary_can_be_sent_back(empty) -> None:
    build(empty)
    summary, song = payload(tool(empty, "get_state")), payload(tool(empty, "get_state", {"detail": "song"}))
    # Accepted as they are (start_bar is ignored), and the same structure again changes nothing.
    again = error(tool(empty, "set_structure", {"sections": summary["sections"], "chords": song["chords"]}))
    assert again["code"] == "NO_CHANGE"


def test_chords_is_checked_where_the_pedal_reads_it(empty) -> None:
    build(empty)
    sections = [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]
    payload(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "| C  G |  F |"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C G | F"}  # bar lines at the edges are not bars
    too_long = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C | G | F"}}))
    assert too_long["code"] == "BAD_CHORDS" and too_long["where"] == "chords.A" and too_long["hint"]
    for wrong in ("Dm7:3 G7", "Dm7:3 G7:3", "Dm7:x G7:1"):
        err = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": f"C | {wrong}"}}))
        assert err["code"] == "BAD_CHORDS" and err["where"] == "chords.A.bar2"
    payload(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C | Dm7:3 G7:1", "B": "F"}}))  # fewer bars than the section is fine
    # A colon may belong to the chord's name; only a number after it counts as beats, and one chord fills its bar anyway.
    payload(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C:maj7 A:min | G:7", "B": "F"}}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"]["A"] == "C:maj7 A:min | G:7"
    hint = error(tool(empty, "set_structure", {"sections": sections, "chords": {"A": "C | D:min G:7"}}))["hint"]
    assert "G7" in hint and "G:7" in hint  # the spelling it takes, next to the one given


def test_a_shorter_section_keeps_the_start_of_its_chords(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "chords": {"A": "C | Am | F | G"}}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert payload(tool(empty, "get_state", {"detail": "song"}))["chords"] == {"A": "C | Am"}


def test_tempo_changes_stay_on_their_bars_and_say_so(empty) -> None:
    build(empty)  # 4 bars
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 96}, {"bar": 5, "bpm": 60, "ramp": True}]}))
    longer = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}, {"name": "A", "bars": 2}]}))
    assert "4 to 6 bars" in longer["tempo_warning"] and "set_tempo" in longer["tempo_warning"]
    shorter = error(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert shorter["code"] == "BAD_TEMPO" and shorter["where"] == "tempo_map" and "tempo_map" in shorter["hint"]
    fixed = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "tempo_map": []}))
    assert "tempo_warning" not in fixed


def test_a_clip_with_only_automation_keeps_its_section_and_the_error_says_why(empty) -> None:
    build(empty)
    curve = {"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 90]]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "controllers": [curve]}]}))
    err = error(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 2}]}))
    assert err["code"] == "STRUCTURE_CONFLICT" and "automation" in err["message"] and "automation" in err["hint"]
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": []}]}))
    assert payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 2}]}))["sections"] == [{"name": "B", "bars": 2, "start_bar": 1}]


# --- tracks and export ------------------------------------------------------


def test_empty_tracks_give_way_when_channels_run_out(empty) -> None:
    build(empty)
    for i in range(15):  # 16 pitched tracks with Lead; only Lead plays
        made = payload(tool(empty, "create_track", {"track": f"T{i}", "instrument": i}))
        assert "export_warning" not in made
    state = empty["store"].state
    assert [name for name, channel in track_channels(state).items() if channel is None] == [f"T{i}" for i in range(15)]
    assert export_bytes(state).tracks == 2  # the conductor and Lead
    # One that plays nothing but carries what needs no channel is still in the file, with just that.
    payload(tool(empty, "set_track", {"track": "T0", "system_exclusive": [{"bar": 1, "data": [125, 1]}], "texts": [{"bar": 1, "text": "x"}]}))
    row = next(t for t in timeline(empty["store"].state)["tracks"] if t["track"] == "T0")
    assert (row["channel"], row["plays"]) == (None, False)
    t0 = named(exported(empty), "T0")
    assert [m.type for _, m in t0 if m.type not in ("track_name", "end_of_track")] == ["text", "sysex"]
    payload(tool(empty, "set_track", {"track": "T0", "system_exclusive": [], "texts": []}))
    for i in range(15):
        written = payload(tool(empty, "write_clips", {"track": f"T{i}", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))
    assert written["export_warning"]["code"] == "TOO_MANY_TRACKS" and "automation" in written["export_warning"]["hint"]
    # The studio is told why a track has no channel: here it plays and none is left.
    assert {(t["channel"], t["plays"]) for t in timeline(empty["store"].state)["tracks"] if t["track"] == "T14"} == {(None, True)}
    assert error(tool(empty, "export_midi"))["code"] == "TOO_MANY_TRACKS"
    # Emptying one track is the way out the guide gives.
    emptied = payload(tool(empty, "write_clips", {"track": "T3", "clips": [{"section": "A", "kind": "notes", "notes": []}]}))
    assert "export_warning" not in emptied and export_bytes(empty["store"].state).tracks == 16


def test_instrument_suggestions() -> None:
    assert {"String Ensemble 1", "String Ensemble 2"} <= set(close_programs("Strings"))
    assert close_programs("Flutee")[0] == "Flute" and close_programs("Violinn")[0] == "Violin"
    assert close_programs("-1") == [] and close_programs("128") == [] and close_programs("Kazoo") == []
    assert close_programs("Electric Piano") == ["Electric Grand Piano", "Electric Piano 1", "Electric Piano 2"]  # only names with both words


def test_a_drum_clip_reports_its_range_in_drum_numbers(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    hits = [{"position": "1:1:0", "pitch": 36, "duration": "8n"}, {"position": "1:2:0", "pitch": 49, "duration": "8n"}]
    written = payload(tool(empty, "write_clips", {"track": "Drums", "clips": [{"section": "A", "kind": "notes", "notes": hits}]}))
    assert written["written"][0]["range"] == "36-49"


# --- effects and reading ----------------------------------------------------


def test_reset_and_a_setting_in_one_call(empty) -> None:
    build(empty)
    payload(tool(empty, "set_effects", {"reverb": {"type": "plate", "time": 100, "level": 90}}))
    out = payload(tool(empty, "set_effects", {"unset": ["reverb"], "reverb": {"type": "room1"}}))
    assert out["effects"]["reverb"] == {"type": "room1"}  # time and level went back, the new type stayed


def test_get_state_refuses_a_section_without_a_view(empty) -> None:
    build(empty)
    err = error(tool(empty, "get_state", {"section": "A", "track": "Lead"}))
    assert err["code"] == "BAD_ARGUMENT" and "detail=" in err["hint"]


def test_notes_as_lists_get_a_hint(empty) -> None:
    build(empty)
    err = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [["1:1:0", "E4", 960, 70]]}]}))
    assert err["code"] == "COMPILE_ERROR" and "\"position\"" in err["hint"] and "get_state" in err["hint"]  # the shape to write, and where the lists come from


def test_an_argument_a_tool_does_not_take_is_refused(empty) -> None:
    build(empty)
    before = len(history_rows(empty, limit=0))
    err = error(tool(empty, "set_track", {"track": "Lead", "style": "soft", "instrumnet": "Viola"}))
    assert err["code"] == "UNKNOWN_ARGUMENT" and err["where"] == "instrumnet"
    assert "'instrument'" in err["hint"] and "set_track" in err["hint"]  # the name it meant, and what the tool takes
    assert len(history_rows(empty, limit=0)) == before  # nothing ran, not even the style that was spelled right
    err = error(tool(empty, "join", {"token": "x"}))
    assert (err["code"], err["where"]) == ("UNKNOWN_ARGUMENT", "token") and "no arguments" in err["hint"]


def test_a_tool_name_that_does_not_exist_is_refused(empty) -> None:
    err = error(tool(empty, "get_song", {}))
    assert err["code"] == "UNKNOWN_TOOL" and err["where"] == "tool" and "get_state" in err["hint"]


def test_a_write_that_changes_nothing_is_not_recorded(empty) -> None:
    build(empty)
    payload(tool(empty, "set_tempo", {"tempo_map": [{"bar": 3, "bpm": 80, "ramp": True}]}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    before = empty["store"].latest_revision()
    assert error(tool(empty, "set_tempo", {"tempo_map": song["tempo_map"]}))["code"] == "NO_CHANGE"  # what is read is sent back as it is
    clip = payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"]
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))["code"] == "NO_CHANGE"
    assert empty["store"].latest_revision() == before
    # One clip that changes is enough for the call to be recorded, the unchanged one with it.
    other = {"section": "B", "kind": "notes", "notes": [NOTE]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip, other]}))
    assert empty["store"].latest_revision() == before + 1


def test_results_tell_what_others_changed_since_the_last_call(empty) -> None:
    build(empty)
    assert "changes_by_others" not in payload(tool(empty, "get_state"))  # only its own changes so far
    store = empty["store"]
    store.append("human", "track_updated", {"track": "Lead", "style": "airy"})  # the person, in the studio
    first = payload(tool(empty, "get_state"))
    assert first["changes_by_others"] == {"changes": [{"revision": store.latest_revision(), "author": "human", "type": "track_updated", "target": "Lead"}]}
    assert "changes_by_others" not in payload(tool(empty, "get_state"))  # told once
    err = error(tool(empty, "set_track", {"track": "Lead", "style": "airy"}))
    assert err["code"] == "NO_CHANGE"


def test_a_number_outside_its_range_is_answered_with_the_range_and_what_was_given(song) -> None:
    # One wording for every whole-number check, whichever tool and field it is.
    for name, args, where, message in (
        ("set_song_info", {"markers": [{"bar": "2", "text": "x"}]}, "markers[0].bar", "markers[0].bar must be a whole number from 1 to 5, got '2'"),
        ("set_song_info", {"markers": [{"bar": 2, "beat": 9, "text": "x"}]}, "markers[0].beat", "markers[0].beat must be a whole number from 1 to 4, got 9"),
        ("set_song_info", {"markers": [{"bar": 2, "tick": 1.5, "text": "x"}]}, "markers[0].tick", "markers[0].tick must be a whole number from 0 to 479, got 1.5"),
        ("set_track", {"track": "Piano", "mix": {"volume": 200}}, "mix.volume", "mix.volume must be a whole number from 0 to 127, got 200"),
        ("set_track", {"track": "Piano", "gs": {"velocity_sense_depth": 128}}, "gs.velocity_sense_depth", "gs.velocity_sense_depth must be a whole number from 0 to 127, got 128"),
    ):  # fmt: skip
        out = error(tool(song, name, args))
        assert (out["where"], out["message"]) == (where, message), out
