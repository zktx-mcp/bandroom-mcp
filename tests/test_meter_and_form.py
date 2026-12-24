"""Time signatures that belong to sections, and the form as it is played: occurrences and their settings, signature
edits that would lose something (delete or rebar), and curve points in any order. Driven through the tools; the MIDI
file is read with mido, and every expected tick is counted here at 480 ticks per quarter note."""

from __future__ import annotations

import io
import json

import mido
import pytest

from bandroom.core.tracks import set_track
from bandroom.workspace import read_json, write_json

from .conftest import error, payload, registered_tools, serving, studio_midi, studio_song, tool
from .midi_view import song_bytes

QUARTER = 480
BAR = 4 * QUARTER  # a 4/4 bar
WALTZ = 3 * QUARTER  # a 3/4 bar
EXPRESSION, SUSTAIN = 11, 64
SECOND_AGENT, SECOND_TOKEN = "ai.second", "player-token"


def microseconds(bpm: float) -> int:
    """A tempo as a set-tempo event holds it: microseconds per quarter note."""
    return round(60_000_000 / bpm)


# --- writing ---------------------------------------------------------------------------------------------------------


def new(*sections: str) -> list[dict]:
    """Order rows that each insert a new occurrence."""
    return [{"section": section, "id": None} for section in sections]


def occurrences(session) -> list[dict]:
    return payload(tool(session, "get_state"))["occurrences"]


def ids(session) -> list[str]:
    return [row["id"] for row in occurrences(session)]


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


def test_thirty_one_tools_with_tempo_written_where_it_belongs(empty) -> None:
    tools = {t["name"]: set(t["inputSchema"]["properties"]) for t in registered_tools(empty)}
    assert sorted(tools) == sorted([
        "join", "get_state", "get_selection", "get_guide", "get_sounds", "get_voices", "get_history", "get_tags", "export_midi", "export_wav", "listen",
        "sing", "set_structure", "set_song_info", "set_effects", "create_track", "set_track", "delete_track", "write_clips", "write_lyrics",
        "create_tag", "set_tag", "delete_tag", "restore_tag", "write_memo", "delete_memo", "restore_memo", "get_backups", "backup", "restore", "new_draft",
    ])  # fmt: skip
    assert (tools["listen"], tools["sing"], tools["export_wav"]) == ({"bars"}, {"track"}, set())
    assert {"kind", "voice", "vocoder", "lexicons"} <= tools["create_track"] and tools["write_lyrics"] == {"track", "text", "language", "marks", "fit"}
    assert tools["set_structure"] == {"sections", "occurrences", "occurrence_settings", "time_sig_resolution"}
    assert tools["set_song_info"] == {
        "title", "bpm", "key", "time_sig", "copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts",
        "system_exclusive", "sequencer_specific", "unset",
    }  # fmt: skip


UNKNOWN_NAMES = {
    "chords outside a section row": lambda a: ("set_structure", {"chords": {"A": "C | G"}}),
    "tempo map outside an occurrence settings row": lambda a: ("set_structure", {"tempo_map": [{"bar": 2, "bpm": 80}]}),
    "time signature changes on the song": lambda a: ("set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "3/4"}]}),
    "key changes on the song": lambda a: ("set_song_info", {"key_changes": [{"bar": 3, "key": "D"}]}),
    "a section row": lambda a: ("set_structure", {"sections": [{"name": "A", "tempo": 90}]}),
    "an order row": lambda a: ("set_structure", {"occurrences": [{"section": "A", "id": a, "repeat": 2}]}),
    "a settings row": lambda a: ("set_structure", {"occurrence_settings": [{"occurrence": {"id": a}, "tempo": 90}]}),
    "a selector": lambda a: ("set_structure", {"occurrence_settings": [{"occurrence": {"last": "A", "number": 2}, "transpose": 1}]}),
    "a tempo entry, before its value is looked at": lambda a: ("set_structure", {"occurrence_settings": [{"occurrence": {"id": a}, "tempo_map": [{"bar": 1, "bpm": 0, "curve": "ease"}]}]}),
    "a key entry, before its value is looked at": lambda a: ("set_structure", {"occurrence_settings": [{"occurrence": {"id": a}, "key_changes": [{"bar": 1, "key": "H", "mode": "minor"}]}]}),
    "a signature change": lambda a: ("set_structure", {"sections": [{"name": "A", "time_sig_changes": [{"bar": 2, "time_sig": "3/4", "beat": 1}]}]}),
    "a repeat": lambda a: ("set_structure", {"occurrence_settings": [{"occurrence": {"id": a}, "repeat_bars": {"from_bar": 1, "to_bar": 2, "count": 2, "times": 2}}]}),
    "appended bars": lambda a: ("set_structure", {"occurrence_settings": [{"occurrence": {"id": a}, "appended_bars": {"bars": 1, "chords": "C"}}]}),
    "a resolution": lambda a: ("set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar", "keep": True}]}),
}


@pytest.mark.parametrize("case", UNKNOWN_NAMES)
def test_a_name_no_input_has_is_refused_wherever_it_is(empty, case) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new("A")}))
    revision = empty["store"].latest_revision()
    name, args = UNKNOWN_NAMES[case](ids(empty)[0])
    assert error(tool(empty, name, args))["code"] == "UNKNOWN_ARGUMENT"
    assert empty["store"].latest_revision() == revision


# --- sections own their time signatures --------------------------------------------------------------------------------


