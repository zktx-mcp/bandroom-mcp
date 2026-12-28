"""What a track sets on its MIDI channel beyond notes: tuning, NRPN values, key pressure, mode messages and bank LSB,
and how curves move from point to point."""

from __future__ import annotations

from bandroom.core.views import timeline
from bandroom.core.state import written_patch
from bandroom.export.smf import export_bytes
from bandroom.midi.read import read_midi

from .conftest import nothing_held
from .conftest import new_occurrences, error, payload, tool, use_soundfonts
from .midi_view import exported, track

BAR = 1920


def lead_song(empty):
    use_soundfonts(empty["ws"])  # Grand Piano and Mellow Grand Piano (bank 8) at program 0, the Brush kit at 40
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B", "A")}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    return empty


def lead(empty):
    return track(exported(empty), 1)


def test_tuning_is_read_back_and_reset_takes_it_away(empty) -> None:
    lead_song(empty)
    made = payload(tool(empty, "set_track", {"track": "Lead", "fine_tuning": 7, "coarse_tuning": -12, "modulation_depth_range": 0.5}))
    assert (made["fine_tuning"], made["coarse_tuning"], made["modulation_depth_range"]) == (7, -12, 0.5)
    state = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert {k: state[k] for k in ("fine_tuning", "coarse_tuning", "modulation_depth_range")} == {"fine_tuning": 7, "coarse_tuning": -12, "modulation_depth_range": 0.5}
    assert error(tool(empty, "set_track", {"track": "Lead", "coarse_tuning": -12}))["code"] == "NO_CHANGE"
    payload(tool(empty, "set_track", {"track": "Lead", "unset": ["fine_tuning", "coarse_tuning", "modulation_depth_range"]}))
    assert "fine_tuning" not in payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert not [m for _, m in lead(empty) if m.type == "control_change" and m.control in (100, 101)]  # nothing set, nothing sent


def test_tuning_out_of_range_is_refused(empty) -> None:
    lead_song(empty)
    for args in ({"fine_tuning": 101}, {"coarse_tuning": 1.5}, {"coarse_tuning": 64}, {"modulation_depth_range": -1}, {"modulation_depth_range": 128}):
        failed = error(tool(empty, "set_track", {"track": "Lead", **args}))
        assert failed["code"] == "BAD_TUNING" and failed["where"] == next(iter(args)), args


def test_full_fine_tuning_is_the_highest_value_midi_carries(empty) -> None:
    lead_song(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "fine_tuning": 100}))
    setup = [(m.control, m.value) for t, m in lead(empty) if t == 0 and m.type == "control_change" and m.control in (6, 38)]
    assert setup[0] == (6, 127) and setup[1] == (38, 127)


def test_a_value_in_128ths_reaches_the_highest_msb_and_lsb(empty) -> None:
    lead_song(empty)
    for depth, lsb in ((127.5, 64), (127.9921875, 127)):  # RPN 5: the semitones in the MSB, the 128ths in the LSB
        payload(tool(empty, "set_track", {"track": "Lead", "modulation_depth_range": depth}))
        setup = [(m.control, m.value) for t, m in lead(empty) if t == 0 and m.type == "control_change" and m.control in (101, 100, 6, 38)]
        assert setup[:4] == [(101, 0), (100, 5), (6, 127), (38, lsb)], depth
    # an NRPN curve's value alike; one 128th more is past what two data bytes carry (test_a_parameter_value_out_of_range...)
    payload(tool(empty, "set_track", {"track": "Lead", "unset": ["modulation_depth_range"]}))  # so the data entry below is the curve's alone
    points = [["1:1:0", 127.9921875, "step"], ["1:3:0", 127.5]]
    clip = {"section": "A", "kind": "notes", "notes": [], "parameters": [{"nrpn": [1, 32], "points": points}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    sent = [(t, m.control, m.value) for t, m in lead(empty) if t < BAR and m.type == "control_change" and m.control in (6, 38)]
    assert {(0, 6, 127), (0, 38, 127), (960, 6, 127), (960, 38, 64)} <= set(sent)


def test_a_soundfont_generator_nrpn_sends_its_lsb_before_the_msb(empty) -> None:
    lead_song(empty)
    points = [["1:1:0", 64.5, "step"], ["1:3:0", 65, "step"]]  # a whole value after a fraction: its LSB is sent again, as 0
    clips = {"section": "A", "kind": "notes", "notes": [], "parameters": [{"nrpn": [120, 8], "points": points}, {"nrpn": [120, 100], "points": [["1:2:0", 64.5]]}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clips]}))
    def entries(at):
        return [(m.control, m.value) for t, m in lead(empty) if t == at and m.type == "control_change" and m.control in (99, 98, 6, 38)]
    assert entries(0) == [(99, 120), (98, 8), (38, 64), (6, 64)]  # applied at CC6 as 64 * 128 + 64
    assert entries(960) == [(99, 120), (98, 8), (38, 0), (6, 65)]  # 65 * 128, not 65 * 128 + 64
    assert entries(480) == [(99, 120), (98, 100), (6, 64), (38, 64)]  # not a direct generator: the generic order


