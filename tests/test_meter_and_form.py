"""Time signatures that belong to sections, and the form as it is played: the sections and their order, tempo and key
marks, signature edits that would lose something (delete or rebar), and curve points in any order. Driven through the
tools; the MIDI file is read with mido, and every expected tick is counted here at 480 ticks per quarter note."""

from __future__ import annotations

import io
import json

import mido
import pytest

from bandroom.core.history import changes_by_others
from bandroom.core.tracks import set_track

from .conftest import error, payload, registered_tools, serving, studio_midi, studio_song, tool
from .midi_view import song_bytes

QUARTER = 480
BAR = 4 * QUARTER  # a 4/4 bar
WALTZ = 3 * QUARTER  # a 3/4 bar
EXPRESSION, SUSTAIN = 11, 64
SECOND_AGENT = "ai.second"


def microseconds(bpm: float) -> int:
    """A tempo as a set-tempo event holds it: microseconds per quarter note."""
    return round(60_000_000 / bpm)


# --- writing ---------------------------------------------------------------------------------------------------------


def structure(session, *sections: dict, **more) -> dict:
    """Write sections and play them in the order given."""
    return payload(tool(session, "set_structure", {"sections": list(sections), "order": [row["name"] for row in sections], **more}))


def rows(listed: list[dict]) -> list[tuple[str, int, int]]:
    return [(row["section"], row["start_bar"], row["bars"]) for row in listed]


def section(session, name: str) -> dict:
    return payload(tool(session, "get_state", {"detail": "section", "section": name}))


def note(position: str, pitch: int | str = "C4", duration: int | str = "4n") -> dict:
    return {"position": position, "pitch": pitch, "duration": duration, "velocity": 80}


def write(session, track: str, section_name: str, notes: list[dict], **more):
    return tool(session, "write_clips", {"track": track, "clips": [{"section": section_name, "kind": "notes", "notes": notes, **more}]})


def positions(session, track: str, section_name: str) -> list[str]:
    return [row[0] for row in payload(tool(session, "get_state", {"detail": "notes", "section": section_name, "track": track}))["notes"]]


def clip(session, track: str, section_name: str) -> dict:
    return payload(tool(session, "get_state", {"detail": "clip", "section": section_name, "track": track}))["clip"]


# --- reading the MIDI file --------------------------------------------------------------------------------------------


def in_time(file: mido.MidiFile) -> list[list[tuple[int, mido.Message]]]:
    """Every track's messages with the tick each sounds at."""
    assert file.type == 1 and file.ticks_per_beat == QUARTER
    out = []
    for track in file.tracks:
        tick, timed = 0, []
        for message in track:
            tick += message.time
            timed.append((tick, message))
        out.append(timed)
    return out


def midi(session) -> list[list[tuple[int, mido.Message]]]:
    """The song as an export writes it now."""
    return in_time(mido.MidiFile(file=io.BytesIO(song_bytes(session))))


def of(tracks: list[list[tuple[int, mido.Message]]], name: str) -> list[tuple[int, mido.Message]]:
    return next(track for track in tracks if any(m.type == "track_name" and m.name == name for _, m in track))


def time_sigs(tracks) -> list[tuple[int, int, int]]:
    return [(t, m.numerator, m.denominator) for t, m in tracks[0] if m.type == "time_signature"]


def tempos(tracks) -> list[tuple[int, int]]:
    return [(t, m.tempo) for t, m in tracks[0] if m.type == "set_tempo"]


def keys(tracks) -> list[tuple[int, str]]:
    return [(t, m.key) for t, m in tracks[0] if m.type == "key_signature"]


def note_ons(session, track: str) -> list[tuple[int, int]]:
    return [(t, m.note) for t, m in of(midi(session), track) if m.type == "note_on" and m.velocity > 0]


def controller(session, track: str, number: int) -> list[tuple[int, int]]:
    return [(t, m.value) for t, m in of(midi(session), track) if m.type == "control_change" and m.control == number]


def sound(session) -> list[list[tuple[int, str]]]:
    """Everything in the file but the time signatures: what is heard, whatever the barlines."""
    return [[(t, str(m.copy(time=0))) for t, m in track if m.type != "time_signature"] for track in midi(session)]


# --- the tools ---------------------------------------------------------------------------------------------------------


def test_tools_with_tempo_written_where_it_belongs(empty) -> None:
    tools = {t["name"]: set(t["inputSchema"]["properties"]) for t in registered_tools(empty)}
    assert sorted(tools) == sorted([
        "join", "get_state", "get_selection", "get_guide", "get_sounds", "get_voices", "get_history", "get_tags", "import_midi", "export_midi", "export_wav", "listen",
        "sing", "set_structure", "set_song_info", "set_effects", "create_track", "set_track", "delete_track", "write_clips", "write_lyrics", "write_expression",
        "create_tag", "set_tag", "delete_tag", "restore_tag", "write_memo", "delete_memo", "restore_memo", "get_works", "get_save_points", "open_work", "create_work", "save_point", "copy_work",
        "patch_midi", "check_midi", "set_soundfont", "update_manual", "download_singing_engine",
        "transcribe", "listen_source", "get_transcription", "download_transcription",
        "separate_stems", "get_separation", "download_separation",
    ])  # fmt: skip
    assert (tools["patch_midi"], tools["check_midi"], tools["set_soundfont"]) == ({"edits"}, {"track", "bars", "first", "file"}, {"general_midi", "soundfont"})
    assert tools["download_singing_engine"] == {"consent"}
    assert tools["export_midi"] == {"at_revision", "tracks"}
    assert (tools["listen"], tools["sing"], tools["export_wav"]) == ({"bars", "file"}, {"track"}, {"bars", "tracks"})
    assert {"kind", "voice", "vocoder", "lexicons"} <= tools["create_track"] and tools["write_lyrics"] == {"track", "text", "language", "marks", "fit"}
    assert tools["set_structure"] == {"sections", "order", "time_sig_resolution"}
    assert tools["set_song_info"] == {
        "title", "bpm", "key", "time_sig", "metronome", "copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts",
        "system_exclusive", "sequencer_specific", "channel_prefixes", "file_events", "synthesizer", "track_end", "unset",
    }  # fmt: skip


UNKNOWN_NAMES = {
    "chords outside a section row": ("set_structure", {"chords": {"A": "C | G"}}),
    "tempo map outside a section row": ("set_structure", {"tempo_map": [{"bar": 2, "bpm": 80}]}),
    "time signature changes on the song": ("set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "3/4"}]}),
    "key changes on the song": ("set_song_info", {"key_changes": [{"bar": 3, "key": "D"}]}),
    "a section row": ("set_structure", {"sections": [{"name": "A", "tempo": 90}]}),
    "a tempo entry, before its value is looked at": ("set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 1, "bpm": 0, "curve": "ease"}]}]}),
    "a key entry, before its value is looked at": ("set_structure", {"sections": [{"name": "A", "key_changes": [{"bar": 1, "key": "H", "mode": "minor"}]}]}),
    "a signature change": ("set_structure", {"sections": [{"name": "A", "time_sig_changes": [{"bar": 2, "time_sig": "3/4", "beat": 1}]}]}),
    "a resolution": ("set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar", "keep": True}]}),
}


