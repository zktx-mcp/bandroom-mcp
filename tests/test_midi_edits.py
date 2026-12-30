"""Editing parts of the MIDI (``patch_midi``): the written items a read gives with their targets, what one target or a range
names, and that a change, a deletion or a copy reaches those items and nothing else."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from bandroom.core.layout import song_layout
from bandroom.core.midi_items import named as named_by
from bandroom.core.midi_items import targets, written_items
from bandroom.core.state import state_hash
from bandroom.core.tracks import set_track
from bandroom.core.views import performed_view
from bandroom.errors import BandroomError

from .conftest import error, nothing_held, opened, payload, resources, tool
from .midi_view import exported, named, tempos, track

BAR = 1920
EXPRESSION = 11


def note(position: str, pitch: str, duration: Any = "4n", velocity: int = 80, **more: Any) -> dict[str, Any]:
    return {"position": position, "pitch": pitch, "duration": duration, "velocity": velocity, **more}


def write(session, track_name: str, section: str, notes: list[dict[str, Any]], **curves: Any) -> None:
    payload(tool(session, "write_clips", {"track": track_name, "clips": [{"section": section, "kind": "notes", "notes": notes, **curves}]}))


@pytest.fixture
def two(empty):
    """A (bars 1-4) and B (bars 5-8), both played by nothing but a lead in A: three notes, the last ringing over two bars,
    and an expression curve from bar 1 to bar 3. A bass has nothing written."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}, {"name": "B", "bars": 4}], "order": ["A", "B"]}))
    for name, instrument in (("Lead", "Flute"), ("Bass", "Acoustic Bass")):
        payload(tool(empty, "create_track", {"track": name, "instrument": instrument}))
    write(empty, "Lead", "A", [note("1:1:0", "C4"), note("1:2:0", "E4", lyric="la"), note("2:1:0", "G4", 2 * BAR)],
          controllers=[{"controller": "expression", "points": [["1:1:0", 20], ["3:1:0", 100]]}])
    return empty


def patch(session, *edits: dict[str, Any]) -> dict[str, Any]:
    return payload(tool(session, "patch_midi", {"edits": list(edits)}))


def refused(session, *edits: Any) -> dict[str, Any]:
    """The refusal of a call, which writes nothing at all."""
    before = session["store"].latest_revision()
    told = error(tool(session, "patch_midi", {"edits": list(edits)}))
    assert session["store"].latest_revision() == before
    return told


def lead(field: str, position: str, section: str = "A", **told_by: Any) -> dict[str, Any]:
    """The target of one item of Lead."""
    return {"track": "Lead", "section": section, "in": field, "position": position, **told_by}


def clip(session, track_name: str = "Lead", section: str = "A") -> dict[str, Any]:
    return deepcopy(session["store"].state["clips"][track_name][section]["clip"])


def placed(session, track_name: str = "Lead", section: str = "A") -> list[tuple[str, str]]:
    return [(one["position"], one["pitch"]) for one in clip(session, track_name, section)["notes"]]


def written(session, bars: str, **whose: Any) -> dict[str, Any]:
    state = session["store"].state
    return performed_view(state, nothing_held(state["revision"]), bars, **whose)["written"]


def expression(session, track_name: str = "Lead") -> list[tuple[int, int]]:
    return [(t, m.value) for t, m in named(exported(session), track_name) if m.type == "control_change" and m.control == EXPRESSION]


def held_at(sent: list[tuple[int, int]], tick: int) -> int:
    return [value for at, value in sent if at <= tick][-1]


# --- one item ---------------------------------------------------------------------------------------------------------


def test_a_change_and_a_deletion_leave_everything_else_as_it_is_stored(two) -> None:
    before, revision = clip(two), two["store"].latest_revision()
    made = patch(two, {"change": lead("notes", "1:2:0", pitch="E4"), "set": {"velocity": 40, "duration": 440, "lyric": None}},
                 {"delete": lead("controllers", "3:1:0", controller="expression")})
    assert (made["changed"], made["deleted"], made["revision"]) == (1, 1, revision + 1)  # one change of the song
    expected = deepcopy(before)
    expected["notes"][1] = note("1:2:0", "E4", 440, 40)
    del expected["controllers"][0]["points"][1]
    assert clip(two) == expected


def test_a_note_moves_and_a_point_goes_to_another_curve(two) -> None:
    patch(two, {"change": lead("notes", "1:1:0", pitch="C4"), "set": {"position": "4:3:120", "pitch": "D4"}},
          {"change": lead("controllers", "3:1:0", controller=EXPRESSION), "set": {"controller": "volume", "value": 90}})  # named by its number too
    assert sorted(placed(two)) == [("1:2:0", "E4"), ("2:1:0", "G4"), ("4:3:120", "D4")]
    assert [(curve["controller"], curve["points"]) for curve in clip(two)["controllers"]] == [("expression", [["1:1:0", 20]]), ("volume", [["3:1:0", 90]])]


def test_items_alike_are_told_apart_by_what_they_hold_or_by_their_order(two) -> None:
    write(two, "Lead", "A", [note("1:1:0", "C4", velocity=70), note("1:1:0", "C4", velocity=90)])
    told = refused(two, {"delete": lead("notes", "1:1:0", pitch="C4")})
    assert told["code"] == "AMBIGUOUS_TARGET" and [(row["nth"], row["velocity"]) for row in told["affected"]] == [(1, 70), (2, 90)]
    read = [row[1] for row in written(two, "1", track="Lead")["items"]]
    assert [target["nth"] for target in read] == [1, 2]
    patch(two, {"change": read[1], "set": {"pitch": "D4"}})
    assert [(one["pitch"], one["velocity"]) for one in clip(two)["notes"]] == [("C4", 70), ("D4", 90)]
    patch(two, {"delete": lead("notes", "1:1:0", velocity=90)})
    assert placed(two) == [("1:1:0", "C4")]