def test_a_section_carries_its_time_signature_wherever_it_plays(empty) -> None:
    made = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "W", "bars": 2, "time_sig": "3/4"}], "occurrences": new("A", "W", "A", "W")}))
    assert made["bar_count"] == 8 and rows(made["occurrences"]) == [("A", 1, 2), ("W", 3, 2), ("A", 5, 2), ("W", 7, 2)]
    assert made["occurrences"] == occurrences(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "W", [note("2:3:0")]))
    assert error(write(empty, "Lead", "W", [note("1:4:0")]))["code"] == "BAD_POSITION"  # a 3/4 bar has three beats
    starts = [0, 2 * BAR, 2 * BAR + 2 * WALTZ, 4 * BAR + 2 * WALTZ]
    assert time_sigs(midi(empty)) == [(starts[0], 4, 4), (starts[1], 3, 4), (starts[2], 4, 4), (starts[3], 3, 4)]
    assert note_ons(empty, "Lead") == [(starts[1] + WALTZ + 2 * QUARTER, 60), (starts[3] + WALTZ + 2 * QUARTER, 60)]
    assert (section(empty, "W")["time_sig"], section(empty, "A")["time_sig"]) == ("3/4", "4/4")

    # Moved to the front, the waltz is still a waltz, and the song now opens in 3/4.
    a, w = ids(empty)[:2]
    moved = payload(tool(empty, "set_structure", {"occurrences": [{"section": "W", "id": w}, {"section": "A", "id": a}]}))
    assert rows(moved["occurrences"]) == [("W", 1, 2), ("A", 3, 2)] and [row["id"] for row in moved["occurrences"]] == [w, a]
    assert time_sigs(midi(empty)) == [(0, 3, 4), (2 * WALTZ, 4, 4)]
    assert note_ons(empty, "Lead") == [(WALTZ + 2 * QUARTER, 60)]
    assert payload(tool(empty, "get_state"))["time_sig"] == "3/4"


def test_the_songs_time_signature_is_what_a_new_section_starts_with(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new("A")}))
    told = payload(tool(empty, "set_song_info", {"time_sig": "3/4"}))
    # The music already written keeps its bars: the song still opens in 4/4, and 3/4 is the stored starting value.
    assert told["time_sig"] == "4/4" and told["starting_values"] == {"time_sig": "3/4", "bpm": 96, "key": "Am"} and told["bar_count"] == 2
    assert time_sigs(midi(empty)) == [(0, 4, 4)]
    a = ids(empty)[0]
    sections = [{"name": "B", "bars": 1}, {"name": "A2", "copy_of": "A"}, {"name": "C", "bars": 1, "time_sig": "6/8"}]
    made = payload(tool(empty, "set_structure", {"sections": sections, "occurrences": [{"section": "A", "id": a}, *new("B", "A2", "C")]}))
    assert rows(made["occurrences"]) == [("A", 1, 2), ("B", 3, 1), ("A2", 4, 2), ("C", 6, 1)]
    assert [section(empty, name)["time_sig"] for name in ("A", "B", "A2", "C")] == ["4/4", "3/4", "4/4", "6/8"]
    assert time_sigs(midi(empty)) == [(0, 4, 4), (2 * BAR, 3, 4), (2 * BAR + WALTZ, 4, 4), (4 * BAR + WALTZ, 6, 8)]


def test_a_signature_change_inside_a_section_repeats_with_the_section(empty) -> None:
    changes = [{"bar": 4, "time_sig": "2/4"}, {"bar": 3, "time_sig": "6/8"}]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4, "time_sig_changes": changes}], "occurrences": new("A", "A")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("3:4:0"), note("4:2:0", "D4")]))  # the fourth eighth of the 6/8 bar; the second quarter of the 2/4 bar
    six_eight, two_four = 6 * QUARTER // 2, 2 * QUARTER
    third, fourth, length = 2 * BAR, 2 * BAR + six_eight, 2 * BAR + six_eight + two_four
    assert time_sigs(midi(empty)) == [(0, 4, 4), (third, 6, 8), (fourth, 2, 4), (length, 4, 4), (length + third, 6, 8), (length + fourth, 2, 4)]
    once = [(third + 3 * QUARTER // 2, 60), (fourth + QUARTER, 62)]
    assert note_ons(empty, "Lead") == once + [(tick + length, pitch) for tick, pitch in once]
    assert section(empty, "A")["time_sig_changes"] == [{"bar": 3, "time_sig": "6/8"}, {"bar": 4, "time_sig": "2/4"}]

    # Without its changes the section is four 4/4 bars; nothing sat on a beat that is gone, so the notes keep their positions.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "unset": ["time_sig_changes"]}]}))
    assert time_sigs(midi(empty)) == [(0, 4, 4), (4 * BAR, 4, 4)]
    once = [(2 * BAR + 3 * QUARTER, 60), (3 * BAR + QUARTER, 62)]
    assert note_ons(empty, "Lead") == once + [(tick + 4 * BAR, pitch) for tick, pitch in once]
    assert section(empty, "A")["time_sig_changes"] == [] and positions(empty, "Lead", "A") == ["3:4:0", "4:2:0"]


# --- occurrences and their settings ------------------------------------------------------------------------------------


def test_an_occurrence_keeps_its_id_when_the_order_changes(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new("A", "B", "A")}))
    a1, b1, a2 = ids(empty)
    assert len({a1, b1, a2}) == 3
    order = [{"section": "B", "id": b1}, {"section": "A", "id": a1}, {"section": "A", "id": a2}, {"section": "B", "id": None}]
    moved = payload(tool(empty, "set_structure", {"occurrences": order}))
    assert rows(moved["occurrences"]) == [("B", 1, 1), ("A", 2, 2), ("A", 4, 2), ("B", 6, 1)] and moved["bar_count"] == 6
    assert [row["id"] for row in moved["occurrences"]][:3] == [b1, a1, a2] and moved["occurrences"][3]["id"] not in (a1, b1, a2)
    # The order goes back as it is read, start bars and lengths included.
    assert error(tool(empty, "set_structure", {"occurrences": occurrences(empty)}))["code"] == "NO_CHANGE"