@pytest.mark.parametrize("case", UNKNOWN_NAMES)
def test_a_name_no_input_has_is_refused_wherever_it_is(empty, case) -> None:
    structure(empty, {"name": "A", "bars": 2})
    revision = empty["store"].latest_revision()
    assert error(tool(empty, *UNKNOWN_NAMES[case]))["code"] == "UNKNOWN_ARGUMENT"
    assert empty["store"].latest_revision() == revision


# --- sections own their time signatures --------------------------------------------------------------------------------


def test_a_section_carries_its_time_signature_wherever_it_plays(empty) -> None:
    made = structure(empty, {"name": "A", "bars": 2}, {"name": "W", "bars": 2, "time_sig": "3/4"}, {"name": "B", "bars": 1})
    assert made["bar_count"] == 5 and rows(made["sections"]) == [("A", 1, 2), ("W", 3, 2), ("B", 5, 1)]
    assert made["sections"] == payload(tool(empty, "get_state"))["sections"]
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "W", [note("2:3:0")]))
    assert error(write(empty, "Lead", "W", [note("1:4:0")]))["code"] == "BAD_POSITION"  # a 3/4 bar has three beats
    assert time_sigs(midi(empty)) == [(0, 4, 4), (2 * BAR, 3, 4), (2 * BAR + 2 * WALTZ, 4, 4)]
    assert note_ons(empty, "Lead") == [(2 * BAR + WALTZ + 2 * QUARTER, 60)]
    assert (section(empty, "W")["time_sig"], section(empty, "A")["time_sig"]) == ("3/4", "4/4")

    # Moved to the front, the waltz is still a waltz, and the song now opens in 3/4. A signature is sent where it changes.
    moved = payload(tool(empty, "set_structure", {"order": ["W", "A", "B"]}))
    assert rows(moved["sections"]) == [("W", 1, 2), ("A", 3, 2), ("B", 5, 1)]
    assert time_sigs(midi(empty)) == [(0, 3, 4), (2 * WALTZ, 4, 4)]
    assert note_ons(empty, "Lead") == [(WALTZ + 2 * QUARTER, 60)]
    assert payload(tool(empty, "get_state"))["time_sig"] == "3/4"


def test_the_songs_time_signature_is_what_a_new_section_starts_with(empty) -> None:
    structure(empty, {"name": "A", "bars": 2})
    told = payload(tool(empty, "set_song_info", {"time_sig": "3/4"}))
    # The music already written keeps its bars: the song still opens in 4/4, and 3/4 is the stored starting value.
    assert told["time_sig"] == "4/4" and told["starting_values"] == {"time_sig": "3/4", "bpm": 96, "key": "Am"} and told["bar_count"] == 2
    assert time_sigs(midi(empty)) == [(0, 4, 4)]
    sections = [{"name": "B", "bars": 1}, {"name": "A2", "copy_of": "A"}, {"name": "C", "bars": 1, "time_sig": "6/8"}]
    made = payload(tool(empty, "set_structure", {"sections": sections, "order": ["A", "B", "A2", "C"]}))
    assert rows(made["sections"]) == [("A", 1, 2), ("B", 3, 1), ("A2", 4, 2), ("C", 6, 1)]
    assert [section(empty, name)["time_sig"] for name in ("A", "B", "A2", "C")] == ["4/4", "3/4", "4/4", "6/8"]
    assert time_sigs(midi(empty)) == [(0, 4, 4), (2 * BAR, 3, 4), (2 * BAR + WALTZ, 4, 4), (4 * BAR + WALTZ, 6, 8)]


def test_a_signature_change_inside_a_section_goes_with_a_copy_and_is_taken_away_in_one(empty) -> None:
    changes = [{"bar": 4, "time_sig": "2/4"}, {"bar": 3, "time_sig": "6/8"}]
    structure(empty, {"name": "A", "bars": 4, "time_sig_changes": changes})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("3:4:0"), note("4:2:0", "D4")]))  # the fourth eighth of the 6/8 bar; the second quarter of the 2/4 bar
    payload(tool(empty, "set_structure", {"sections": [{"name": "A again", "copy_of": "A"}], "order": ["A", "A again"]}))
    six_eight, two_four = 6 * QUARTER // 2, 2 * QUARTER
    third, fourth, length = 2 * BAR, 2 * BAR + six_eight, 2 * BAR + six_eight + two_four
    assert time_sigs(midi(empty)) == [(0, 4, 4), (third, 6, 8), (fourth, 2, 4), (length, 4, 4), (length + third, 6, 8), (length + fourth, 2, 4)]
    once = [(third + 3 * QUARTER // 2, 60), (fourth + QUARTER, 62)]
    assert note_ons(empty, "Lead") == once + [(tick + length, pitch) for tick, pitch in once]
    in_order = [{"bar": 3, "time_sig": "6/8"}, {"bar": 4, "time_sig": "2/4"}]
    assert section(empty, "A")["time_sig_changes"] == section(empty, "A again")["time_sig_changes"] == in_order

    # Without its changes the copy is four 4/4 bars; nothing sat on a beat that is gone, so its notes keep their
    # positions. The section it was copied from stays as it is.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A again", "unset": ["time_sig_changes"]}]}))
    assert time_sigs(midi(empty)) == [(0, 4, 4), (third, 6, 8), (fourth, 2, 4), (length, 4, 4)]
    assert note_ons(empty, "Lead") == [*once, (length + 2 * BAR + 3 * QUARTER, 60), (length + 3 * BAR + QUARTER, 62)]
    assert "time_sig_changes" not in section(empty, "A again") and positions(empty, "Lead", "A again") == ["3:4:0", "4:2:0"]
    assert section(empty, "A")["time_sig_changes"] == in_order


def test_what_a_signature_says_of_the_metronome_is_the_songs_the_sections_or_the_changes(empty) -> None:
    clicks = lambda: [(t, m.clocks_per_click, m.notated_32nd_notes_per_beat) for t, m in midi(empty)[0] if m.type == "time_signature"]  # noqa: E731
    structure(empty, {"name": "A", "bars": 2}, {"name": "B", "bars": 3, "time_sig": "6/8", "time_sig_changes": [{"bar": 2, "time_sig": "4/4"}]})
    eighths = 6 * QUARTER // 2
    assert clicks() == [(0, 24, 8), (2 * BAR, 24, 8), (2 * BAR + eighths, 24, 8)]
    told = payload(tool(empty, "set_song_info", {"metronome": {"clocks_per_click": 48}}))
    assert told["metronome"] == {"clocks_per_click": 48}
    change = {"bar": 2, "time_sig": "4/4", "metronome": {"notated_32nds_per_quarter": 16}}
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "metronome": {"clocks_per_click": 36}, "time_sig_changes": [change]}]}))
    # What a change leaves out is its section's, and what a section leaves out is the song's.
    assert clicks() == [(0, 48, 8), (2 * BAR, 36, 8), (2 * BAR + eighths, 36, 16)]
    assert section(empty, "B")["time_sig_changes"] == [change]
    for wrong in ({}, {"clocks": 24}, {"clocks_per_click": 256}):
        assert error(tool(empty, "set_song_info", {"metronome": wrong}))["code"] == "BAD_TIME_SIG", wrong
    payload(tool(empty, "set_song_info", {"unset": ["metronome"]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "unset": ["metronome"]}]}))
    assert clicks() == [(0, 24, 8), (2 * BAR, 24, 8), (2 * BAR + eighths, 24, 16)]