def test_mode_messages_sit_on_the_songs_bars(empty) -> None:
    lead_song(empty)
    done = payload(tool(empty, "set_track", {"track": "Lead", "mode_messages": [{"bar": 1, "message": "mono_on", "channels": 0}, {"bar": 3, "beat": 2, "message": "poly_on"}]}))
    assert done["mode_messages"] == [{"bar": 1, "message": "mono_on", "channels": 0}, {"bar": 3, "beat": 2, "message": "poly_on"}]
    assert [(t, m.control, m.value) for t, m in lead(empty) if m.type == "control_change" and m.control >= 120] == [(0, 126, 0), (2 * BAR + 480, 127, 0)]
    # A message whose bar leaves the song is kept but not sent.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("A", "B")}))
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["mode_messages"][1]["bar"] == 3
    assert [(t, m.control) for t, m in lead(empty) if m.type == "control_change" and m.control >= 120] == [(0, 126)]
    assert payload(tool(empty, "set_track", {"track": "Lead", "mode_messages": []}))["mode_messages"] == [{"bar": 3, "beat": 2, "message": "poly_on"}]  # kept: not on the song's bars
    assert payload(tool(empty, "set_track", {"track": "Lead", "unset": ["mode_messages"]})).get("mode_messages") is None


def test_bad_mode_messages_are_refused(empty) -> None:
    lead_song(empty)
    for messages, where in (
        ([{"bar": 1, "message": "local_control"}], "mode_messages[0].message"),
        ([{"bar": 1, "message": "poly_on", "channels": 1}], "mode_messages[0].channels"),
        ([{"bar": 1, "message": "mono_on", "channels": 17}], "mode_messages[0].channels"),
        ([{"bar": 2, "message": "poly_on"}, {"bar": 1, "message": "mono_on"}], "mode_messages[1]"),
        ([{"bar": 9, "message": "poly_on"}], "mode_messages[0].bar"),
    ):
        failed = error(tool(empty, "set_track", {"track": "Lead", "mode_messages": messages}))
        assert (failed["code"], failed["where"]) == ("BAD_MODE_MESSAGE", where), messages


def test_a_clip_reads_back_its_key_pressure_parameters_and_point_shapes(empty) -> None:
    lead_song(empty)
    clip = {
        "section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C5", "duration": "2n"}],
        "controllers": [{"controller": "expression", "points": [["1:1:0", 40, "smooth"], ["1:3:0", 100], ["1:4:0", 60]], "shape": "step"}],
        "key_pressure": [{"pitch": "C5", "points": [["1:1:0", 0], ["1:2:0", 90]]}],
        "parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 80]]}],
    }  # fmt: skip
    written = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))["written"][0]
    assert written["automation"] == ["expression", "key_pressure C5", "nrpn 1:32"]
    assert payload(tool(empty, "get_state", {"detail": "clip", "section": "A", "track": "Lead"}))["clip"] == clip
    expression = [(t, m.value) for t, m in lead(empty) if m.type == "control_change" and m.control == 11 and t < BAR]
    assert expression[0] == (0, 40) and 1 < len([t for t, _ in expression if 0 < t < 960]) and [v for t, v in expression if t <= 960][-1] == 100
    assert (1440, 60) in expression and not [t for t, _ in expression if 960 < t < 1440]  # the curve's own step from the second point on