REFUSED = {
    "an empty order": (lambda a, b: {"occurrences": []}, "BAD_PAYLOAD"),
    "an id nothing has": (lambda a, b: {"occurrences": [{"section": "A", "id": "nothing"}]}, "BAD_SECTION"),
    "an id of another section": (lambda a, b: {"occurrences": [{"section": "B", "id": a}]}, "BAD_SECTION"),
    "one section edited twice": (lambda a, b: {"sections": [{"name": "A", "bpm": 100}, {"name": "A", "key": "C"}]}, "BAD_PAYLOAD"),
    "one occurrence set twice": (lambda a, b: {"occurrence_settings": [{"occurrence": {"id": a}, "transpose": 1}, {"occurrence": {"id": a}, "transpose": 2}]}, "BAD_PAYLOAD"),
    "a field set and unset": (lambda a, b: {"sections": [{"name": "A", "bpm": 100, "unset": ["bpm"]}]}, "BAD_PAYLOAD"),
    "a tempo no MIDI file holds": (lambda a, b: {"occurrence_settings": [{"occurrence": {"id": a}, "tempo_map": [{"bar": 1, "bpm": 0}]}]}, "BAD_TEMPO"),
    "a tempo on a bar the section does not have": (lambda a, b: {"occurrence_settings": [{"occurrence": {"id": a}, "tempo_map": [{"bar": 9, "bpm": 80}]}]}, "BAD_TEMPO"),
    "two tempos at one position": (lambda a, b: {"occurrence_settings": [{"occurrence": {"id": a}, "tempo_map": [{"bar": 2, "bpm": 80}, {"bar": 2, "beat": 1, "tick": 0, "pass": 1, "bpm": 90}]}]}, "BAD_TEMPO"),
    "a key that is no key": (lambda a, b: {"occurrence_settings": [{"occurrence": {"id": a}, "key_changes": [{"bar": 1, "key": "H"}]}]}, "BAD_KEY"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_wrong_structure_input_is_refused_and_nothing_is_recorded(empty, case) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new("A", "B")}))
    revision = empty["store"].latest_revision()
    args, code = REFUSED[case]
    assert error(tool(empty, "set_structure", args(*ids(empty))))["code"] == code
    assert empty["store"].latest_revision() == revision


def test_an_occurrence_id_that_is_not_text_is_refused_where_it_is_given(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new("A", "B")}))
    revision = empty["store"].latest_revision()
    a, _ = ids(empty)
    for id_ in (["x"], {"id": "x"}, 1):  # a list and an object cannot even be looked up
        failed = error(tool(empty, "set_structure", {"occurrences": [{"section": "A", "id": a}, {"section": "B", "id": id_}]}))
        assert (failed["code"], failed["where"]) == ("BAD_SECTION", "occurrences[1].id"), id_
    assert empty["store"].latest_revision() == revision


def test_a_setting_on_the_last_occurrence_follows_it_and_one_on_an_id_stays(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "bars": 1}, {"name": "C", "bars": 1}], "occurrences": new("V", "C", "V", "C")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "V", [note("1:1:0", 55)]))
    payload(write(empty, "Lead", "C", [note("1:1:0", 60)]))
    v1, c1, v2, c2 = ids(empty)
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "C"}, "transpose": 2}]}))
    assert note_ons(empty, "Lead") == [(0, 55), (BAR, 60), (2 * BAR, 55), (3 * BAR, 62)]

    # One more chorus: the lift moves to it.
    order = [{"section": "V", "id": v1}, {"section": "C", "id": c1}, {"section": "V", "id": v2}, {"section": "C", "id": c2}, {"section": "C", "id": None}]
    payload(tool(empty, "set_structure", {"occurrences": order}))
    assert note_ons(empty, "Lead") == [(0, 55), (BAR, 60), (2 * BAR, 55), (3 * BAR, 60), (4 * BAR, 62)]
    c3 = ids(empty)[4]

    # A setting on the first chorus by id goes where that chorus goes.
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"id": c1}, "transpose": 5}]}))
    order = [{"section": "C", "id": c1}, {"section": "V", "id": v1}, {"section": "V", "id": v2}, {"section": "C", "id": c2}, {"section": "C", "id": c3}]
    payload(tool(empty, "set_structure", {"occurrences": order}))
    assert note_ons(empty, "Lead") == [(0, 65), (BAR, 55), (2 * BAR, 55), (3 * BAR, 60), (4 * BAR, 62)]
    settings = sorted(section(empty, "C")["occurrence_settings"], key=json.dumps)
    assert settings == sorted([{"occurrence": {"last": "C"}, "transpose": 2}, {"occurrence": {"id": c1}, "transpose": 5}], key=json.dumps)

    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "C"}, "unset": ["transpose"]}]}))
    assert note_ons(empty, "Lead") == [(0, 65), (BAR, 55), (2 * BAR, 55), (3 * BAR, 60), (4 * BAR, 60)]