# --- the order ---------------------------------------------------------------------------------------------------------


def test_a_section_takes_along_what_is_written_in_it_when_the_order_changes(empty) -> None:
    structure(empty, {"name": "A", "bars": 2}, {"name": "B", "bars": 1, "bpm": 60})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("2:1:0", 60)]))
    payload(write(empty, "Lead", "B", [note("1:1:0", 72)]))
    payload(tool(empty, "set_song_info", {"markers": [{"section": "A", "bar": 2, "text": "turn"}]}))
    markers = lambda: [(t, m.text) for t, m in midi(empty)[0] if m.type == "marker"]  # noqa: E731
    assert note_ons(empty, "Lead") == [(BAR, 60), (2 * BAR, 72)] and markers() == [(0, "A"), (BAR, "turn"), (2 * BAR, "B")]
    assert tempos(midi(empty)) == [(0, microseconds(96)), (2 * BAR, microseconds(60))]

    moved = payload(tool(empty, "set_structure", {"order": ["B", "A"]}))
    assert rows(moved["sections"]) == [("B", 1, 1), ("A", 2, 2)] and moved["bar_count"] == 3
    assert note_ons(empty, "Lead") == [(0, 72), (2 * BAR, 60)] and markers() == [(0, "B"), (BAR, "A"), (2 * BAR, "turn")]
    # B sets its tempo, and A, which sets none, goes on in it.
    assert tempos(midi(empty)) == [(0, microseconds(60))]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["markers"] == [{"section": "A", "bar": 2, "text": "turn"}]
    assert error(tool(empty, "set_structure", {"order": ["B", "A"]}))["code"] == "NO_CHANGE"


REFUSED = {
    "an empty order": ({"order": []}, "BAD_PAYLOAD"),
    "a section there is not": ({"order": ["A", "C"]}, "BAD_SECTION"),
    "a name that is not text": ({"order": ["A", {"section": "B"}]}, "BAD_ARGUMENT"),
    "a section twice": ({"order": ["A", "B", "A"]}, "BAD_SECTION"),
    "a new section the order leaves out": ({"sections": [{"name": "C", "bars": 1}]}, "BAD_SECTION"),
    "a new section without bars": ({"sections": [{"name": "C"}], "order": ["A", "B", "C"]}, "BAD_SECTION"),
    "one section edited twice": ({"sections": [{"name": "A", "bpm": 100}, {"name": "A", "key": "C"}]}, "BAD_PAYLOAD"),
    "a field set and unset": ({"sections": [{"name": "A", "bpm": 100, "unset": ["bpm"]}]}, "BAD_PAYLOAD"),
    "more bars than are written": ({"sections": [{"name": "A", "bars": 4, "written_bars": 3}]}, "BAD_SECTION"),
    "a name another section has": ({"sections": [{"name": "A", "new_name": "B"}]}, "BAD_SECTION"),
    "a new name for no section": ({"sections": [{"name": "C", "bars": 1, "new_name": "D"}], "order": ["A", "B", "D"]}, "BAD_SECTION"),
    "a tempo no MIDI file holds": ({"sections": [{"name": "A", "tempo_map": [{"bar": 1, "bpm": 0}]}]}, "BAD_TEMPO"),
    "a tempo on a bar the section does not have": ({"sections": [{"name": "A", "tempo_map": [{"bar": 9, "bpm": 80}]}]}, "BAD_TEMPO"),
    "two tempos at one position": ({"sections": [{"name": "A", "tempo_map": [{"bar": 2, "bpm": 80}, {"bar": 2, "beat": 1, "tick": 0, "bpm": 90}]}]}, "BAD_TEMPO"),
    "a key that is no key": ({"sections": [{"name": "A", "key_changes": [{"bar": 1, "key": "H"}]}]}, "BAD_KEY"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_wrong_structure_input_is_refused_and_nothing_is_recorded(empty, case) -> None:
    structure(empty, {"name": "A", "bars": 2}, {"name": "B", "bars": 1})
    revision = empty["store"].latest_revision()
    args, code = REFUSED[case]
    assert error(tool(empty, "set_structure", args))["code"] == code
    assert empty["store"].latest_revision() == revision


def test_a_section_can_be_left_out_of_the_order_read_and_put_back(empty) -> None:
    structure(empty, {"name": "A", "bars": 1}, {"name": "B", "bars": 1, "chords": "C"})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "B", [note("1:1:0", 72)]))
    out = payload(tool(empty, "set_structure", {"order": ["A"]}))
    assert rows(out["sections"]) == [("A", 1, 1)] and "Lead@B: all (section B is out of the song)" in out["not_played"]
    assert payload(tool(empty, "get_state"))["set_aside"] == ["B"] and note_ons(empty, "Lead") == []
    aside = section(empty, "B")
    assert aside["set_aside"] is True and "start_bar" not in aside and aside["chords"] == "C"
    assert clip(empty, "Lead", "B")["notes"] == [note("1:1:0", 72)]
    back = payload(tool(empty, "set_structure", {"order": ["B", "A"]}))
    assert "not_played" not in back and any(line.startswith("Lead@B") for line in back["returned"])
    assert note_ons(empty, "Lead") == [(0, 72)] and "set_aside" not in payload(tool(empty, "get_state"))


def test_a_section_renamed_keeps_everything_and_its_marker_takes_the_new_name(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("1:1:0", 60)]))
    payload(tool(empty, "set_track", {"track": "Lead", "texts": [{"section": "A", "bar": 2, "text": "breathe"}]}))
    before = sound(empty)
    made = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "new_name": "Verse"}]}))
    assert rows(made["sections"]) == [("Verse", 1, 2), ("B", 3, 1)] and "not_played" not in made
    assert (section(empty, "Verse")["chords"], positions(empty, "Lead", "Verse")) == ("C | G", ["1:1:0"])
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["texts"] == [{"section": "Verse", "bar": 2, "text": "breathe"}]
    after = sound(empty)
    assert after[1:] == before[1:] and [row for row in after[0] if row not in before[0]] == [(0, next(line for tick, line in after[0] if "Verse" in line))]
    # A row names the section it edits as it was before the call; the order takes the new names.
    told = payload(tool(empty, "set_structure", {"sections": [{"name": "Verse", "new_name": "Refrain"}, {"name": "B", "new_name": "Verse"}], "order": ["Verse", "Refrain"]}))
    assert rows(told["sections"]) == [("Verse", 1, 1), ("Refrain", 2, 2)] and positions(empty, "Lead", "Refrain") == ["1:1:0"]
    # Its id stays with the section through every name, the names it had included; a new one has its own.
    first, second = (row["id"] for row in made["sections"])
    assert first != second and [row["id"] for row in told["sections"]] == [second, first] == [section(empty, name)["id"] for name in ("Verse", "Refrain")]
    added = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["Verse", "Refrain", "A"]}))
    assert added["sections"][2]["id"] not in (first, second)