GOOD = {"change": {"track": "Lead", "section": "A", "in": "notes", "position": "1:1:0", "pitch": "C4"}, "set": {"velocity": 11}}
E4 = {**GOOD["change"], "position": "1:2:0", "pitch": "E4"}
REFUSED = {
    "no such item": ({"delete": {**E4, "pitch": "D4"}}, "ITEM_MISSING", "edits[1].delete"),
    "an empty range": ({"delete": {"track": "Lead", "bars": "4"}}, "ITEM_MISSING", "edits[1].delete"),
    "nothing in the range to copy": ({"copy": {"track": "Bass", "bars": "1-4"}, "to": {"section": "B", "position": "1:1:0"}}, "ITEM_MISSING", "edits[1].copy"),
    "no place and no range": ({"delete": {"track": "Lead"}}, "BAD_TARGET", "edits[1].delete"),
    "a name no item has, though null": ({"delete": {"track": "Lead", "section": "A", "in": "notes", "chanel": None}}, "BAD_TARGET", "edits[1].delete.chanel"),
    "a field no item has, though null": ({"change": E4, "set": {"velocty": None}}, "BAD_PAYLOAD", "edits[1].set"),
    "a field of the song's list, on a track's": ({"delete": {"track": "Lead", "section": "A", "in": "system_exclusive", "position": "1:1:0", "effects": None}}, "BAD_TARGET", "edits[1].delete.effects"),
    "a field of a track's list, on the song's": ({"delete": {"section": "A", "in": "texts", "kind": None}}, "BAD_TARGET", "edits[1].delete.kind"),
    "a field of a kit's list, on a pitched track's": ({"delete": {"track": "Lead", "section": "A", "in": "system_exclusive", "drum_keys": None}}, "BAD_TARGET", "edits[1].delete.drum_keys"),
    "a list the track has not": ({"delete": {**E4, "in": "markers"}}, "BAD_TARGET", "edits[1].delete.in"),
    "a place and a range at once": ({"delete": {**E4, "to": "2:1:0"}}, "BAD_TARGET", "edits[1].delete.to"),
    "no position": ({"delete": {**E4, "position": "1:2"}}, "BAD_POSITION", "edits[1].delete.position"),
    "no such section": ({"delete": {**E4, "section": "C"}}, "SECTION_MISSING", "edits[1].delete.section"),
    "no such track": ({"delete": {**E4, "track": "Keys"}}, "TRACK_MISSING", "edits[1].delete.track"),
    "no such edit": ({"move": E4}, "BAD_PAYLOAD", "edits[1]"),
    "nothing to set": ({"change": E4}, "BAD_PAYLOAD", "edits[1].set"),
    "another section by set": ({"change": E4, "set": {"section": "B"}}, "BAD_PAYLOAD", "edits[1].set.section"),
    "one place for a whole range": ({"change": {"track": "Lead", "section": "A", "in": "notes"}, "set": {"position": "1:1:0"}}, "BAD_PAYLOAD", "edits[1].set.position"),
    "an item another edit names": ({"delete": GOOD["change"]}, "BAD_PAYLOAD", "edits[1]"),
    "a copy past the song's end": ({"copy": {"track": "Lead", "bars": "1-2", "in": "notes"}, "to": {"section": "B", "position": "4:1:0"}}, "BAD_POSITION", "edits[1].to"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_a_wrong_edit_refuses_the_whole_call_and_says_which(two, case) -> None:
    edit, code, where = REFUSED[case]
    told = refused(two, GOOD, edit)
    assert (told["code"], told["where"]) == (code, where)


def test_values_and_places_are_checked_as_the_whole_write_checks_them(two) -> None:
    assert refused(two, GOOD, {"change": E4, "set": {"velocity": 200}})["code"] == "COMPILE_ERROR"
    assert refused(two, {"change": E4, "set": {"position": "5:1:0"}})["where"].startswith("edits[0]")  # A has four bars
    assert refused(two, {"change": E4, "set": {"velocity": 80}})["code"] == "NO_CHANGE"
    payload(tool(two, "create_track", {"track": "Verse", "kind": "vocal"}))
    assert refused(two, {"delete": {**E4, "track": "Verse"}})["code"] == "NOT_INSTRUMENT"


def test_an_item_given_what_it_has_is_not_changed_nor_its_clip(two) -> None:
    write(two, "Lead", "A", [note("1:1:0", "C4", velocity=90)])
    write(two, "Lead", "B", [note("1:1:0", "C4", velocity=52)])
    before = deepcopy(two["store"].state["clips"]["Lead"])
    assert patch(two, {"change": {"track": "Lead", "bars": "1-8", "in": "notes"}, "set": {"velocity": 90}})["changed"] == 1
    after = two["store"].state["clips"]["Lead"]
    assert after["A"] == before["A"] and after["B"]["clip"]["notes"] == [note("1:1:0", "C4", velocity=90)]


# --- reading what is written --------------------------------------------------------------------------------------------


def test_what_shares_a_place_is_read_in_the_order_it_plays_and_each_message_names_its_own_item(two) -> None:
    write(two, "Lead", "A", [], controllers=[{"controller": "expression", "points": [["1:1:0", 20, None, 3], ["1:1:0", 30, None, -1], ["4:1:0", 1]]}])
    around = written(two, "2", track="Lead")["around"]
    assert [holds["value"] for _, _, holds in around] == [20, 1]  # the move starts from the last of the two to play
    assert [holds["value"] for _, _, holds in written(two, "1", track="Lead")["items"]] == [30, 20]
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 100}]}]}))
    state = two["store"].state
    view = performed_view(state, nothing_held(state["revision"]), "3", conductor=True)
    there = [(values["tempo"], view["written"]["items"][row][2]["bpm"]) for at, kind, values, row in view["sent"]["messages"] if (at, kind) == ("3:1:0", "set_tempo")]
    assert there == [(1_000_000, 60), (600_000, 100)]  # the arrival, then the jump


def test_the_read_gives_the_items_of_the_bars_and_what_reaches_into_them(two) -> None:
    read = written(two, "2", track="Lead")
    assert read["items"] == [["2:1:0", lead("notes", "2:1:0", pitch="G4"), {"duration": 2 * BAR, "velocity": 80}]]
    assert [(at, target["in"]) for at, target, _ in read["around"]] == [("1:1:0", "controllers"), ("3:1:0", "controllers")]  # the move across the bar
    read = written(two, "3", track="Lead")
    assert [(at, target["in"], holds) for at, target, holds in read["items"]] == [("3:1:0", "controllers", {"value": 100})]
    assert [(at, target["in"]) for at, target, _ in read["around"]] == [("1:1:0", "controllers"), ("2:1:0", "notes")]  # and the note held over


def test_every_target_a_read_gives_names_its_own_item(two) -> None:
    """Whatever the item: alike ones, ones on other channels, entries and marks, and what the song keeps without playing."""
    write(two, "Lead", "A", [note("1:1:0", "C4"), note("1:1:0", "C4"), note("1:1:0", "C4", channel=2), note("4:1:0", "A4")],
          controllers=[{"controller": "expression", "points": [["1:1:0", 20], ["1:1:0", 30], ["4:1:0", 1]]}, {"controller": "expression", "channel": 2, "points": [["1:1:0", 5]]}],
          key_pressure=[{"pitch": "C4", "points": [["1:1:0", 9]]}], parameters=[{"nrpn": [1, 8], "points": [["1:1:0", 60]]}])
    there = {"section": "A", "bar": 1}
    payload(tool(two, "set_track", {"track": "Lead", "channel_messages": [{**there, "controller": 0, "value": 0}, {**there, "program": 4}], "texts": [{"section": "A", "bar": 4, "text": "late"}]}))
    payload(tool(two, "set_song_info", {"markers": [{**there, "text": "one"}, {**there, "text": "one"}, {"section": "A", "bar": 4, "text": "late"}]}))
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 2, "bpm": 90}, {"bar": 4, "bpm": 60, "ramp": True}], "key_changes": [{"bar": 2, "key": "G"}]}]}))
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    state = two["store"].state
    layout = song_layout(state)
    for holder, silent in (("Lead", 3), (None, 1)):  # at least the note, the point and the text of bar 4, and the marker there
        items = written_items(state, layout, holder)
        by_place = targets(layout, items)
        assert len(by_place) == len(items) and sum(item.tick is None for item in items) >= silent
        for item in items:
            found = named_by(state, layout, lambda whose: written_items(state, layout, whose), by_place[item.section, item.place], where="target")
            assert found.items == [item], by_place[item.section, item.place]