def test_a_lift_raises_the_notes_and_the_key_and_leaves_the_drums(empty) -> None:
    payload(tool(empty, "set_song_info", {"key": "C"}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "bars": 1}, {"name": "C", "bars": 1}], "occurrences": new("V", "C", "C")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "create_track", {"track": "Drums", "instrument": "drums"}))
    payload(write(empty, "Lead", "C", [note("1:1:0", 60), note("1:2:0", 127)]))
    payload(write(empty, "Drums", "C", [note("1:1:0", 36, "8n")]))
    last = ids(empty)[2]
    lifted = payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"id": last}, "transpose": 1, "key_changes": [{"bar": 1, "beat": 3, "key": "G"}]}]}))
    # The top MIDI note has nowhere to go a semitone up: it is kept and left out of that occurrence.
    assert note_ons(empty, "Lead") == [(BAR, 60), (BAR + QUARTER, 127), (2 * BAR, 61)]
    assert f"Lead@C ({last}): notes[1]" in lifted["not_played"]
    assert note_ons(empty, "Drums") == [(BAR, 36), (2 * BAR, 36)]
    # C major a semitone up is D-flat major (five flats, not seven sharps); the G major written inside it becomes A-flat.
    assert keys(midi(empty)) == [(0, "C"), (BAR, "C"), (2 * BAR, "Db"), (2 * BAR + 2 * QUARTER, "Ab")]

    # Six semitones up, F-sharp and G-flat major both have six accidentals: sharps, since C major leans neither way.
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"id": last}, "transpose": 6}]}))
    assert note_ons(empty, "Lead")[-1] == (2 * BAR, 66)
    assert keys(midi(empty))[2:] == [(2 * BAR, "F#"), (2 * BAR + 2 * QUARTER, "Db")]


def test_bars_repeated_in_one_occurrence_play_again_with_their_signatures(empty) -> None:
    sections = [{"name": "E", "bars": 4, "time_sig_changes": [{"bar": 4, "time_sig": "3/4"}]}, {"name": "O", "bars": 1}]
    payload(tool(empty, "set_structure", {"sections": sections, "occurrences": new("E", "O")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "E", [note("1:1:0", 60), note("2:1:0", 62), note("3:1:0", 64), note("4:1:0", 65)]))
    payload(write(empty, "Lead", "O", [note("1:1:0", 72)]))
    ending = {"occurrence": {"id": ids(empty)[0]}, "repeat_bars": {"from_bar": 3, "to_bar": 4, "count": 2}, "tempo_map": [{"bar": 3, "pass": 2, "bpm": 60}]}
    made = payload(tool(empty, "set_structure", {"occurrence_settings": [ending]}))
    # Bars 1 2 3 4 3 4 of E, the fourth in 3/4 each time, then O.
    assert made["bar_count"] == 7 and rows(made["occurrences"]) == [("E", 1, 6), ("O", 7, 1)]
    again, outro = 3 * BAR + WALTZ, 4 * BAR + 2 * WALTZ
    assert note_ons(empty, "Lead") == [(0, 60), (BAR, 62), (2 * BAR, 64), (3 * BAR, 65), (again, 64), (again + BAR, 65), (outro, 72)]
    assert time_sigs(midi(empty)) == [(0, 4, 4), (3 * BAR, 3, 4), (again, 4, 4), (again + BAR, 3, 4), (outro, 4, 4)]
    # The tempo change sits on the second time through bar 3; the next occurrence starts from the song's tempo again.
    assert tempos(midi(empty)) == [(0, microseconds(96)), (again, microseconds(60)), (outro, microseconds(96))]


def test_bars_appended_to_one_occurrence_and_a_ritardando_into_them(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "bars": 2}, {"name": "O", "bars": 1}], "occurrences": new("V", "O")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "V", [note("1:1:0", 60)]))
    payload(write(empty, "Lead", "O", [note("1:1:0", 72)]))
    slowing = [{"appended_bar": 1, "bpm": 100}, {"appended_bar": 2, "bpm": 50, "ramp": True}]  # arriving where the one appended bar ends
    made = payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "V"}, "appended_bars": {"bars": 1}, "tempo_map": slowing}]}))
    assert made["bar_count"] == 4 and rows(made["occurrences"]) == [("V", 1, 3), ("O", 4, 1)]
    assert note_ons(empty, "Lead") == [(0, 60), (3 * BAR, 72)]  # nothing starts in the appended bar

    changes = tempos(midi(empty))
    assert changes[:2] == [(0, microseconds(96)), (2 * BAR, microseconds(100))]
    stepped = [(tick, 60_000_000 / tempo) for tick, tempo in changes if 2 * BAR < tick < 3 * BAR]
    assert [tick for tick, _ in stepped] == [2 * BAR + 120 * step for step in range(1, 16)]  # a step every 120 ticks
    assert [bpm for _, bpm in stepped] == pytest.approx([100 - 50 * step / 16 for step in range(1, 16)], abs=0.01)
    arriving = [tempo for tick, tempo in changes if tick == 3 * BAR]
    assert arriving in ([microseconds(50), microseconds(96)], [microseconds(96)])  # the ramp arrives, then O starts from the song's tempo

    # The appended bar took the section's signature when written; what is read goes back as it is.
    read = section(empty, "V")["occurrence_settings"]
    assert read == [{"occurrence": {"last": "V"}, "appended_bars": {"bars": 1, "time_sig": "4/4"}, "tempo_map": slowing}]
    assert error(tool(empty, "set_structure", {"occurrences": occurrences(empty), "occurrence_settings": read}))["code"] == "NO_CHANGE"

    # It keeps that signature when the section's own changes, so what follows still enters a 4/4 bar later.
    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "time_sig": "3/4"}]}))
    assert time_sigs(midi(empty)) == [(0, 3, 4), (2 * WALTZ, 4, 4), (2 * WALTZ + BAR, 4, 4)]
    assert note_ons(empty, "Lead") == [(0, 60), (2 * WALTZ + BAR, 72)]
    assert section(empty, "V")["occurrence_settings"][0]["appended_bars"] == {"bars": 1, "time_sig": "4/4"}