def test_a_sections_marker_can_have_its_own_text_or_none(empty) -> None:
    structure(empty, {"name": "A", "bars": 1}, {"name": "B", "bars": 1, "marker": "Refrain"}, {"name": "C", "bars": 1, "marker": ""})
    markers = lambda: [(t, m.text) for t, m in midi(empty)[0] if m.type == "marker"]  # noqa: E731
    assert markers() == [(0, "A"), (BAR, "Refrain")]
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "unset": ["marker"]}, {"name": "C", "unset": ["marker"]}]}))
    assert markers() == [(0, "A"), (BAR, "B"), (2 * BAR, "C")]


def test_a_lift_raises_the_notes_and_the_key_and_leaves_the_drums(empty) -> None:
    payload(tool(empty, "set_song_info", {"key": "C"}))
    structure(empty, {"name": "V", "bars": 1}, {"name": "C", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    payload(write(empty, "Lead", "C", [note("1:1:0", 60), note("1:2:0", 127)]))
    payload(write(empty, "Drums", "C", [note("1:1:0", 36, "8n")]))
    last = {"name": "C lifted", "copy_of": "C", "transpose": 1, "key_changes": [{"bar": 1, "beat": 3, "key": "G"}]}
    lifted = payload(tool(empty, "set_structure", {"sections": [last], "order": ["V", "C", "C lifted"]}))
    # The top MIDI note has nowhere to go a semitone up: it is kept and left out of that section.
    assert note_ons(empty, "Lead") == [(BAR, 60), (BAR + QUARTER, 127), (2 * BAR, 61)]
    assert "Lead@C lifted (transposed): notes[1]" in lifted["not_played"]
    assert note_ons(empty, "Drums") == [(BAR, 36), (2 * BAR, 36)]
    # C major a semitone up is D-flat major (five flats, not seven sharps); the G major written inside it becomes A-flat.
    assert keys(midi(empty)) == [(0, "C"), (2 * BAR, "Db"), (2 * BAR + 2 * QUARTER, "Ab")]

    # Six semitones up, F-sharp and G-flat major both have six accidentals: sharps, since C major leans neither way.
    payload(tool(empty, "set_structure", {"sections": [{"name": "C lifted", "transpose": 6}]}))
    assert note_ons(empty, "Lead")[-1] == (2 * BAR, 66)
    assert keys(midi(empty))[1:] == [(2 * BAR, "F#"), (2 * BAR + 2 * QUARTER, "Db")]


def test_tempo_and_key_go_on_until_a_section_sets_another(empty) -> None:
    """The song's values open it, a section's own and its marks set others, and nothing returns by itself."""
    marks = {"tempo_map": [{"bar": 2, "bpm": 100}, {"bar": 3, "bpm": 50, "ramp": True}], "key_changes": [{"bar": 2, "key": "D"}]}
    structure(empty, {"name": "V", "bars": 2}, {"name": "C", "bars": 2, "bpm": 120, "key": "C", **marks}, {"name": "O", "bars": 1})
    file = midi(empty)
    assert keys(file) == [(0, "Am"), (2 * BAR, "C"), (3 * BAR, "D")]
    changes = tempos(file)
    assert [change for change in changes if change[0] <= 3 * BAR] == [(0, microseconds(96)), (2 * BAR, microseconds(120)), (3 * BAR, microseconds(100))]
    # The ritardando over the last bar of the chorus arrives where the chorus ends, and the last section goes on in it.
    stepped = [(tick, 60_000_000 / tempo) for tick, tempo in changes if 3 * BAR < tick < 4 * BAR]
    assert [tick for tick, _ in stepped] == [3 * BAR + 120 * step for step in range(1, 16)]  # a step every 120 ticks
    assert [bpm for _, bpm in stepped] == pytest.approx([100 - 50 * step / 16 for step in range(1, 16)], abs=0.01)
    assert [change for change in changes if change[0] >= 4 * BAR] == [(4 * BAR, microseconds(50))]

    chorus = section(empty, "C")
    assert (chorus["bpm"], chorus["key"]) == (120, "C") and {field: chorus[field] for field in marks} == marks
    # What is read goes back as it is.
    assert error(tool(empty, "set_structure", {"sections": [{"name": "C", **marks}]}))["code"] == "NO_CHANGE"
    # Without its own tempo the chorus goes on in the tempo it is reached with; the last section can set its own.
    payload(tool(empty, "set_structure", {"sections": [{"name": "C", "unset": ["bpm"]}, {"name": "O", "bpm": 96, "key": "Am"}]}))
    changes = tempos(midi(empty))
    assert changes[:2] == [(0, microseconds(96)), (3 * BAR, microseconds(100))] and "bpm" not in section(empty, "C")
    assert changes[-1] == (4 * BAR, microseconds(96)) and keys(midi(empty))[-1] == (4 * BAR, "Am")


def test_the_heading_is_how_the_song_opens_and_the_starting_values_are_what_is_stored(empty) -> None:
    told = payload(tool(empty, "set_song_info", {"bpm": 90, "key": "D"}))  # before any structure: the song's own values
    assert (told["bpm"], told["key"], told["time_sig"]) == (90, "D", "4/4") and told["starting_values"] == {"time_sig": "4/4", "bpm": 90, "key": "D"}
    assert {"revision", "title", "bar_count", "seconds"} <= set(told) and not {"time_sig_changes", "key_changes"} & set(told)
    assert error(tool(empty, "set_song_info", {"bpm": 0}))["code"] == "BAD_TEMPO"
    structure(empty, {"name": "V", "bars": 1})
    assert tempos(midi(empty)) == [(0, microseconds(90))] and keys(midi(empty)) == [(0, "D")]

    # The opening section's own tempo and key are what the song opens with; the song's stay stored and read.
    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "bpm": 72, "key": "Em"}]}))
    summary, song = payload(tool(empty, "get_state")), payload(tool(empty, "get_state", {"detail": "song"}))
    assert (summary["bpm"], summary["key"]) == (song["bpm"], song["key"]) == (72, "Em")
    assert song["starting_values"] == {"time_sig": "4/4", "bpm": 90, "key": "D"}
    assert tempos(midi(empty)) == [(0, microseconds(72))] and keys(midi(empty)) == [(0, "Em")]
    told = payload(tool(empty, "set_song_info", {"bpm": 100}))
    assert told["bpm"] == 72 and told["starting_values"]["bpm"] == 100 and tempos(midi(empty)) == [(0, microseconds(72))]

    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "unset": ["bpm", "key"]}]}))
    summary = payload(tool(empty, "get_state"))
    assert (summary["bpm"], summary["key"]) == (100, "D") and not {"bpm", "key"} & set(section(empty, "V"))
    assert tempos(midi(empty)) == [(0, microseconds(100))] and keys(midi(empty)) == [(0, "D")]