# --- ranges -------------------------------------------------------------------------------------------------------------


def test_a_range_holds_what_starts_in_it_up_to_its_end(two) -> None:
    held_over = {"track": "Lead", "bars": "3", "in": "notes"}  # G4 rings through bar 3, and starts before it
    assert refused(two, {"delete": held_over})["code"] == "ITEM_MISSING"
    assert patch(two, {"delete": {"track": "Lead", "section": "A", "in": "notes", "from": "1:2:0", "to": "2:1:0"}})["deleted"] == 1
    assert placed(two) == [("1:1:0", "C4"), ("2:1:0", "G4")]
    assert patch(two, {"change": {"track": "Lead", "bars": "1-4", "in": "notes"}, "set": {"velocity": 33}})["changed"] == 2
    assert [one["velocity"] for one in clip(two)["notes"]] == [33, 33]
    patch(two, {"delete": {"track": "Lead", "section": "A", "pitch": "G4"}})  # the field narrows the range to what holds it
    assert placed(two) == [("1:1:0", "C4")] and len(clip(two)["controllers"][0]["points"]) == 2


def test_what_is_kept_but_not_played_is_reached_by_its_position_alone(two) -> None:
    write(two, "Lead", "A", [note("1:1:0", "C4"), note("4:1:0", "A4")])
    payload(tool(two, "set_song_info", {"markers": [{"section": "A", "bar": 4, "text": "late"}]}))
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    late = {"section": "A", "in": "markers"}
    assert refused(two, {"delete": late})["code"] == "ITEM_MISSING"
    patch(two, {"delete": {"track": "Lead", "section": "A", "in": "notes"}})
    assert placed(two) == [("4:1:0", "A4")]
    row, = [row for row in written(two, "1-2", conductor=True)["items"] if row[1]["in"] == "markers"]
    assert row[0] is None and row[1] == {**late, "position": "4:1:0"}
    patch(two, {"change": row[1], "set": {"text": "later"}}, {"change": lead("notes", "4:1:0", pitch="A4"), "set": {"velocity": 5}})
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "bars": 4}]}))
    midi = exported(two)
    assert (3 * BAR, "later") in [(t, m.text) for t, m in track(midi, 0) if m.type == "marker"]
    assert [(t, m.velocity) for t, m in named(midi, "Lead") if m.type == "note_on"] == [(3 * BAR, 5)]


def test_a_passage_moves_by_a_copy_and_a_deletion_in_one_call(two) -> None:
    passage = {"track": "Lead", "section": "A", "in": "notes", "from": "1:1:0", "to": "2:1:0"}
    made = patch(two, {"delete": passage}, {"copy": passage, "to": {"section": "B", "position": "2:3:0"}})  # each found on the song before the call
    assert (made["copied"], made["deleted"]) == (2, 2)
    assert placed(two) == [("2:1:0", "G4")] and placed(two, section="B") == [("2:3:0", "C4"), ("2:4:0", "E4")]
    assert clip(two, section="B")["notes"][1]["lyric"] == "la"  # an item is copied whole


def test_a_copied_range_keeps_its_distances_over_a_section_border(two) -> None:
    patch(two, {"copy": {"track": "Lead", "bars": "1-2", "in": "notes"}, "to": {"section": "A", "position": "4:1:0"}})
    assert placed(two) == [("1:1:0", "C4"), ("1:2:0", "E4"), ("2:1:0", "G4"), ("4:1:0", "C4"), ("4:2:0", "E4")]
    assert placed(two, section="B") == [("1:1:0", "G4")] and clip(two, section="B")["notes"][0]["duration"] == 2 * BAR


def test_a_move_an_edge_cuts_plays_on_in_the_copy_as_it_did(two) -> None:
    before = expression(two)
    second = {"track": "Lead", "bars": "2", "in": "controllers"}  # inside the move from bar 1 to bar 3: no point is written there
    made = patch(two, {"copy": second, "to": {"track": "Bass", "section": "B", "position": "1:1:0"}})
    assert "joined" not in made and expression(two) == before
    copied = expression(two, "Bass")
    assert copied[0][0] == 4 * BAR
    assert all(abs(held_at(copied, 4 * BAR + at) - held_at(before, BAR + at)) <= 1 for at in range(0, BAR, 60))


@pytest.mark.parametrize("curve", [{"shape": "step", "points": [["1:1:0", 20], ["2:1:0", 100]]}, {"points": [["1:1:0", 20], ["3:1:0", 100]]}])
def test_a_copy_lands_whole_or_not_at_all(two, curve) -> None:
    """What of a curve would fall past the song's end is refused as a note there is, whichever part of its move it is."""
    write(two, "Lead", "A", [note("1:1:0", "C4")], controllers=[{"controller": "expression", **curve}])
    last = {"section": "B", "position": "4:1:0"}
    told = refused(two, {"copy": {"track": "Lead", "bars": "1-2", "in": "controllers"}, "to": last}, {"delete": lead("notes", "1:1:0")})
    assert (told["code"], told["where"]) == ("BAD_POSITION", "edits[0].to")
    patch(two, {"copy": {"track": "Lead", "bars": "1", "in": "controllers"}, "to": last})
    assert held_at(expression(two), 7 * BAR) == 20


def test_a_range_never_reaches_a_note_its_sections_transposition_silences(two) -> None:
    write(two, "Lead", "A", [note("1:1:0", "C4"), note("1:1:0", "G9")])
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "transpose": 1}]}))
    assert [(at, target["pitch"]) for at, target, _ in written(two, "1", track="Lead")["items"]] == [("1:1:0", "C4"), (None, "G9")]
    assert patch(two, {"delete": {"track": "Lead", "bars": "1"}})["deleted"] == 1
    assert placed(two) == [("1:1:0", "G9")]


def test_a_range_with_no_marks_of_its_own_copies_none(two) -> None:
    """The tempo and key a section gives for itself are no marks, so a range of its marks says there are none."""
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "bpm": 90, "key": "G"}]}))
    told = refused(two, {"copy": {"section": "A", "in": ["tempo_map", "key_changes"]}, "to": {"section": "B", "position": "1:1:0"}})
    assert (told["code"], told["where"]) == ("ITEM_MISSING", "edits[0].copy")