def test_tempo_and_key_are_written_as_the_form_plays(empty) -> None:
    """The song's values, a section's own, and marks on one occurrence: every occurrence starts from its section's
    values, or the song's, and the file says so at each start."""
    sections = [{"name": "V", "bars": 2}, {"name": "C", "bars": 2, "bpm": 120, "key": "C"}, {"name": "O", "bars": 1}]
    payload(tool(empty, "set_structure", {"sections": sections, "occurrences": new("V", "C", "V", "C", "O")}))
    marks = {"occurrence": {"last": "C"}, "tempo_map": [{"bar": 2, "bpm": 100}, {"bar": 3, "bpm": 50, "ramp": True}], "key_changes": [{"bar": 2, "key": "D"}]}
    payload(tool(empty, "set_structure", {"occurrence_settings": [marks]}))
    starts = [0, 2 * BAR, 4 * BAR, 6 * BAR, 8 * BAR]
    file = midi(empty)
    assert time_sigs(file) == [(start, 4, 4) for start in starts]
    assert keys(file) == [(starts[0], "Am"), (starts[1], "C"), (starts[2], "Am"), (starts[3], "C"), (7 * BAR, "D"), (starts[4], "Am")]
    changes = tempos(file)
    assert [change for change in changes if change[0] <= 7 * BAR] == [
        (starts[0], microseconds(96)), (starts[1], microseconds(120)), (starts[2], microseconds(96)), (starts[3], microseconds(120)), (7 * BAR, microseconds(100)),
    ]  # fmt: skip
    # The ritardando over the last bar of the last chorus arrives where the chorus ends.
    stepped = [(tick, 60_000_000 / tempo) for tick, tempo in changes if 7 * BAR < tick < 8 * BAR]
    assert [tick for tick, _ in stepped] == [7 * BAR + 120 * step for step in range(1, 16)]
    assert [bpm for _, bpm in stepped] == pytest.approx([100 - 50 * step / 16 for step in range(1, 16)], abs=0.01)
    assert [tempo for tick, tempo in changes if tick == 8 * BAR] in ([microseconds(50), microseconds(96)], [microseconds(96)])

    chorus = section(empty, "C")
    assert (chorus["bpm"], chorus["key"]) == (120, "C") and chorus["occurrence_settings"] == [marks]
    # Without its own tempo the chorus starts from the song's.
    payload(tool(empty, "set_structure", {"sections": [{"name": "C", "unset": ["bpm"]}]}))
    assert tempos(midi(empty))[:2] == [(0, microseconds(96)), (2 * BAR, microseconds(96))] and "bpm" not in section(empty, "C")


def test_the_heading_is_how_the_song_opens_and_the_starting_values_are_what_is_stored(empty) -> None:
    told = payload(tool(empty, "set_song_info", {"bpm": 90, "key": "D"}))  # before any structure: the song's own values
    assert (told["bpm"], told["key"], told["time_sig"]) == (90, "D", "4/4") and told["starting_values"] == {"time_sig": "4/4", "bpm": 90, "key": "D"}
    assert {"revision", "title", "bar_count", "seconds"} <= set(told) and not {"time_sig_changes", "key_changes"} & set(told)
    assert error(tool(empty, "set_song_info", {"bpm": 0}))["code"] == "BAD_TEMPO"
    payload(tool(empty, "set_structure", {"sections": [{"name": "V", "bars": 1}], "occurrences": new("V")}))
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


def test_the_song_reads_as_occurrences_and_a_section_with_its_settings(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | G"}, {"name": "B", "bars": 1}], "occurrences": new("A", "B", "A")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "B", [note("1:1:0")]))
    summary = payload(tool(empty, "get_state"))
    listed = summary["occurrences"]
    assert all(set(row) == {"id", "section", "start_bar", "bars"} for row in listed) and len({row["id"] for row in listed}) == 3
    assert rows(listed) == [("A", 1, 2), ("B", 3, 1), ("A", 4, 2)]
    assert not {"sections", "time_sig_changes", "key_changes", "tempo_map"} & set(summary)
    assert payload(tool(empty, "join"))["song"]["occurrences"] == listed

    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert sorted(song["sections"]) == ["A", "B"] and song["chords"] == {"A": "C | G"}
    assert song["starting_values"] == {"time_sig": "4/4", "bpm": 96, "key": "Am"}
    assert not {"time_sig_changes", "key_changes", "tempo_map"} & set(song)

    a = section(empty, "A")
    assert {"section", "bars", "time_sig", "time_sig_changes", "chords", "clips", "occurrences", "occurrence_settings"} <= set(a) and "start_bars" not in a
    assert (a["section"], a["bars"], a["time_sig"], a["time_sig_changes"], a["chords"], a["clips"]) == ("A", 2, "4/4", [], "C | G", {})
    assert a["occurrences"] == [listed[0], listed[2]] and a["occurrence_settings"] == []

    # A section left out of the order is still read.
    payload(tool(empty, "set_structure", {"occurrences": [{"section": "A", "id": listed[0]["id"]}, {"section": "A", "id": listed[2]["id"]}]}))
    b = section(empty, "B")
    assert (b["bars"], b["clips"], b["occurrences"]) == (1, {}, [])


@pytest.mark.usefixtures("engine_not_run")  # the occurrences and the playback's file are what is written
def test_the_studio_gets_the_occurrences_as_played(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "W", "bars": 1, "time_sig": "3/4"}], "occurrences": new("A", "W")}))
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "repeat_bars": {"from_bar": 2, "to_bar": 2, "count": 2}}]}))
    with serving(empty["ws"], empty["store"]) as server:
        song = studio_song(server)
        playback = in_time(mido.MidiFile(file=io.BytesIO(studio_midi(server))))
    assert [(row["section"], row["start_bar"], row["bars"], row["start_tick"], row["ticks"]) for row in song["occurrences"]] == [("A", 1, 3, 0, 3 * BAR), ("W", 4, 1, 3 * BAR, WALTZ)]
    assert not {"sections", "tempo_map"} & set(song)
    assert time_sigs(playback) == time_sigs(midi(empty)) == [(0, 4, 4), (3 * BAR, 3, 4)]