# --- reads -------------------------------------------------------------------------------------------------------------


def test_the_song_reads_as_sections_and_a_section_as_it_is_written(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "chords": "C | G", "transpose": 2}, {"name": "B", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "B", [note("1:1:0")]))
    summary = payload(tool(empty, "get_state"))
    listed = summary["sections"]
    assert all(set(row) == {"section", "id", "start_bar", "bars"} for row in listed) and rows(listed) == [("A", 1, 2), ("B", 3, 1)]
    assert not {"time_sig_changes", "key_changes", "tempo_map", "set_aside"} & set(summary)
    assert payload(tool(empty, "join"))["song"]["sections"] == listed

    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert song["sections"] == listed and song["chords"] == {"A": "C | G"}
    assert song["starting_values"] == {"time_sig": "4/4", "bpm": 96, "key": "Am"}
    assert not {"time_sig_changes", "key_changes", "tempo_map"} & set(song)

    assert section(empty, "A") == {"section": "A", "id": listed[0]["id"], "start_bar": 1, "bars": 2, "time_sig": "4/4", "transpose": 2, "chords": "C | G", "clips": {}}
    b = section(empty, "B")
    assert (b["start_bar"], b["chords"], b["clips"]["Lead"]["notes"]) == (3, None, 1)


@pytest.mark.usefixtures("engine_not_run")  # the sections and the playback's file are what is written
def test_the_studio_gets_the_sections_as_played(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "written_bars": 3}, {"name": "W", "bars": 1, "time_sig": "3/4"})
    with serving(empty["ws"], empty["store"]) as server:
        song = studio_song(server)
        playback = in_time(mido.MidiFile(file=io.BytesIO(studio_midi(server))))
    assert [(row["section"], row["start_bar"], row["bars"], row["start_tick"], row["ticks"]) for row in song["sections"]] == [("A", 1, 2, 0, 2 * BAR), ("W", 3, 1, 2 * BAR, WALTZ)]
    assert "tempo_map" not in song
    assert time_sigs(playback) == time_sigs(midi(empty)) == [(0, 4, 4), (2 * BAR, 3, 4)]


# --- a signature edit that would lose something -------------------------------------------------------------------------


def losing_song(session) -> None:
    """A section of two 4/4 bars with something on beat 4 of bar 2 in every kind of place: a note, a curve point, a timed
    chord, a tempo change, and a marker of the song's. Another section follows it."""
    structure(session, {"name": "A", "bars": 2, "chords": "C | Dm7:3 G7:1", "tempo_map": [{"bar": 2, "beat": 4, "bpm": 80}]}, {"name": "Z", "bars": 1})
    payload(tool(session, "set_song_info", {"markers": [{"section": "A", "bar": 2, "beat": 4, "text": "hit"}]}))
    payload(tool(session, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:4:0", 110], ["2:1:0", 80]]
    payload(write(session, "Lead", "A", [note("1:1:0", 60), note("2:4:0", 64)], controllers=[{"controller": "expression", "points": points}]))
    payload(write(session, "Lead", "Z", [note("1:4:0", 72)]))


def test_a_signature_that_takes_beats_away_asks_first_and_changes_nothing(empty) -> None:
    losing_song(empty)
    revision, file = empty["store"].latest_revision(), song_bytes(empty)
    asked = error(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}]}))
    assert asked["code"] == "TIME_SIG_RESOLUTION_REQUIRED" and asked["hint"]
    assert [(found["section"], found["choices"]) for found in asked["affected"]] == [("A", ["delete", "rebar"])]
    listed = " | ".join(asked["affected"][0]["items"])
    # The note with where it is written, the curve point, the chord, the tempo change and the marker.
    for part in ("Lead@A", "notes[1]", "2:4:0", "controllers[0].points[1]", "chords.A", "G7", "tempo_map[0]", "markers[0]"):
        assert part in listed, part
    assert "notes[0]" not in listed and "points[0]" not in listed and "points[2]" not in listed  # only what would be lost
    assert empty["store"].latest_revision() == revision and song_bytes(empty) == file
    assert section(empty, "A")["time_sig"] == "4/4"


def test_delete_takes_away_what_the_new_signature_has_no_beat_for(empty) -> None:
    losing_song(empty)
    edit = {"sections": [{"name": "A", "time_sig": "3/4"}]}
    asked = error(tool(empty, "set_structure", edit))
    done = payload(tool(empty, "set_structure", {**edit, "time_sig_resolution": [{"section": "A", "choice": "delete"}]}))
    assert sorted(done["deleted"]) == sorted(asked["affected"][0]["items"]) and "not_played" not in done  # nothing is put aside
    assert rows(done["sections"]) == [("A", 1, 2), ("Z", 3, 1)]
    file = midi(empty)
    assert time_sigs(file) == [(0, 3, 4), (2 * WALTZ, 4, 4)]
    assert note_ons(empty, "Lead") == [(0, 60), (2 * WALTZ + 3 * QUARTER, 72)] and positions(empty, "Lead", "A") == ["1:1:0"]
    assert microseconds(80) not in [tempo for _, tempo in tempos(file)] and not [m for _, m in file[0] if m.type == "marker" and m.text == "hit"]
    assert "G7" not in section(empty, "A")["chords"] and not payload(tool(empty, "get_state", {"detail": "song"})).get("markers")
    # The curve's two other points stay where they are written and join: 60 at the start to 80 at bar 2.
    assert clip(empty, "Lead", "A")["controllers"] == [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 80]]}]
    curve = controller(empty, "Lead", EXPRESSION)
    assert curve[0] == (0, 60) and curve[-1] == (WALTZ, 80)
    assert [value for _, value in curve] == sorted(value for _, value in curve)