def test_key_pressure_returns_to_rest_and_parameters_hold_across_sections(empty) -> None:
    lead_song(empty)
    clip = {"section": "A", "kind": "notes", "notes": [], "key_pressure": [{"pitch": 72, "points": [["1:1:0", 50]]}], "parameters": [{"nrpn": [1, 33], "points": [["1:1:0", 90]]}]}
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    events = lead(empty)
    assert [(t, m.value) for t, m in events if m.type == "polytouch"] == [(0, 50), (BAR, 0), (2 * BAR, 50)]  # B starts at rest
    data = [t for t, m in events if m.type == "control_change" and m.control == 6]
    assert data == [0, 2 * BAR]  # set where A plays; B keeps it: a parameter's resting value is the synthesizer's


def test_bad_curves_are_refused(empty) -> None:
    lead_song(empty)
    for clip, where in (
        ({"parameters": [{"nrpn": [127, 127], "points": [["1:1:0", 1]]}]}, "Lead@A.parameters[0].nrpn"),
        ({"parameters": [{"nrpn": [1, 128], "points": [["1:1:0", 1]]}]}, "Lead@A.parameters[0].nrpn"),
        ({"parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 128]]}]}, "Lead@A.parameters[0].points[0]"),
        ({"key_pressure": [{"pitch": "C4", "points": [["1:1:0", 1]]}, {"pitch": 60, "points": [["1:1:0", 2]]}]}, "Lead@A.key_pressure[1]"),
        ({"key_pressure": [{"pitch": "C4", "points": [["1:1:0", 1.5]]}]}, "Lead@A.key_pressure[0].points[0]"),
        ({"key_pressure": [{"pitch": "C4", "points": [["1:1:0", True]]}]}, "Lead@A.key_pressure[0].points[0]"),  # true is not 1
        ({"bend": {"points": [["1:1:0", True]]}}, "Lead@A.bend.points[0]"),  # nor a number of semitones
        ({"controllers": [{"controller": 11, "points": [["1:1:0", 1, "bounce"]]}]}, "Lead@A.controllers[0].points[0][2]"),
        ({"controllers": [{"controller": 98, "points": [["1:1:0", 1]]}]}, "Lead@A.controllers[0].controller"),
    ):
        failed = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], **clip}]}))
        assert (failed["code"], failed["where"]) == ("COMPILE_ERROR", where), clip
    hint = error(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "controllers": [{"controller": 121, "points": [["1:1:0", 0]]}]}]}))["hint"]
    assert "parameters" in hint and "mode_messages" in hint