# --- a signature edit that would lose something -------------------------------------------------------------------------


def losing_song(session) -> None:
    """Two A's of two 4/4 bars with something on beat 4 of bar 2 in every kind of place: a note, a curve point, a timed
    chord, a tempo change on the last A, and a marker of the song's."""
    payload(tool(session, "set_structure", {"sections": [{"name": "A", "bars": 2, "chords": "C | Dm7:3 G7:1"}], "occurrences": new("A", "A")}))
    payload(tool(session, "set_structure", {"occurrence_settings": [{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 2, "beat": 4, "bpm": 80}]}]}))
    payload(tool(session, "set_song_info", {"markers": [{"bar": 2, "beat": 4, "text": "hit"}]}))
    payload(tool(session, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:4:0", 110], ["2:1:0", 80]]
    payload(write(session, "Lead", "A", [note("1:1:0", 60), note("2:4:0", 64)], controllers=[{"controller": "expression", "points": points}]))


def test_a_signature_that_takes_beats_away_asks_first_and_changes_nothing(empty) -> None:
    losing_song(empty)
    revision, file = empty["store"].latest_revision(), song_bytes(empty)
    asked = error(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}]}))
    assert asked["code"] == "TIME_SIG_RESOLUTION_REQUIRED" and asked["hint"]
    assert [(found["section"], found["choices"]) for found in asked["affected"]] == [("A", ["delete", "rebar"])]
    listed = " | ".join(asked["affected"][0]["items"])
    # The note with where it is written, the curve point, the chord, the last A's tempo change and the marker.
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
    assert rows(done["occurrences"]) == [("A", 1, 2), ("A", 3, 2)]
    file = midi(empty)
    assert time_sigs(file) == [(0, 3, 4), (2 * WALTZ, 3, 4)]
    assert note_ons(empty, "Lead") == [(0, 60), (2 * WALTZ, 60)] and positions(empty, "Lead", "A") == ["1:1:0"]
    assert microseconds(80) not in [tempo for _, tempo in tempos(file)] and not [m for _, m in file[0] if m.type == "marker" and m.text == "hit"]
    assert "G7" not in section(empty, "A")["chords"] and not payload(tool(empty, "get_state", {"detail": "song"})).get("markers")
    # The curve's two other points stay where they are written and join: 60 at the start to 80 at bar 2.
    assert clip(empty, "Lead", "A")["controllers"] == [{"controller": "expression", "points": [["1:1:0", 60], ["2:1:0", 80]]}]
    first = [(tick, value) for tick, value in controller(empty, "Lead", EXPRESSION) if tick < 2 * WALTZ]
    assert first[0] == (0, 60) and next(value for tick, value in reversed(first) if tick <= WALTZ) == 80
    assert [value for _, value in first] == sorted(value for _, value in first)


def test_rebar_redraws_the_barlines_and_the_song_sounds_the_same(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3, "chords": "C | G | Am"}], "occurrences": new("A", "A")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:4:0", 110], ["2:1:0", 80]]
    payload(write(empty, "Lead", "A", [note("1:1:0", 60), note("2:4:0", 64), note("3:4:240", 67, "8n")], controllers=[{"controller": "expression", "points": points}]))
    payload(tool(empty, "create_tag", {"tag": "turn", "text": "the second bar", "tracks": ["Lead"], "from_bar": 2, "to_bar": 2}))
    before = sound(empty)
    done = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))

    # Three 4/4 bars are four 3/4 bars; every note and point sounds at the tick it did.
    assert done["bar_count"] == 8 and rows(done["occurrences"]) == [("A", 1, 4), ("A", 5, 4)] and "deleted" not in done
    assert time_sigs(midi(empty)) == [(0, 3, 4), (3 * BAR, 3, 4)] and sound(empty) == before
    a = section(empty, "A")
    assert (a["bars"], a["time_sig"], a["time_sig_changes"]) == (4, "3/4", [])
    # Ticks 0, 3360 and 5520 of the section, and the points' 0, 1440 and 1920, in 3/4 bars of 1440.
    assert positions(empty, "Lead", "A") == ["1:1:0", "3:2:0", "4:3:240"]
    assert clip(empty, "Lead", "A")["controllers"][0]["points"] == [["1:1:0", 60], ["2:1:0", 110], ["2:2:0", 80]]
    # Each chord keeps its four quarter notes, split where a new barline falls.
    assert a["chords"] == "C | C:1 G:2 | G:2 Am:1 | Am"
    # The tag stays on song bar 2, which is other music now.
    assert done["warnings"] == ["Review tag turn after rebar."]