def test_rebar_redraws_the_barlines_and_the_song_sounds_the_same(empty) -> None:
    structure(empty, {"name": "A", "bars": 3, "chords": "C | G | Am"}, {"name": "B", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:4:0", 110], ["2:1:0", 80]]
    payload(write(empty, "Lead", "A", [note("1:1:0", 60), note("2:4:0", 64), note("3:4:240", 67, "8n")], controllers=[{"controller": "expression", "points": points}]))
    payload(write(empty, "Lead", "B", [note("1:1:0", 72)]))
    payload(tool(empty, "create_tag", {"tag": "turn", "text": "the second bar", "from_bar": 2, "to_bar": 2}))
    before = sound(empty)
    done = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))

    # Three 4/4 bars are four 3/4 bars; every note and point sounds at the tick it did.
    assert done["bar_count"] == 5 and rows(done["sections"]) == [("A", 1, 4), ("B", 5, 1)] and "deleted" not in done
    assert time_sigs(midi(empty)) == [(0, 3, 4), (3 * BAR, 4, 4)] and sound(empty) == before
    a = section(empty, "A")
    assert (a["bars"], a["time_sig"]) == (4, "3/4") and "time_sig_changes" not in a
    # Ticks 0, 3360 and 5520 of the section, and the points' 0, 1440 and 1920, in 3/4 bars of 1440.
    assert positions(empty, "Lead", "A") == ["1:1:0", "3:2:0", "4:3:240"]
    assert clip(empty, "Lead", "A")["controllers"][0]["points"] == [["1:1:0", 60], ["2:1:0", 110], ["2:2:0", 80]]
    # Each chord keeps its four quarter notes, split where a new barline falls.
    assert a["chords"] == "C | C:1 G:2 | G:2 Am:1 | Am"
    # The tag stays on song bar 2, which is other music now.
    assert done["warnings"] == ["Review tag turn after rebar."]


def test_rebar_ends_the_section_where_it_ended_with_a_shorter_last_bar(empty) -> None:
    structure(empty, {"name": "A", "bars": 2}, {"name": "B", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("2:4:0", 64)]))
    payload(write(empty, "Lead", "B", [note("1:1:0", 72)]))
    done = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    # Eight quarter notes are two 3/4 bars and one of 2/4, so B still enters at the same tick.
    assert rows(done["sections"]) == [("A", 1, 3), ("B", 4, 1)]
    assert time_sigs(midi(empty)) == [(0, 3, 4), (2 * WALTZ, 2, 4), (2 * BAR, 4, 4)]
    assert section(empty, "A")["time_sig_changes"] == [{"bar": 3, "time_sig": "2/4"}, {"bar": 4, "time_sig": "3/4"}]
    assert note_ons(empty, "Lead") == [(BAR + 3 * QUARTER, 64), (2 * BAR, 72)] and positions(empty, "Lead", "A") == ["3:2:0"]


def test_with_nothing_lost_an_edit_keeps_positions_and_rebar_keeps_time(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "time_sig": "3/4"})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("1:2:0", 60), note("2:3:0", 64)]))
    assert note_ons(empty, "Lead") == [(QUARTER, 60), (WALTZ + 2 * QUARTER, 64)]
    eighth, edit = QUARTER // 2, {"sections": [{"name": "A", "time_sig": "6/8"}]}

    # 6/8 has a beat 2 and a beat 3, so nothing is asked: the notes stay on them, and those beats are eighths now.
    payload(tool(empty, "set_structure", edit))
    assert time_sigs(midi(empty)) == [(0, 6, 8)] and positions(empty, "Lead", "A") == ["1:2:0", "2:3:0"]
    assert note_ons(empty, "Lead") == [(eighth, 60), (WALTZ + 2 * eighth, 64)]

    # 3/4 written back, the notes are on the same beats again, quarters now.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}]}))
    assert positions(empty, "Lead", "A") == ["1:2:0", "2:3:0"] and note_ons(empty, "Lead") == [(QUARTER, 60), (WALTZ + 2 * QUARTER, 64)]
    # Rebar instead: the notes stay in time, and are written on the eighths they fall on.
    payload(tool(empty, "set_structure", {**edit, "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    assert time_sigs(midi(empty)) == [(0, 6, 8)] and positions(empty, "Lead", "A") == ["1:3:0", "2:5:0"]
    assert note_ons(empty, "Lead") == [(QUARTER, 60), (WALTZ + 2 * QUARTER, 64)]


WRONG_RESOLUTIONS = {
    "a choice that is neither": {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "hide"}]},
    "two choices for one section": {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}, {"section": "A", "choice": "delete"}]},
    "a choice for a section whose signature is not edited": {"sections": [{"name": "B", "bpm": 100}], "time_sig_resolution": [{"section": "A", "choice": "delete"}]},
    "rebar with another edit of the section": {"sections": [{"name": "A", "time_sig": "3/4", "chords": "C"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]},
    "rebar with the order": {"sections": [{"name": "A", "time_sig": "3/4"}], "order": ["A", "B"], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]},
    "delete naming a section that loses nothing": {"sections": [{"name": "A", "time_sig": "3/4"}, {"name": "B", "time_sig": "3/4"}],
                                                   "time_sig_resolution": [{"section": "A", "choice": "delete"}, {"section": "B", "choice": "delete"}]},
    "rebar leaving out an edited section": {"sections": [{"name": "A", "time_sig": "3/4"}, {"name": "B", "time_sig": "3/4"}],
                                            "time_sig_resolution": [{"section": "A", "choice": "rebar"}]},
}


@pytest.mark.parametrize("case", WRONG_RESOLUTIONS)
def test_a_wrong_or_mixed_resolution_is_refused(empty, case) -> None:
    structure(empty, {"name": "A", "bars": 2}, {"name": "B", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("2:4:0")]))
    revision = empty["store"].latest_revision()
    assert error(tool(empty, "set_structure", WRONG_RESOLUTIONS[case]))["code"] == "BAD_TIME_SIG"
    assert empty["store"].latest_revision() == revision


@pytest.mark.parametrize("choice", ["rebar", "delete"])
def test_each_choice_names_its_own_sections_and_a_retry_built_from_the_offer_runs(empty, choice) -> None:
    structure(empty, {"name": "A", "bars": 1}, {"name": "B", "bars": 1})
    payload(tool(empty, "set_song_info", {"markers": [{"section": "A", "bar": 1, "beat": 4, "text": "four"}]}))
    edit = {"sections": [{"name": "A", "time_sig": "3/4"}, {"name": "B", "time_sig": "2/4"}]}
    asked = error(tool(empty, "set_structure", edit))
    # Delete names the section that loses something; rebar names every section the request edits.
    assert [(found["section"], found["choices"], len(found["items"])) for found in asked["affected"]] == [("A", ["delete", "rebar"], 1), ("B", ["rebar"], 0)]

    done = payload(tool(empty, "set_structure", {**edit, "time_sig_resolution": offered(asked, choice)}))
    if choice == "rebar":
        assert "deleted" not in done
    else:
        assert done["deleted"] == asked["affected"][0]["items"] and time_sigs(midi(empty)) == [(0, 3, 4), (WALTZ, 2, 4)]


EDIT_ABC = {"sections": [{"name": "A", "time_sig": "3/4"}, {"name": "B", "time_sig": "2/4"}, {"name": "C", "time_sig": "3/4"}]}


def offered(refusal: dict, choice: str) -> list[dict]:
    return [{"section": found["section"], "choice": choice} for found in refusal["affected"] if choice in found["choices"]]


def affected(refusal: dict) -> list[tuple]:
    return [(found["section"], found["choices"], len(found["items"])) for found in refusal["affected"]]