@pytest.mark.parametrize("track_name", ["Lead", "Bass"])
def test_a_reserved_controller_filter_finds_the_channel_message_with_or_without_curves(two, track_name) -> None:
    entry = {"section": "A", "bar": 1, "controller": 6, "value": 3}
    payload(tool(two, "set_track", {"track": track_name, "channel_messages": [entry]}))
    before = clip(two)
    target = {"track": track_name, "bars": "1", "controller": 6}
    assert patch(two, {"change": target, "set": {"value": 2}})["changed"] == 1
    made = patch(two, {"copy": target, "to": {"section": "B", "position": "1:1:0"}}, {"delete": target})
    assert made["copied"] == made["deleted"] == 1 and clip(two) == before
    assert payload(tool(two, "get_state", {"detail": "track", "track": track_name}))["channel_messages"] == [{**entry, "section": "B", "value": 2}]
    assert [(tick, m.value) for tick, m in named(exported(two), track_name) if m.type == "control_change" and m.control == 6] == [(4 * BAR, 2)]


def test_controller_filters_still_need_a_controller_and_reserved_numbers_stay_out_of_curves(two) -> None:
    for value in ("missing", 128):
        assert refused(two, {"delete": {"track": "Lead", "bars": "1", "controller": value}})["code"] == "COMPILE_ERROR"
    assert refused(two, {"change": lead("controllers", "1:1:0"), "set": {"controller": 6}})["code"] == "COMPILE_ERROR"


@pytest.mark.parametrize("edit", [
    {"copy": lead("controllers", "3:1:0"), "to": {"section": "A", "position": "2:2:0"}},
    {"change": lead("controllers", "3:1:0"), "set": {"position": "2:2:0"}},
    {"delete": {"track": "Lead", "bars": "3"}},
])
def test_passing_uses_the_points_left_by_every_edit(two, edit) -> None:
    write(two, "Lead", "A", [], controllers=[{"controller": 11, "points": [["1:1:0", 20], ["2:1:0", 50], ["3:1:0", 100]]}])
    assert "passing" not in patch(two, {"delete": {"track": "Lead", "bars": "2", "in": "controllers"}}, edit)
    if "delete" in edit:
        assert expression(two) == [(0, 20)]


@pytest.mark.parametrize("target", [{"controller": 11}, {"controller": 11, "channel": None}, {"controller": 11, "value": 90}])
def test_passing_distinguishes_naming_curves_from_selecting_individual_points(two, target) -> None:
    write(two, "Lead", "A", [], controllers=[{"controller": 11, "points": [["1:1:0", 20], ["2:1:0", 90], ["3:1:0", 100]]},
                                            {"controller": 11, "channel": 2, "points": [["1:1:0", 10], ["3:1:0", 70]]}])
    passed = patch(two, {"delete": {"track": "Lead", "bars": "2", **target}})["passing"]
    channels = ["Lead@A expression", "Lead@A expression (channel 2)"] if target == {"controller": 11} else ["Lead@A expression"]
    assert passed == {"count": len(channels), "curves": channels}
    if target == {"controller": 11}:
        hint = refused(two, {"delete": {"track": "Lead", "bars": "2", **target}})["hint"]
        assert hint.count("Lead@A expression") == 2 and "channel 2" in hint
    assert clip(two)["controllers"][0]["points"] == [["1:1:0", 20], ["3:1:0", 100]]
    sent = named(exported(two), "Lead")
    for channel, low, high in ((0, 20, 100), (1, 10, 70)):
        moving = [m.value for tick, m in sent if BAR <= tick < 2 * BAR and m.type == "control_change" and m.channel == channel and m.control == 11]
        assert low < moving[0] < moving[-1] <= high


def test_passing_counts_the_final_ramp_from_the_previous_sections_tempo(two) -> None:
    for bpm in (100, 60):
        set_marks(two, A={"tempo_map": [{"bar": 4, "bpm": 90}]}, B={"tempo_map": [{"bar": 2, "bpm": 80}, {"bar": 3, "bpm": 60, "ramp": True}]})
        made = patch(two, {"delete": {"bars": "6", "in": "tempo_map", "bpm": 80}},
                     {"change": {"section": "A", "in": "tempo_map", "position": "4:1:0"}, "set": {"bpm": bpm}})
        if bpm == 100:
            assert made["passing"] == {"count": 1, "curves": ["B tempo"]}
        else:
            assert "passing" not in made


@pytest.mark.parametrize(("bars", "own"), [("5-6", {}), ("4-6", {"bpm": 120})])
def test_passing_and_the_empty_range_hint_include_a_whole_ramp_to_the_next_bar(two, bars, own) -> None:
    set_marks(two, A={"bpm": 100}, B={**own, "tempo_map": [{"bar": 2, "bpm": 80}, {"bar": 3, "bpm": 60, "ramp": True}]})
    edit = {"delete": {"bars": bars, "in": "tempo_map"}}
    made = patch(two, edit)
    sent = dict(tempos(exported(two)))
    assert (sent[5 * BAR], sent[6 * BAR]) == (90.0 if own else 80.0, 60.0)
    assert made["passing"] == {"count": 1, "curves": ["B tempo"]}
    empty = refused(two, edit)
    assert empty["code"] == "ITEM_MISSING" and "B tempo" in empty["hint"]


def test_a_tempo_arrival_at_the_section_end_is_inside_the_last_bar(two) -> None:
    set_marks(two, A={"tempo_map": [{"bar": 4, "bpm": 80}, {"bar": 5, "bpm": 60, "ramp": True}]})
    made = patch(two, {"delete": {"bars": "4", "in": "tempo_map", "bpm": 80}})
    assert made["deleted"] == 1 and "passing" not in made
    assert patch(two, {"delete": {"bars": "4", "in": "tempo_map"}})["deleted"] == 1


def test_joined_and_passing_tell_curves_by_the_routes_they_name(two) -> None:
    routes = [{}, {"channel": 1}, {"channel": 2}, {"port": 2, "channel": 1}]
    write(two, "Lead", "A", [], controllers=[{**route, "controller": 11, "points": [["1:1:0", 25], ["3:1:0", 95]]} for route in routes])
    before = expression(two)
    joined = patch(two, {"copy": {"track": "Lead", "bars": "1", "in": "controllers"}, "to": {"section": "A", "position": "2:1:0"}})["joined"]
    passing = patch(two, {"delete": {"track": "Lead", "bars": "2", "in": "controllers"}})["passing"]
    assert joined == passing == {"count": 4, "curves": ["Lead@A expression" + suffix for suffix in ("", " (channel 1)", " (channel 2)", " (port 2 channel 1)")]}
    with opened(two["ws"]) as again:
        assert state_hash(again["store"].state) == state_hash(two["store"].state) and expression(again) == before


def test_a_deleted_range_leaves_the_move_through_it_and_says_so(two) -> None:
    before = expression(two)
    told = refused(two, {"delete": {"track": "Lead", "bars": "2", "in": "controllers"}})
    assert told["code"] == "ITEM_MISSING" and "expression" in told["hint"]
    made = patch(two, {"delete": {"track": "Lead", "bars": "2"}})
    assert made["deleted"] == 1 and made["passing"]["count"] == 1 and "expression" in made["passing"]["curves"][0]
    assert expression(two) == before and placed(two) == [("1:1:0", "C4"), ("1:2:0", "E4")]
    assert "passing" not in patch(two, {"delete": {"track": "Lead", "section": "A", "in": "controllers"}})  # nothing is left to run through