def test_rebar_ends_the_section_where_it_ended_with_a_shorter_last_bar(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new("A", "B")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("2:4:0", 64)]))
    payload(write(empty, "Lead", "B", [note("1:1:0", 72)]))
    done = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    # Eight quarter notes are two 3/4 bars and one of 2/4, so B still enters at the same tick.
    assert rows(done["occurrences"]) == [("A", 1, 3), ("B", 4, 1)]
    assert time_sigs(midi(empty)) == [(0, 3, 4), (2 * WALTZ, 2, 4), (2 * BAR, 4, 4)]
    assert section(empty, "A")["time_sig_changes"] == [{"bar": 3, "time_sig": "2/4"}, {"bar": 4, "time_sig": "3/4"}]
    assert note_ons(empty, "Lead") == [(BAR + 3 * QUARTER, 64), (2 * BAR, 72)] and positions(empty, "Lead", "A") == ["3:2:0"]


def test_with_nothing_lost_an_edit_keeps_positions_and_rebar_keeps_time(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "time_sig": "3/4"}], "occurrences": new("A")}))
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
    "a choice that is neither": lambda order: {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "hide"}]},
    "two choices for one section": lambda order: {"sections": [{"name": "A", "time_sig": "3/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}, {"section": "A", "choice": "delete"}]},
    "a choice for a section whose signature is not edited": lambda order: {"sections": [{"name": "B", "bpm": 100}], "time_sig_resolution": [{"section": "A", "choice": "delete"}]},
    "rebar with another edit of the section": lambda order: {"sections": [{"name": "A", "time_sig": "3/4", "chords": "C"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]},
    "rebar with the order": lambda order: {"sections": [{"name": "A", "time_sig": "3/4"}], "occurrences": order, "time_sig_resolution": [{"section": "A", "choice": "rebar"}]},
    "delete naming a section that loses nothing": lambda order: {"sections": [{"name": "A", "time_sig": "3/4"}, {"name": "B", "time_sig": "3/4"}],
                                                                 "time_sig_resolution": [{"section": "A", "choice": "delete"}, {"section": "B", "choice": "delete"}]},
    "rebar leaving out an edited section": lambda order: {"sections": [{"name": "A", "time_sig": "3/4"}, {"name": "B", "time_sig": "3/4"}],
                                                          "time_sig_resolution": [{"section": "A", "choice": "rebar"}]},
}


@pytest.mark.parametrize("case", WRONG_RESOLUTIONS)
def test_a_wrong_or_mixed_resolution_is_refused(empty, case) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "occurrences": new("A", "B")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(write(empty, "Lead", "A", [note("2:4:0")]))
    revision = empty["store"].latest_revision()
    assert error(tool(empty, "set_structure", WRONG_RESOLUTIONS[case](occurrences(empty))))["code"] == "BAD_TIME_SIG"
    assert empty["store"].latest_revision() == revision


@pytest.mark.parametrize("choice", ["rebar", "delete"])
def test_each_choice_names_its_own_sections_and_a_retry_built_from_the_offer_runs(empty, choice) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "occurrences": new("A", "B")}))
    payload(tool(empty, "set_song_info", {"markers": [{"bar": 1, "beat": 4, "text": "four"}]}))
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
    payload(tool(empty, "set_structure", {"sections": [{"name": name, "bars": 1} for name in "ABC"], "occurrences": new("A", "B", "C")}))
    payload(tool(empty, "create_track", {"track": "Locked", "instrument": "Cello"}))
    payload(tool(empty, "set_song_info", {"markers": [{"bar": 1, "beat": 4, "text": "four"}]}))
    first = offered(error(tool(empty, "set_structure", EDIT_ABC)), "delete")
    assert first == [{"section": "A", "choice": "delete"}]
    markers = [{"bar": 1, "beat": 4, "text": "four"}, {"bar": 2, "beat": 3, "text": "three"}]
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
    payload(tool(empty, "set_track", {"track": "Locked", "texts": [{"bar": 2, "beat": 3, "text": "three"}]}))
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