def test_an_instrument_by_its_numbers(empty) -> None:
    lead_song(empty)
    def instrument(numbers):
        return payload(tool(empty, "set_track", {"track": "Lead", "instrument": numbers}))
    assert instrument({"program": 0, "bank": 8})["instrument"] == "sound.mellow_grand_piano@1"  # numbers the soundfont has: that sound
    assert instrument({"program": 73})["instrument"] == "gm.flute@1"
    made = instrument({"program": 0, "bank": 121, "bank_lsb": 1})
    assert made["instrument"] == "sound.program_0_bank_121_bank_lsb_1@1" and (made["bank"], made["bank_lsb"]) == (121, 1)
    assert instrument({"program": 0, "bank_lsb": 3})["instrument"] == "sound.program_0_bank_lsb_3@1"
    payload(tool(empty, "create_track", {"track": "Kit", "instrument": {"program": 40, "drums": True}}))
    assert payload(tool(empty, "get_state"))["tracks"][1]["instrument"] == "sound.brush@1"
    kit = payload(tool(empty, "set_track", {"track": "Kit", "instrument": {"program": 25, "drums": True, "bank_lsb": 2}}))
    assert kit["instrument"] == "sound.drums_program_25_bank_lsb_2@1" and kit["drums"]
    # an XG or GM2 kit is asked for by its bank too: kept with it, also where the soundfont has a kit at the program alone
    kit = payload(tool(empty, "set_track", {"track": "Kit", "instrument": {"program": 40, "drums": True, "bank": 127}}))
    assert kit["instrument"] == "sound.drums_program_40_bank_127@1" and (kit["drums"], kit["bank"]) == (True, 127)
    shown = payload(tool(empty, "get_state", {"detail": "track", "track": "Kit"}))["instruments"][kit["instrument"]]
    assert {k: shown[k] for k in ("program", "bank", "bank_lsb", "drums", "resource")} == {
        "program": 40, "bank": 127, "bank_lsb": 0, "drums": True, "resource": kit["resource"]}
    selects = [(m.type, m.value if m.type == "control_change" else m.program) for _, m in track(exported(empty), 2)
               if m.type == "program_change" or m.type == "control_change" and m.control in (0, 32)]
    assert selects == [("control_change", 127), ("control_change", 0), ("program_change", 40)]
    for numbers, where in (
        ({"program": 128}, "instrument.program"), ({"program": -1}, "instrument.program"), ({"program": 1, "voice": 2}, "instrument"),
        ({"program": 25, "drums": True, "bank": 128}, "instrument.bank"),  # SF2's drum bank is no number a bank select carries
        ({"program": 25, "drums": 1}, "instrument.drums"),
    ):
        failed = error(tool(empty, "set_track", {"track": "Kit" if numbers.get("drums") else "Lead", "instrument": numbers}))
        assert (failed["code"], failed["where"]) == ("BAD_INSTRUMENT", where), numbers
    changed = payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"bar": 2, "instrument": {"program": 16, "bank_lsb": 5}}]}))
    assert changed["instrument_changes"] == [{"bar": 2, "instrument": "sound.program_16_bank_lsb_5@1"}]


def test_the_studio_plays_the_bank_lsb_the_file_sends(empty) -> None:
    lead_song(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "instrument": {"program": 0, "bank": 8, "bank_lsb": 3}}))
    body = {"program": 0, "bank": 8, "bank_lsb": 3}
    assert written_patch(body) == (0, 8, 3)  # what the MIDI file sends: the written bank LSB selects, in the studio too
    state = empty["store"].state
    played = track(read_midi(export_bytes(state).data), 1)  # the one file the studio plays and the person downloads
    assert [(m.control, m.value) for _, m in played if m.type == "control_change" and m.control in (0, 32)] == [(0, 8), (32, 3)]
    assert timeline(state, nothing_held(state["revision"]))["tracks"][0]["bank_lsb"] == 3
    payload(tool(empty, "set_track", {"track": "Lead", "instrument": 73}))
    state = empty["store"].state
    row = timeline(state, nothing_held(state["revision"]))["tracks"][0]
    assert (row["program"], row["bank"], row["bank_lsb"]) == (73, 0, 0)  # the studio is given each written number
    assert "bank" not in payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))  # the tools, a bank only when not 0


def test_the_studio_shows_the_fine_tuning_and_the_mode_messages_played(empty) -> None:
    lead_song(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "fine_tuning": -5, "mode_messages": [{"bar": 2, "message": "all_notes_off"}]}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 72, "duration": "4n"}]}]}))
    [lead_row] = timeline(empty["store"].state, nothing_held(empty["store"].state["revision"]))["tracks"]
    assert lead_row["fine_tuning"] == -5 and lead_row["mode_messages_played"] == [[0, None], [BAR, ["all_notes_off"]]]


def test_a_reset_of_all_controllers_leaves_the_registered_parameters(empty) -> None:
    lead_song(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "fine_tuning": 10, "mode_messages": [{"bar": 2, "message": "reset_all_controllers"}]}))
    sent = track(exported(empty), 1)
    at_reset = [(m.control, m.value) for tick, m in sent if tick == BAR and m.type == "control_change"]
    assert (121, 0) in at_reset and not {101, 100, 6} & {control for control, _ in at_reset}


def test_a_parameter_value_out_of_range_gets_the_data_entry_hint(empty) -> None:
    lead_song(empty)
    clip = {"section": "A", "kind": "notes", "notes": [], "parameters": [{"nrpn": [1, 32], "points": [["1:1:0", 128]]}]}
    err = error(tool(empty, "write_clips", {"track": "Lead", "clips": [clip]}))
    assert err["code"] == "COMPILE_ERROR" and "data entry" in err["hint"]