def test_a_parameters_point_is_copied_with_the_precision_it_sends(two) -> None:
    def data(track_name: str) -> list[tuple[int, int, int]]:
        return [(t, m.control, m.value) for t, m in named(exported(two), track_name) if m.type == "control_change" and m.control in (6, 38)]

    write(two, "Lead", "A", [], parameters=[{"nrpn": [1, 8], "shape": "step", "points": [["1:1:0", 19], ["2:1:0", 22.5]]}])
    copy = {"copy": lead("parameters", "1:1:0"), "to": {"track": "Bass", "section": "A", "position": "2:1:0"}}
    assert "joined" not in patch(two, copy)
    assert data("Bass") == [(BAR, 6, 19), (BAR, 38, 0)]  # as Lead sends it: its curve has a fraction, so its LSB goes too
    write(two, "Bass", "A", [], parameters=[{"nrpn": [1, 8], "points": [["1:1:0", 10]]}])
    assert data("Bass") == [(0, 6, 10)]
    joined, = patch(two, copy)["joined"]["curves"]
    assert joined.endswith("sends its LSB now") and (0, 38, 0) in data("Bass")
    # a fraction written into a curve does the same to its other points, as the guide says
    write(two, "Lead", "A", [], parameters=[{"nrpn": [1, 8], "shape": "step", "points": [["1:1:0", 10], ["2:1:0", 15]]}])
    assert data("Lead") == [(0, 6, 10), (BAR, 6, 15)]
    assert patch(two, {"change": lead("parameters", "2:1:0"), "set": {"value": 22.5}})["changed"] == 1
    assert data("Lead") == [(0, 6, 10), (0, 38, 0), (BAR, 6, 22), (BAR, 38, 64)] and [point[1] for point in clip(two)["parameters"][0]["points"]] == [10, 22.5]


def test_a_copied_point_joins_the_curve_there_and_the_answer_names_it(two) -> None:
    write(two, "Lead", "B", [], controllers=[{"controller": "expression", "points": [["3:1:0", 10]]}])
    made = patch(two, {"copy": lead("controllers", "1:1:0", controller="expression"), "to": {"section": "B", "position": "1:1:0"}})
    assert made["joined"]["count"] == 1 and "Lead@B" in made["joined"]["curves"][0] and "expression" in made["joined"]["curves"][0]
    curve, = clip(two, section="B")["controllers"]
    assert sorted(point[:2] for point in curve["points"]) == [["1:1:0", 20], ["3:1:0", 10]]
    assert held_at(expression(two), 5 * BAR) == 15  # half way from 20 to 10


# --- entries and marks --------------------------------------------------------------------------------------------------


def test_one_entry_or_mark_of_a_list_changes_and_the_others_stay(two) -> None:
    there = {"section": "A", "bar": 2}
    payload(tool(two, "set_track", {"track": "Lead", "channel_messages": [{**there, "program": 19}, {**there, "controller": 0, "value": 1}],
                                    "instrument_changes": [{"section": "B", "bar": 1, "instrument": "Oboe"}]}))
    payload(tool(two, "set_song_info", {"markers": [{**there, "text": "turn"}, {"section": "B", "bar": 1, "text": "drop"}]}))
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 2, "bpm": 90}, {"bar": 3, "bpm": 60, "ramp": True}], "key_changes": [{"bar": 2, "key": "G"}]}]}))
    made = patch(
        two,
        {"change": lead("channel_messages", "2:1:0", program=19), "set": {"program": 20}},
        {"change": lead("instrument_changes", "1:1:0", "B"), "set": {"instrument": "Violin", "position": "2:3:0"}},  # chosen as set_track chooses it
        {"change": {"section": "B", "in": "markers", "position": "1:1:0"}, "set": {"text": "lift"}},
        {"change": {"section": "A", "in": "tempo_map", "position": "2:1:0"}, "set": {"bpm": 80}},
        {"copy": {"section": "A", "in": "key_changes", "position": "2:1:0"}, "to": {"section": "B", "position": "3:1:0"}},
    )
    assert (made["changed"], made["copied"]) == (4, 1)
    held = payload(tool(two, "get_state", {"detail": "track", "track": "Lead"}))
    assert held["channel_messages"] == [{**there, "program": 20}, {**there, "controller": 0, "value": 1}]
    assert held["instrument_changes"] == [{"section": "B", "bar": 2, "beat": 3, "instrument": "gm.violin@1"}]
    assert payload(tool(two, "get_state", {"detail": "song"}))["markers"] == [{**there, "text": "turn"}, {"section": "B", "bar": 1, "text": "lift"}]
    marks = {name: payload(tool(two, "get_state", {"detail": "section", "section": name})) for name in ("A", "B")}
    assert marks["A"]["tempo_map"] == [{"bar": 2, "bpm": 80}, {"bar": 3, "bpm": 60, "ramp": True}]
    assert [(mark["bar"], mark["key"]) for name in ("A", "B") for mark in marks[name]["key_changes"]] == [(2, "G"), (3, "G")]
    midi = exported(two)
    assert (BAR, 80.0) in tempos(midi)
    assert [(t, m.program) for t, m in named(midi, "Lead") if m.type == "program_change"] == [(0, 73), (BAR, 20), (5 * BAR + 960, 40)]
    # what is recorded needs no soundfont to be read again
    for font in resources(two["ws"]).iterdir():
        font.unlink()
    with opened(two["ws"]) as again:
        assert state_hash(again["store"].state) == state_hash(two["store"].state)