def test_rebar_keeps_where_the_automatic_pedal_lifts(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new("A")}))
    payload(tool(empty, "create_track", {"track": "Piano", "instrument": "Acoustic Grand Piano"}))
    payload(write(empty, "Piano", "A", [note("1:1:0", 60, "1n"), note("2:1:0", 64, "1n")]))
    lifts = lambda: [tick for tick, value in controller(empty, "Piano", SUSTAIN) if value == 0]  # noqa: E731
    before = controller(empty, "Piano", SUSTAIN)
    assert lifts() == [0, BAR, 2 * BAR]  # no chords: the pedal lifts at each bar, and for good at the end
    assert "pedal_lifts" not in section(empty, "A")

    done = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "2/4"}], "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    # Four 2/4 bars over the same time: the pedal still lifts where it did, not at the new barlines.
    assert rows(done["occurrences"]) == [("A", 1, 4)] and time_sigs(midi(empty)) == [(0, 2, 4)]
    assert controller(empty, "Piano", SUSTAIN) == before
    assert section(empty, "A")["pedal_lifts"] == {"lift_ticks": [0, BAR], "end_tick": 2 * BAR}

    # Taken away, the pedal follows the bars the section has now.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "unset": ["pedal_lifts"]}]}))
    assert lifts() == [0, BAR // 2, BAR, 3 * BAR // 2, 2 * BAR] and "pedal_lifts" not in section(empty, "A")


def test_rebar_readdresses_tracks_the_caller_may_not_write_and_delete_does_not(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}], "occurrences": new("A")}))
    for track, instrument in (("Mine", "Flute"), ("Theirs", "Violin"), ("Locked", "Cello")):
        payload(tool(empty, "create_track", {"track": track, "instrument": instrument}))
        payload(write(empty, track, "A", [note("1:1:0", 60), note("2:4:0", 64)]))
    # A second agent joins and is given one track; the person locks another.
    store, config = empty["store"], read_json(empty["ws"].config_path)
    store.append("human", "library_added", {"item_id": SECOND_AGENT, "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    config["agents"][SECOND_AGENT] = {"token": SECOND_TOKEN}
    write_json(empty["ws"].config_path, config)
    set_track(store, "human", "Theirs", owner=SECOND_AGENT)
    set_track(store, "human", "Locked", owner="human")
    payload(tool(empty, "get_state", token=SECOND_TOKEN))  # the second agent has seen the song as it is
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
    told = payload(tool(empty, "get_state", token=SECOND_TOKEN))["changes_by_others"]["changes"]
    assert {"revision": done["revision"], "author": "ai.main", "type": "structure_set"}.items() <= told[-1].items()
    assert error(write(empty, "Locked", "A", [note("1:1:0", 62)]))["code"] == "NOT_OWNER"  # the lock still keeps its notes


def test_an_appended_time_sig_is_stored_and_one_that_loses_a_beat_asks_first(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "occurrences": new("A")}))
    last = {"last": "A"}
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": last, "appended_bars": {"bars": 1}, "tempo_map": [{"appended_bar": 1, "beat": 4, "bpm": 90}]}]}))
    edit = {"occurrence": last, "appended_bars": {"bars": 1, "time_sig": "3/4"}}
    asked = error(tool(empty, "set_structure", {"occurrence_settings": [edit]}))
    assert asked["code"] == "TIME_SIG_RESOLUTION_REQUIRED" and [found["choices"] for found in asked["affected"]] == [["delete"]]
    assert "rebar" not in asked["hint"]  # the hint offers only what the request can take
    # Resent with the list as read, the deleted mark is taken as sent back, not as a new one.
    [row] = section(empty, "A")["occurrence_settings"]
    resent = {"occurrence_settings": [{**edit, "tempo_map": row["tempo_map"]}], "time_sig_resolution": [{"section": "A", "choice": "delete"}]}
    done = payload(tool(empty, "set_structure", resent))
    assert done["deleted"] == asked["affected"][0]["items"]
    [row] = section(empty, "A")["occurrence_settings"]
    assert row == {"occurrence": last, "appended_bars": {"bars": 1, "time_sig": "3/4"}}
    assert time_sigs(midi(empty)) == [(0, 4, 4), (BAR, 3, 4)]


def test_an_ending_made_again_after_unset_keeps_its_marks_without_asking(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "occurrences": new("A")}))
    last = {"last": "A"}
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": last, "appended_bars": {"bars": 1}, "tempo_map": [{"appended_bar": 1, "beat": 4, "bpm": 90}]}]}))
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": last, "unset": ["appended_bars"]}]}))
    # With no ending before, a new one in 3/4 takes nothing away: the mark stays, with no place to play.
    made = payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": last, "appended_bars": {"bars": 1, "time_sig": "3/4"}}]}))
    assert "deleted" not in made and "tempo_map[0]" in str(made["not_played"])
    assert time_sigs(midi(empty)) == [(0, 4, 4), (BAR, 3, 4)]
    back = payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": last, "appended_bars": {"bars": 1, "time_sig": "4/4"}}]}))
    assert "tempo_map[0]" in str(back["returned"])


# --- curve points ------------------------------------------------------------------------------------------------------


def test_curve_points_are_taken_in_any_order_and_played_in_time_order(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new("A")}))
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
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "occurrences": new("A")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 0], ["1:3:0", 100], ["1:3:0", 20], ["2:1:0", 20]]
    payload(write(empty, "Lead", "A", [note("1:1:0")], controllers=[{"controller": "expression", "points": points}]))
    curve = controller(empty, "Lead", EXPRESSION)
    rising = [value for tick, value in curve if tick < 2 * QUARTER]
    assert rising[0] == 0 and rising == sorted(rising) and rising[-1] >= 95  # on its way to 100
    assert [value for tick, value in curve if tick == 2 * QUARTER][-1] == 20 and {value for tick, value in curve if tick > 2 * QUARTER} <= {20}


def test_a_curve_with_a_point_on_a_beat_that_goes_keeps_its_points_through_rebar_and_a_rewrite(empty) -> None:
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}], "occurrences": new("A")}))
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
    sections = [{"name": "A", "bars": 1}, {"name": "W", "bars": 2, "time_sig": "3/4"}, {"name": "S", "bars": 1, "time_sig": "6/8"}]
    payload(tool(empty, "set_structure", {"sections": sections, "occurrences": new("A", "W", "S")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    points = [["1:1:0", 60], ["1:3:240", 110], ["2:3:0", 80]]
    payload(write(empty, "Lead", "W", [note("1:1:0")], controllers=[{"controller": "expression", "points": points}]))
    in_w = lambda start: [(tick - start, value) for tick, value in controller(empty, "Lead", EXPRESSION) if start <= tick < start + 2 * WALTZ]  # noqa: E731
    curve = in_w(BAR)
    assert curve[0] == (0, 60) and next(value for tick, value in reversed(curve) if tick <= 2 * QUARTER + 240) == 110
    assert next(value for tick, value in reversed(curve) if tick <= WALTZ + 2 * QUARTER) == 80

    a, w, s = ids(empty)
    payload(tool(empty, "set_structure", {"occurrences": [{"section": "S", "id": s}, {"section": "W", "id": w}, {"section": "A", "id": a}]}))
    assert in_w(6 * QUARTER // 2) == curve  # after the 6/8 bar now
    read = clip(empty, "Lead", "W")
    assert read["controllers"][0]["points"] == points
    assert error(tool(empty, "write_clips", {"track": "Lead", "clips": [read]}))["code"] == "NO_CHANGE"