def asked_again_after_another_edit(empty) -> tuple[list[dict], dict]:
    """The delete offered for A, then asked again: a marker went on beat 3 of B, which 2/4 does not have, so B now loses
    something the delete does not name. The delete first offered, and the refusal that asks again."""
    structure(empty, *({"name": name, "bars": 1} for name in "ABC"))
    payload(tool(empty, "create_track", {"track": "Locked", "instrument": "Cello"}))
    four = {"section": "A", "bar": 1, "beat": 4, "text": "four"}
    payload(tool(empty, "set_song_info", {"markers": [four]}))
    first = offered(error(tool(empty, "set_structure", EDIT_ABC)), "delete")
    assert first == [{"section": "A", "choice": "delete"}]
    markers = [four, {"section": "B", "bar": 1, "beat": 3, "text": "three"}]
    payload(tool(empty, "set_song_info", {"markers": markers}))
    revision = empty["store"].latest_revision()
    asked = error(tool(empty, "set_structure", {**EDIT_ABC, "time_sig_resolution": first}))
    assert asked["code"] == "TIME_SIG_RESOLUTION_REQUIRED"
    assert affected(asked) == [("A", ["delete", "rebar"], 1), ("B", ["delete", "rebar"], 1), ("C", ["rebar"], 0)]
    assert empty["store"].latest_revision() == revision and payload(tool(empty, "get_state", {"detail": "song"}))["markers"] == markers
    return first, asked


def test_a_delete_that_leaves_out_a_section_losing_something_after_another_edit_is_asked_again(empty) -> None:
    _, asked = asked_again_after_another_edit(empty)
    # The whole request sent again from the current offer runs.
    done = payload(tool(empty, "set_structure", {**EDIT_ABC, "time_sig_resolution": offered(asked, "delete")}))
    assert sorted(done["deleted"]) == sorted(item for found in asked["affected"] for item in found["items"])
    assert time_sigs(midi(empty)) == [(0, 3, 4), (WALTZ, 2, 4), (WALTZ + 2 * QUARTER, 3, 4)]


def test_a_delete_naming_a_locked_tracks_text_is_refused_and_rebar_is_offered(empty) -> None:
    first, asked = asked_again_after_another_edit(empty)
    # B also gets a text on a track the person then locks.
    payload(tool(empty, "set_track", {"track": "Locked", "texts": [{"section": "B", "bar": 1, "beat": 3, "text": "three"}]}))
    set_track(empty["store"], "human", "Locked", owner="human")
    revision = empty["store"].latest_revision()
    # Naming B would delete that text: refused. Naming a section that loses nothing stays wrong.
    refused = error(tool(empty, "set_structure", {**EDIT_ABC, "time_sig_resolution": offered(asked, "delete")}))
    assert refused["code"] == "NOT_OWNER" and "Locked" in refused["message"]
    assert error(tool(empty, "set_structure", {**EDIT_ABC, "time_sig_resolution": [*first, {"section": "C", "choice": "delete"}]}))["code"] == "BAD_TIME_SIG"
    # Leaving B out does not try to delete it: asked again, with B's items listed and only rebar offered.
    again = error(tool(empty, "set_structure", {**EDIT_ABC, "time_sig_resolution": first}))
    assert again["code"] == "TIME_SIG_RESOLUTION_REQUIRED" and "Locked" in again["hint"]
    assert affected(again) == [("A", ["rebar"], 1), ("B", ["rebar"], 2), ("C", ["rebar"], 0)]
    assert empty["store"].latest_revision() == revision
    assert "deleted" not in payload(tool(empty, "set_structure", {**EDIT_ABC, "time_sig_resolution": offered(again, "rebar")}))


def test_no_pedal_is_sent_but_the_one_written_and_rebar_keeps_it_in_time(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "chords": "C | G"})
    payload(tool(empty, "create_track", {"track": "Piano", "instrument": "Acoustic Grand Piano"}))
    notes = [note("1:1:0", 60, "1n"), note("2:1:0", 64, "1n")]
    payload(write(empty, "Piano", "A", notes))
    assert controller(empty, "Piano", SUSTAIN) == []
    points = [["1:1:0", 127, "step"], ["2:1:0", 0, "step"], ["2:1:20", 127, "step"]]
    payload(write(empty, "Piano", "A", notes, controllers=[{"controller": "sustain", "points": points}]))
    pedal = [(0, 127), (BAR, 0), (BAR + 20, 127)]
    assert controller(empty, "Piano", SUSTAIN) == pedal  # it stays down: nothing lifts it at the end
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "2/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    assert time_sigs(midi(empty)) == [(0, 2, 4)] and controller(empty, "Piano", SUSTAIN) == pedal