def test_a_mark_that_does_not_play_gets_a_place_from_what_it_now_says(two) -> None:
    """A jump at a section's end has none; the same mark as a ramp's arrival has."""
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "tempo_map": [{"bar": 2, "bpm": 70}]}]}))
    payload(tool(two, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    assert (BAR, 70.0) not in tempos(exported(two))
    assert patch(two, {"change": {"section": "A", "in": "tempo_map", "position": "2:1:0"}, "set": {"ramp": True}})["changed"] == 1
    assert two["store"].state["structure"]["sections"]["A"]["tempo_map"] == [{"bar": 2, "bpm": 70, "ramp": True}]
    assert (BAR, 70.0) in tempos(exported(two))


def test_what_an_object_of_an_entry_holds_changes_field_by_field(two) -> None:
    payload(tool(two, "set_track", {"track": "Lead", "system_exclusive": [{"section": "A", "bar": 1, "settings": {"fine_tuning": 9, "coarse_tuning": 1}}]}))
    for given, left in (({"fine_tuning": 11}, {"fine_tuning": 11, "coarse_tuning": 1}), ({"coarse_tuning": None}, {"fine_tuning": 11})):
        assert patch(two, {"change": lead("system_exclusive", "1:1:0"), "set": {"settings": given}})["changed"] == 1
        assert two["store"].state["tracks"]["Lead"]["system_exclusive"][0]["settings"] == left
    assert patch(two, {"change": lead("system_exclusive", "1:1:0"), "set": {"settings": {}}})["changed"] == 1  # given empty, it is
    assert two["store"].state["tracks"]["Lead"]["system_exclusive"][0]["settings"] == {}


def test_what_an_entry_takes_is_its_owners_list_to_say_in_a_change_too(two) -> None:
    there = {"section": "A", "bar": 1}
    payload(tool(two, "set_song_info", {"texts": [{**there, "text": "song"}]}))
    payload(tool(two, "set_track", {"track": "Lead", "texts": [{**there, "text": "la", "kind": "lyric"}], "system_exclusive": [{**there, "settings": {"fine_tuning": 9}}]}))
    texts = {"section": "A", "in": "texts", "position": "1:1:0"}
    for target, name in ((texts, "kind"), (lead("system_exclusive", "1:1:0"), "effects"), (lead("system_exclusive", "1:1:0"), "drum_keys")):
        told = refused(two, {"change": target, "set": {name: None}})
        assert (told["code"], told["where"]) == ("BAD_PAYLOAD", "edits[0].set"), name
    patch(two, {"change": {**texts, "track": "Lead", "kind": "lyric"}, "set": {"kind": None}}, {"delete": lead("system_exclusive", "1:1:0", channel=None, data=None)})
    held = two["store"].state["tracks"]["Lead"]
    assert [entry["text"] for entry in held["texts"]] == ["la"] and "kind" not in held["texts"][0] and not held.get("system_exclusive")


# --- tempo over a copied range ------------------------------------------------------------------------------------------


def set_marks(session, **sections: dict[str, Any]) -> None:
    payload(tool(session, "set_structure", {"sections": [{"name": name, **fields} for name, fields in sections.items()]}))


@pytest.mark.parametrize(("position", "at", "before"), [("1:1:0", 4 * BAR, []), ("3:1:0", 6 * BAR, [(4 * BAR, 140.0)])])
def test_an_arrival_and_a_jump_where_a_range_starts_move_as_the_two_events_they_are(two, position, at, before) -> None:
    """At a section's start and inside one, where a ramp would reach back to the mark before it."""
    set_marks(two, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 100}]}, B={"bpm": 140})
    assert [bpm for t, bpm in tempos(exported(two)) if t == 2 * BAR] == [60.0, 100.0]
    passage = {"section": "A", "in": "tempo_map", "from": "3:1:0", "to": "4:1:0"}
    made = patch(two, {"copy": passage, "to": {"section": "B", "position": position}}, {"delete": passage})
    assert (made["copied"], made["deleted"]) == (2, 2)
    assert tempos(exported(two)) == [(0, 96.0), *before, (at, 60.0), (at, 100.0)]  # nothing else is sent, before it either
    marks = payload(tool(two, "get_state", {"detail": "section", "section": "B"}))["tempo_map"]
    assert error(tool(two, "set_structure", {"sections": [{"name": "B", "tempo_map": marks}]}))["code"] == "NO_CHANGE"  # sent back as read
    there = {"section": "B", "in": "tempo_map", "position": position}
    patch(two, {"change": {**there, "bpm": 100}, "set": {"bpm": 110}})
    assert tempos(exported(two)) == [(0, 96.0), *before, (at, 60.0), (at, 110.0)]
    patch(two, {"delete": {**there, "ramp": True}})  # each is an item of its own
    assert tempos(exported(two)) == [(0, 96.0), *before, (at, 110.0)]


@pytest.mark.parametrize(("own", "opening"), [({}, 96.0), ({"bpm": 120}, 120.0)])
def test_a_copied_ramp_starts_where_it_is_put_from_the_tempo_it_started_from(two, own, opening) -> None:
    set_marks(two, A={**own, "tempo_map": [{"bar": 2, "bpm": 64, "ramp": True}]}, B={"bpm": 140})
    before = tempos(exported(two))
    made = patch(two, {"copy": {"section": "A", "in": "tempo_map", "from": "1:1:0", "to": "3:1:0"}, "to": {"section": "B", "position": "3:1:0"}})
    after, to = tempos(exported(two)), 6 * BAR
    assert made["copied"] == 2 and [row for row in after if row[0] < to] == before
    ramp = [(t - to, bpm) for t, bpm in after if t >= to]
    assert ramp == [row for row in before if row[0] <= BAR] and (ramp[0], ramp[-1]) == ((0, opening), (BAR, 64.0))


def test_an_arrival_alone_where_a_range_starts_is_a_mark_with_no_ramp(two) -> None:
    set_marks(two, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}]}, B={"bpm": 140})
    before = tempos(exported(two))
    patch(two, {"copy": {"section": "A", "in": "tempo_map", "from": "3:1:0", "to": "4:1:0"}, "to": {"section": "B", "position": "3:1:0"}})
    assert tempos(exported(two)) == [*before, (6 * BAR, 60.0)]
    assert two["store"].state["structure"]["sections"]["B"]["tempo_map"] == [{"bar": 3, "bpm": 60}]


def test_a_ramp_copied_up_to_a_section_border_sends_what_is_there_once(two) -> None:
    set_marks(two, A={"tempo_map": [{"bar": 2, "bpm": 90}, {"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 100}]})
    passage = [(t, bpm) for t, bpm in tempos(exported(two)) if BAR <= t]
    assert passage[-2:] == [(2 * BAR, 60.0), (2 * BAR, 100.0)]
    assert patch(two, {"copy": {"bars": "2-3", "in": "tempo_map"}, "to": {"section": "A", "position": "4:1:0"}})["copied"] == 3
    assert [(t - 2 * BAR, bpm) for t, bpm in tempos(exported(two)) if t >= 3 * BAR] == passage


C, D = 8 * BAR, 9 * BAR  # where the two sections of one bar start


@pytest.fixture
def four(two):
    """``two`` with C and D after it, one bar each: a copy of two bars to C crosses into D."""
    payload(tool(two, "set_structure", {"sections": [{"name": "C", "bars": 1}, {"name": "D", "bars": 1}], "order": ["A", "B", "C", "D"]}))
    return two


def marks_of(session, section: str) -> list[dict[str, Any]]:
    return session["store"].state["structure"]["sections"][section].get("tempo_map", [])


def passage(session, start: int, ticks: int = 2 * BAR) -> list[tuple[int, float]]:
    """Every tempo sent in a stretch of the song, by its ticks from the start of it, in the order of the file."""
    return [(t - start, bpm) for t, bpm in tempos(exported(session)) if start <= t < start + ticks]


def tempo_copy(bars: str, section: str, position: str = "1:1:0") -> dict[str, Any]:
    return {"copy": {"bars": bars, "in": "tempo_map"}, "to": {"section": section, "position": position}}


def test_an_arrival_copied_to_a_section_border_is_one_mark_there_and_in_a_copy_of_the_copy(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}]})
    source, ramp = passage(four, 0), [{"bar": 1, "bpm": 96}, {"bar": 2, "bpm": 60, "ramp": True}]
    assert patch(four, tempo_copy("1-2", "C"))["copied"] == 2
    assert (marks_of(four, "C"), marks_of(four, "D")) == (ramp, [])
    assert passage(four, C) == source and [bpm for t, bpm in source if t == BAR] == [60.0]
    patch(four, tempo_copy("9-10", "B"))
    assert marks_of(four, "B") == ramp and passage(four, 4 * BAR) == source


def test_an_arrival_with_none_of_its_ramp_goes_where_the_jump_after_it_goes(four) -> None:
    """Nothing before it moves to it, so where the copy crosses a border no section before supplies it."""
    set_marks(four, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 100}]})
    patch(four, tempo_copy("3", "B", "2:1:0"))
    pair = [{"bpm": 60, "ramp": True, "ticks": 0}, {"bpm": 100}]
    assert marks_of(four, "B") == [{"bar": 2, **mark} for mark in pair]
    assert patch(four, tempo_copy("5-6", "C"))["copied"] == 2
    assert (marks_of(four, "C"), marks_of(four, "D")) == ([], [{"bar": 1, **mark} for mark in pair])
    assert passage(four, C) == [(BAR, 60.0), (BAR, 100.0)]
    patch(four, tempo_copy("9-10", "B", "3:1:0"))
    assert marks_of(four, "B") == [{"bar": bar, **mark} for bar in (2, 4) for mark in pair]
    with opened(four["ws"]) as again:
        assert state_hash(again["store"].state) == state_hash(four["store"].state)


@pytest.mark.parametrize("jump", [100, 60])
def test_a_ramp_cut_by_the_range_keeps_its_arrival_beside_the_jump_however_it_is_copied(four, jump) -> None:
    """Into one section, across a border and as a section of its own; and two events written at one tempo stay two."""
    set_marks(four, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": jump}]})
    source = passage(four, BAR)
    assert source[-2:] == [(BAR, 60.0), (BAR, float(jump))]
    assert [patch(four, tempo_copy("2-3", section))["copied"] for section in ("B", "C")] == [3, 3]
    payload(tool(four, "set_structure", {"sections": [{"name": "E", "copy_of": "A", "copy_bars": [2, 3]}], "order": ["A", "B", "C", "D", "E"]}))
    cut = {"bar": 1, "from": [-BAR, 96], "to": [BAR, 60], "ticks": BAR}
    assert marks_of(four, "B") == marks_of(four, "E") == [cut, {"bar": 2, "bpm": 60, "ramp": True}, {"bar": 2, "bpm": jump}]
    assert (marks_of(four, "C"), marks_of(four, "D")) == ([cut, {"bar": 2, "bpm": 60, "ramp": True}], [{"bar": 1, "bpm": jump}])
    assert [passage(four, start) for start in (4 * BAR, C, 10 * BAR)] == [source] * 3
    there = {"section": "B", "in": "tempo_map", "position": "2:1:0"}
    patch(four, {"change": {**there, "ramp": True}, "set": {"bpm": 70}})  # each is an item of its own
    assert passage(four, 4 * BAR)[-2:] == [(BAR, 70.0), (BAR, float(jump))]
    patch(four, {"delete": {**there, "ramp": True}})
    assert passage(four, 4 * BAR)[-2:] == [(BAR, 60.0), (BAR, float(jump))]  # what the cut ramp itself arrives at


def test_what_a_cut_ramp_arrives_at_is_sent_before_a_jump_already_there(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}]}, B={"tempo_map": [{"bar": 2, "bpm": 100}]}, D={"bpm": 100})
    patch(four, tempo_copy("2", "B"), tempo_copy("2", "C"))
    assert passage(four, 4 * BAR) == passage(four, C) and passage(four, C)[-2:] == [(BAR, 60.0), (BAR, 100.0)]


def test_a_ramp_that_leaves_a_border_goes_on_from_the_arrival_there(four) -> None:
    """Cut by the end of the range, it opens with its first step: the section before sent the tempo it starts from."""
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}, {"bar": 4, "bpm": 120, "ramp": True}]})
    patch(four, tempo_copy("1-2", "C"))
    assert passage(four, C) == passage(four, 0)
    assert marks_of(four, "D") == [{"bar": 1, "tick": 120, "from": [-120, 60], "to": [2 * BAR - 120, 120], "ticks": BAR - 120}]


def test_a_section_with_its_own_tempo_takes_the_one_the_copy_arrives_with(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 120, "ramp": True}]}, D={"bpm": 140})
    source = [row for row in passage(four, 0, 3 * BAR) if row[0] > BAR]
    patch(four, tempo_copy("1-2", "C"))
    assert marks_of(four, "D") == [{"bar": 1, "bpm": 60, "ramp": True}, {"bar": 2, "bpm": 120, "ramp": True}]
    assert [row for row in passage(four, C, 3 * BAR) if row[0] >= BAR] == [(BAR, 60.0), (BAR, 60.0), *source]


def test_an_arrival_at_the_songs_end_lands_in_it_and_a_jump_there_does_not(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}]})
    patch(four, tempo_copy("1-2", "D"))
    assert tempos(exported(four))[-1] == (D + BAR, 60.0)
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}, {"bar": 2, "bpm": 100}]}, D={"tempo_map": []})
    assert refused(four, tempo_copy("1-2", "D"))["code"] == "BAD_POSITION"


def test_a_cut_ramp_whose_arrival_alone_plays_is_read_and_edited_by_that_part(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}, {"bar": 4, "bpm": 120, "ramp": True}]})
    patch(four, tempo_copy("1-2", "B"))
    rest = {"from": [0, 60], "to": [2 * BAR, 120], "ticks": BAR}
    assert marks_of(four, "B") == [{"bar": 1, "bpm": 96}, {"bar": 2, **rest, "ramp": True}]
    grown = passage(four, 4 * BAR)
    set_marks(four, B={"bars": 1})
    state = four["store"].state
    view = performed_view(state, nothing_held(state["revision"]), "5-6", conductor=True)
    items = view["written"]["items"]
    assert [items[row] for at, kind, _, row in view["sent"]["messages"] if (at, kind) == ("6:1:0", "set_tempo")] == [items[1]]
    at, target, holds, kept = items[1]  # where it is sent, and what of it is not
    assert (at, target, holds) == ("6:1:0", {"section": "B", "in": "tempo_map", "position": "2:1:0"}, {**rest, "ramp": True}) and "not played" in kept
    patch(four, tempo_copy("5", "C"))  # a range has what plays of it
    assert marks_of(four, "C") == [{"bar": 1, "bpm": 96}, {"bar": 2, "bpm": 60, "ramp": True}]
    set_marks(four, B={"bars": 4})
    assert passage(four, 4 * BAR) == grown  # what was kept plays again
    set_marks(four, B={"bars": 1})
    made = patch(four, {"delete": {"bars": "5", "in": "tempo_map"}})
    assert (made["changed"], made["deleted"]) == (1, 1) and passage(four, 4 * BAR, BAR) == []
    assert marks_of(four, "B") == [{"bar": 2, **rest}]