def test_rebar_readdresses_tracks_the_caller_may_not_write_and_delete_does_not(empty) -> None:
    structure(empty, {"name": "A", "bars": 3})
    for track, instrument in (("Mine", "Flute"), ("Theirs", "Violin"), ("Locked", "Cello")):
        payload(tool(empty, "create_track", {"track": track, "instrument": instrument}))
        payload(write(empty, track, "A", [note("1:1:0", 60), note("2:4:0", 64)]))
    # A second agent, in the work's record, is given one track; the person locks another.
    store = empty["store"]
    store.append("human", "library_added", {"item_id": SECOND_AGENT, "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    set_track(store, "human", "Theirs", owner=SECOND_AGENT)
    set_track(store, "human", "Locked", owner="human")
    seen = store.latest_revision()  # the second agent has seen the song as it is
    payload(tool(empty, "export_midi"))  # the file as the song is now
    before, edit = sound(empty), {"sections": [{"name": "A", "time_sig": "3/4"}]}

    # Deleting needs each track's authority, so it is not offered, and is refused when asked for.
    asked = error(tool(empty, "set_structure", edit))
    assert asked["code"] == "TIME_SIG_RESOLUTION_REQUIRED" and [found["choices"] for found in asked["affected"]] == [["rebar"]]
    revision = store.latest_revision()
    refused = error(tool(empty, "set_structure", {**edit, "time_sig_resolution": [{"section": "A", "choice": "delete"}]}))
    assert refused["code"] == "NOT_OWNER" and all(track in json.dumps(refused) for track in ("Theirs", "Locked"))
    assert store.latest_revision() == revision

    # Redrawing the barlines changes no content: it is done on every track, and the others are told.
    done = payload(tool(empty, "set_structure", {**edit, "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    assert time_sigs(midi(empty)) == [(0, 3, 4)] and sound(empty) == before
    for track in ("Mine", "Theirs", "Locked"):
        assert positions(empty, track, "A") == ["1:1:0", "3:2:0"], track  # tick 3360 is the second beat of the third 3/4 bar
    owners = [payload(tool(empty, "get_state", {"detail": "track", "track": track}))["owner"] for track in ("Mine", "Theirs", "Locked")]
    assert owners == ["ai.main", SECOND_AGENT, "human"]
    told = changes_by_others(store, SECOND_AGENT, seen, store.state)["changes"]
    assert {"revision": done["revision"], "author": "ai.main", "type": "structure_set"}.items() <= told[-1].items()
    assert error(write(empty, "Locked", "A", [note("1:1:0", 62)]))["code"] == "NOT_OWNER"  # the lock still keeps its notes


def test_a_signature_edit_beside_another_offers_only_delete_and_takes_the_list_as_read(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "tempo_map": [{"bar": 2, "beat": 4, "bpm": 90}, {"bar": 2, "bpm": 100}]})
    edit = {"name": "A", "bars": 3, "time_sig": "3/4"}
    asked = error(tool(empty, "set_structure", {"sections": [edit]}))
    assert asked["code"] == "TIME_SIG_RESOLUTION_REQUIRED" and [found["choices"] for found in asked["affected"]] == [["delete"]]
    assert "rebar" not in asked["hint"]  # the hint offers only what the request can take
    # Resent with the list as read, the deleted mark is taken as sent back, not as a new one.
    resent = {"sections": [{**edit, "tempo_map": section(empty, "A")["tempo_map"]}], "time_sig_resolution": [{"section": "A", "choice": "delete"}]}
    done = payload(tool(empty, "set_structure", resent))
    assert done["deleted"] == asked["affected"][0]["items"] and section(empty, "A")["tempo_map"] == [{"bar": 2, "bpm": 100}]
    assert time_sigs(midi(empty)) == [(0, 3, 4)] and tempos(midi(empty)) == [(0, microseconds(96)), (WALTZ, microseconds(100))]


def test_what_is_past_the_bars_a_section_plays_is_kept_and_plays_when_they_are_back(empty) -> None:
    structure(empty, {"name": "A", "bars": 2, "chords": "C | G", "tempo_map": [{"bar": 2, "bpm": 90}]}, {"name": "B", "bars": 1})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("1:1:0", 60), note("2:1:0", 62)]))
    whole = sound(empty)
    short = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert rows(short["sections"]) == [("A", 1, 1), ("B", 2, 1)] and section(empty, "A")["written_bars"] == 2
    assert set(short["not_played"]) == {"A: tempo_map[0]", "chords.A: bar 2", "Lead@A: notes[1]"}
    assert note_ons(empty, "Lead") == [(0, 60)] and tempos(midi(empty)) == [(0, microseconds(96))]
    # A list written whole replaces what plays and keeps what does not.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 1, "beat": 3, "bpm": 80}]}]}))
    assert section(empty, "A")["tempo_map"] == [{"bar": 1, "beat": 3, "bpm": 80}, {"bar": 2, "bpm": 90}]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "tempo_map": []}]}))
    back = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert "A: tempo_map[0]" in back["returned"] and "Lead@A: notes[1]" in back["returned"] and "not_played" not in back
    assert sound(empty) == whole


# --- curve points ------------------------------------------------------------------------------------------------------


def test_curve_points_are_taken_in_any_order_and_played_in_time_order(empty) -> None:
    structure(empty, {"name": "A", "bars": 2})
    for track in ("Lead", "Twin"):
        payload(tool(empty, "create_track", {"track": track, "instrument": "Violin"}))
    shuffled = [["2:1:0", 80], ["1:1:0", 60], ["1:3:0", 110]]
    payload(write(empty, "Lead", "A", [note("1:1:0")], controllers=[{"controller": "expression", "points": shuffled}]))
    payload(write(empty, "Twin", "A", [note("1:1:0")], controllers=[{"controller": "expression", "points": sorted(shuffled)}]))
    curve = controller(empty, "Lead", EXPRESSION)
    assert curve[0] == (0, 60) and (2 * QUARTER, 110) in curve and curve[-1] == (BAR, 80)
    assert curve == controller(empty, "Twin", EXPRESSION)
    assert clip(empty, "Lead", "A")["controllers"][0]["points"] == shuffled  # read as written


def test_two_points_on_one_tick_arrive_at_the_first_and_leave_from_the_last(empty) -> None:
    structure(empty, {"name": "A", "bars": 2})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 0], ["1:3:0", 100], ["1:3:0", 20], ["2:1:0", 20]]
    payload(write(empty, "Lead", "A", [note("1:1:0")], controllers=[{"controller": "expression", "points": points}]))
    curve = controller(empty, "Lead", EXPRESSION)
    rising = [value for tick, value in curve if tick < 2 * QUARTER]
    assert rising[0] == 0 and rising == sorted(rising) and rising[-1] >= 95  # on its way to 100
    # Both are sent, in the order given, and so is a point that says the value already there.
    assert [value for tick, value in curve if tick == 2 * QUARTER] == [100, 20] and [row for row in curve if row[0] > 2 * QUARTER] == [(BAR, 20)]


def test_a_curve_with_a_point_on_a_beat_that_goes_keeps_its_points_through_rebar_and_a_rewrite(empty) -> None:
    structure(empty, {"name": "A", "bars": 3})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:4:0", 110], ["2:1:0", 80], ["3:4:240", 40]]
    payload(write(empty, "Lead", "A", [note("1:1:0")], controllers=[{"controller": "expression", "points": points}]))
    curve = controller(empty, "Lead", EXPRESSION)
    assert next(value for tick, value in reversed(curve) if tick <= 3 * QUARTER) == 110
    assert next(value for tick, value in reversed(curve) if tick <= 2 * BAR + 3 * QUARTER + 240) == 40
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    assert controller(empty, "Lead", EXPRESSION) == curve

    # The clip as read holds all four points; written again, with a note changed or not, the curve is the same.
    read = clip(empty, "Lead", "A")
    assert read["controllers"][0]["points"] == [["1:1:0", 60], ["2:1:0", 110], ["2:2:0", 80], ["4:3:240", 40]]
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [read]}))["code"] == "NO_CHANGE"
    read["notes"][0]["velocity"] = 81
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [read]}))
    assert controller(empty, "Lead", EXPRESSION) == curve


def test_a_curve_keeps_its_points_when_its_section_moves_between_other_signatures(empty) -> None:
    structure(empty, {"name": "A", "bars": 1}, {"name": "W", "bars": 2, "time_sig": "3/4"}, {"name": "S", "bars": 1, "time_sig": "6/8"})
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:3:240", 110], ["2:3:0", 80]]
    payload(write(empty, "Lead", "W", [note("1:1:0")], controllers=[{"controller": "expression", "points": points}]))
    in_w = lambda start: [(tick - start, value) for tick, value in controller(empty, "Lead", EXPRESSION)]  # noqa: E731
    curve = in_w(BAR)
    assert curve[0] == (0, 60) and next(value for tick, value in reversed(curve) if tick <= 2 * QUARTER + 240) == 110
    assert curve[-1] == (WALTZ + 2 * QUARTER, 80)

    payload(tool(empty, "set_structure", {"order": ["S", "W", "A"]}))
    assert in_w(6 * QUARTER // 2) == curve  # after the 6/8 bar now
    read = clip(empty, "Lead", "W")
    assert read["controllers"][0]["points"] == points
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [read]}))["code"] == "NO_CHANGE"