@pytest.mark.parametrize("field", [{"bpm": 60}, {"ramp": True}])
@pytest.mark.parametrize(("position", "made"), [("3:1:0", {"bar": 3, "bpm": 60}), ("1:1:0", {"bar": 1, "bpm": 60, "ramp": True})])
def test_a_field_picks_the_arrival_where_a_range_starts_without_its_ramp_or_the_jump(two, field, position, made) -> None:
    set_marks(two, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}, {"bar": 3, "bpm": 100}]}, B={"bpm": 140})
    start = 4 * BAR + (made["bar"] - 1) * BAR
    before = [row for row in tempos(exported(two)) if row[0] < start]
    passed = {"section": "A", "in": "tempo_map", "from": "3:1:0", "to": "4:1:0"}
    assert patch(two, {"copy": {**passed, **field}, "to": {"section": "B", "position": position}})["copied"] == 1
    assert marks_of(two, "B") == [made]
    assert tempos(exported(two)) == [*before, (start, 60.0)]  # what comes before the copy is as it was


def test_a_field_narrows_a_copied_range_to_marks_and_the_ramps_that_arrive_at_them(four) -> None:
    """The ramp plays as it did, from the tempo it started at, in one section and over a border; no mark left out comes along."""
    set_marks(four, A={"tempo_map": [{"bar": 1, "beat": 3, "bpm": 90}, {"bar": 2, "beat": 3, "bpm": 60, "ramp": True}, {"bar": 2, "beat": 3, "bpm": 100}]}, B={"bpm": 140})
    ramp = [row for row in passage(four, 0) if BAR // 2 <= row[0]][:-1]
    assert ramp[0] == (BAR // 2, 90.0) and ramp[-1] == (3 * BAR // 2, 60.0)
    narrowed = {"bars": "1-2", "in": "tempo_map", "ramp": True}
    patch(four, {"copy": narrowed, "to": {"section": "B", "position": "1:1:0"}}, {"copy": narrowed, "to": {"section": "C", "position": "1:1:0"}})
    cut = {"bar": 1, "beat": 3, "from": [0, 90], "to": [BAR, 60], "ticks": BAR}
    assert marks_of(four, "B") == [cut, {"bar": 2, "beat": 3, "bpm": 60, "ramp": True}]
    assert passage(four, 4 * BAR) == [(0, 140.0), *ramp] and passage(four, C) == ramp
    # the copy, whose ramp is a cut ramp, narrowed the same way gives the same again
    patch(four, {"copy": {**narrowed, "bars": "5-6", "bpm": 60}, "to": {"section": "B", "position": "3:1:0"}})
    assert passage(four, 6 * BAR) == ramp
    # the jump alone brings no part of the ramp before it
    set_marks(four, B={"tempo_map": []})
    assert patch(four, {"copy": {"bars": "1-2", "in": "tempo_map", "bpm": 100}, "to": {"section": "B", "position": "1:1:0"}})["copied"] == 1
    assert marks_of(four, "B") == [{"bar": 2, "beat": 3, "bpm": 100}]


def test_a_ramp_that_leaves_a_jump_left_out_starts_at_its_tempo_at_a_border_too(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 2, "bpm": 60, "ramp": True}, {"bar": 2, "bpm": 100}, {"bar": 3, "bpm": 80, "ramp": True}]})
    source = passage(four, 0, 3 * BAR)
    patch(four, {"copy": {"bars": "1-3", "in": "tempo_map", "ramp": True}, "to": {"section": "B", "position": "4:1:0"}})
    assert marks_of(four, "B") == [{"bar": 4, "bpm": 96}, {"bar": 5, "bpm": 60, "ramp": True}]
    assert marks_of(four, "C") == [{"bar": 1, "from": [0, 100], "to": [BAR, 80], "ticks": BAR}, {"bar": 2, "bpm": 80, "ramp": True}]
    assert passage(four, 7 * BAR, 3 * BAR) == source


def test_an_arrival_left_out_at_a_section_border_is_not_what_a_copied_ramp_starts_from(four) -> None:
    set_marks(four, A={"tempo_map": [{"bar": 5, "bpm": 60, "ramp": True}]}, B={"tempo_map": [{"bar": 2, "bpm": 80, "ramp": True}]})
    ramp = passage(four, 4 * BAR, BAR + 1)
    before = passage(four, 0, 6 * BAR)
    patch(four, {"copy": {"bars": "4-6", "in": "tempo_map", "bpm": 80}, "to": {"section": "B", "position": "3:1:0"}})
    assert passage(four, 0, 6 * BAR) == before
    assert passage(four, 7 * BAR, BAR + 1) == ramp == [(0, 60.0), *ramp[1:]]


def test_one_ramp_named_by_its_position_is_copied_as_written(two) -> None:
    """It ramps from what is before it at the destination, as the guide says, unlike the same mark in a range."""
    set_marks(two, A={"tempo_map": [{"bar": 3, "bpm": 60, "ramp": True}]}, B={"bpm": 140})
    patch(two, {"copy": {"section": "A", "in": "tempo_map", "position": "3:1:0"}, "to": {"section": "B", "position": "3:1:0"}})
    assert marks_of(two, "B") == [{"bar": 3, "bpm": 60, "ramp": True}] and (5 * BAR, 100.0) in tempos(exported(two))


# --- who may --------------------------------------------------------------------------------------------------------------


def test_each_thing_is_edited_by_who_may_write_it_whole_and_a_copy_only_reads_its_source(two) -> None:
    write(two, "Bass", "A", [note("1:1:0", "C2")])
    store = two["store"]
    set_track(store, "human", "Bass", owner="human")
    theirs = {"track": "Bass", "section": "A", "in": "notes", "position": "1:1:0"}
    assert refused(two, GOOD, {"delete": theirs})["code"] == "NOT_OWNER"
    assert refused(two, {"copy": E4, "to": {"track": "Bass", "section": "A", "position": "2:1:0"}})["code"] == "NOT_OWNER"
    patch(two, {"copy": theirs, "to": {"track": "Lead", "section": "B", "position": "1:1:0"}})
    assert placed(two, section="B") == [("1:1:0", "C2")]
    payload(tool(two, "set_song_info", {"markers": [{"section": "A", "bar": 1, "text": "go"}]}))
    store.append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    set_track(store, "human", "Lead", owner="ai.second")
    store.append("ai.second", "midi_patched", {"edits": [GOOD]})  # a player's own track
    for edit in ({"delete": {"section": "A", "in": "markers", "position": "1:1:0"}}, {"delete": theirs}):
        with pytest.raises(BandroomError) as told:
            store.append("ai.second", "midi_patched", {"edits": [edit]})
        assert told.value.code == ("NOT_MAIN" if "track" not in edit["delete"] else "NOT_OWNER")
