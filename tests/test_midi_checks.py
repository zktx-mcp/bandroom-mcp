"""What the MIDI check tells from the messages alone (``core.checks``), without an engine run: overlaps, notes the song's end
cuts, system exclusive as it is framed, resets, and what General MIDI does not take. What the synthesizer's run tells is
checked where it runs (``tests/waiting/checks.py``)."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom.core.checks import BY_ENGINE, BY_MESSAGES, SHOWN, midi_checks
from bandroom.errors import BandroomError
from bandroom.export.system_exclusive import gs_checksum, gs_data

from .conftest import payload, tool

NOT_RUN = BandroomError("ENGINE_FAILED", "The engine is not run in this test")


@pytest.fixture
def one(empty):
    """A section of four bars, and a piano with nothing written."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Keys", "instrument": 0}))
    return empty


def write(session, notes: list[dict[str, Any]], track: str = "Keys", **curves: Any) -> None:
    payload(tool(session, "write_clips", {"track": track, "clips": [{"section": "A", "kind": "notes", "notes": notes, **curves}]}))


def note(position: str, pitch: Any = "C4", duration: Any = "4n", **more: Any) -> dict[str, Any]:
    return {"position": position, "pitch": pitch, "duration": duration, **more}


def checked(session, **asked: Any) -> dict[str, Any]:
    return midi_checks(session["store"].state, NOT_RUN, (), **asked)


def findings(session, **asked: Any) -> dict[str, Any]:
    return checked(session, **asked)["findings"]


def exclusive(session, bar: int, data: list[int]) -> None:
    payload(tool(session, "set_song_info", {"system_exclusive": [{"section": "A", "bar": bar, "data": data}]}))


def test_without_an_engine_run_the_answer_says_what_was_not_looked_for(one) -> None:
    told = checked(one)
    assert told["findings"] == {} and told["checked"] == list(BY_MESSAGES)
    assert told["not_checked"]["kinds"] == list(BY_ENGINE) and told["not_checked"]["why"]["code"] == "ENGINE_FAILED"


def test_a_note_that_starts_while_its_key_is_held_names_both_and_the_target_can_be_edited(one) -> None:
    # E4 is played again just as it ends, and the C4 of channel 3 is another receiver's key: neither overlaps.
    write(one, [note("1:1:0", duration="2n"), note("1:2:0"), note("1:1:0", "E4"), note("1:2:0", "E4"), note("1:2:120", channel=3)])
    found = findings(one)
    assert set(found) == {"overlap"} and found["overlap"]["count"] == 1
    row, = found["overlap"]["found"]
    assert (row["at"], row["item"]["position"], row["holds"]["at"], row["holds"]["item"]["position"]) == ("1:2:0", "1:2:0", "1:1:0", "1:1:0")
    payload(tool(one, "patch_midi", {"edits": [{"delete": row["item"]}]}))
    assert findings(one) == {}


def test_tracks_on_one_channel_overlap_and_on_two_do_not_and_bars_and_track_narrow_the_answer(one) -> None:
    for name in ("Echo", "Far"):
        payload(tool(one, "create_track", {"track": name, "instrument": 0, **({"port": 1, "channel": 1} if name == "Echo" else {"port": 2, "channel": 1})}))
    for name in ("Keys", "Echo", "Far"):
        write(one, [note("3:1:0", duration="1n"), note("1:1:0")] if name != "Echo" else [note("3:2:0")], name)
    overlap = findings(one)["overlap"]
    assert overlap["count"] == 1 and {overlap["found"][0]["item"]["track"], overlap["found"][0]["holds"]["item"]["track"]} == {"Keys", "Echo"}
    assert "overlap" in findings(one, bars="3") and findings(one, bars="1-2") == {}
    assert "overlap" in findings(one, track="Echo") and findings(one, track="Far") == {}


def test_every_finding_is_counted_and_the_first_are_listed(one) -> None:
    write(one, [note(f"{bar}:{beat}:{tick}", duration=300) for bar in (1, 2) for beat in range(1, 5) for tick in (0, 240)])
    overlap = findings(one)["overlap"]
    assert (overlap["count"], len(overlap["found"])) == (15, 15)
    write(one, [note(f"{bar}:{beat}:{tick}", duration=300) for bar in range(1, 5) for beat in range(1, 5) for tick in (0, 240)])
    overlap = findings(one)["overlap"]
    assert (overlap["count"], len(overlap["found"])) == (31, SHOWN) and [row["at"] for row in overlap["found"][:2]] == ["1:1:240", "1:2:0"]
    rest = findings(one, first=overlap["next"])["overlap"]  # and the others from there
    assert (rest["count"], len(rest["found"]), rest["found"][-1]["at"]) == (31, 31 - SHOWN, "4:4:240") and "next" not in rest
    assert not {row["at"] for row in overlap["found"]} & {row["at"] for row in rest["found"]}
    for wrong in (0, "2", 1.5):
        with pytest.raises(BandroomError) as told:
            checked(one, first=wrong)
        assert (told.value.code, told.value.where) == ("BAD_ARGUMENT", "first")


def test_a_note_written_past_the_songs_end_says_how_much_is_cut(one) -> None:
    write(one, [note("4:4:0", duration="1n"), note("4:4:0", "E4")])
    cut = findings(one)["cut_at_song_end"]
    assert cut["count"] == 1 and (cut["found"][0]["at"], cut["found"][0]["ticks_cut"]) == ("4:4:0", 3 * 480)
    write(one, [note("2:4:0", duration=6 * 1920)])
    assert [bar for bar in range(1, 5) if "cut_at_song_end" in findings(one, bars=str(bar))] == [2, 4]  # where it starts and where it is cut


REQUEST = [0x40, 0x01, 0x30, 0x00, 0x00, 0x01]  # a GS data request: an address, then a size of three bytes
ASTRAY = [0x40, 0x11, 0x18, 0x00, 0x00, 0x01]  # one that starts in the middle of a part's parameter


@pytest.mark.parametrize(("data", "kind", "says"), [
    (gs_data((0x40, 0x11, 0x15), 1), None, {}),
    ([*gs_data((0x40, 0x11, 0x15), 1)[:-1], 0x00], "bad_checksum", {"checksum": "00", "bytes_make": "19"}),
    ([0x41, 0x05, *gs_data((0x40, 0x11, 0x15), 1)[2:-1], 0x00], "bad_checksum", {"checksum": "00", "bytes_make": "19"}),  # whatever device it is for
    ([0x41, 0x10, 0x42, 0x11, *REQUEST, gs_checksum(REQUEST)], None, {}),
    ([0x41, 0x10, 0x42, 0x11, *REQUEST, 0x00], "bad_checksum", {"checksum": "00", "bytes_make": f"{gs_checksum(REQUEST):02X}"}),
    (gs_data((0x40, 0x11, 0x18), 1), "unknown_part_address", {"address": "40 11 18"}),  # the second byte of a longer parameter
    (gs_data((0x50, 0x11, 0x18), 1), "unknown_part_address", {"address": "50 11 18"}),  # the same of block B
    ([0x41, 0x10, 0x42, 0x11, *ASTRAY, gs_checksum(ASTRAY)], "unknown_part_address", {"address": "40 11 18"}),  # asked for, not set
    ([0x7D, 0x01, 0x02], None, {}),  # another maker's own
])
def test_system_exclusive_is_read_as_its_bytes_are_framed(one, data, kind, says) -> None:
    exclusive(one, 2, data)
    found = findings(one)
    assert set(found) == ({kind} if kind else set())
    if kind:
        row, = found[kind]["found"]
        assert (row["at"], row["item"]) == ("2:1:0", {"section": "A", "in": "system_exclusive", "position": "2:1:0"}) and {name: row[name] for name in says} == says


@pytest.mark.parametrize("instruments", [True, False])
def test_every_reset_but_the_one_at_the_songs_start_is_told_whatever_else_is_sent(one, instruments) -> None:
    if not instruments:
        payload(tool(one, "delete_track", {"track": "Keys"}))  # nothing but the resets is sent
    for sent, told in (([(1, "gm_on")], []), ([(3, "gm2_on")], [("3:1:0", "gm2")]), ([(1, "gm_on"), (1, "gs_reset")], [("1:1:0", "gs")]),
                       ([(1, "gs_reset"), (4, "gs_reset")], [("4:1:0", "gs")])):
        payload(tool(one, "set_song_info", {"system_exclusive": [{"section": "A", "bar": bar, "message": name} for bar, name in sent]}))
        assert [(row["at"], row["system"]) for row in findings(one).get("reset", {"found": []})["found"]] == told, sent


def test_a_reset_at_the_songs_start_is_told_when_it_undoes_a_message_before_it(one) -> None:
    before = {"section": "A", "bar": 1, "data": gs_data((0x40, 0x01, 0x30), 1)}
    payload(tool(one, "set_song_info", {"system_exclusive": [before, {"section": "A", "bar": 1, "message": "gs_reset"}]}))
    row, = findings(one)["reset"]["found"]
    assert (row["at"], row["system"], row["item"]["nth"]) == ("1:1:0", "gs", 2)


def test_a_curve_told_as_one_is_told_in_the_bars_asked_by_what_it_sends_there(one) -> None:
    payload(tool(one, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "gm_on"}]}))
    write(one, [], parameters=[{"nrpn": [1, 8], "points": [["2:1:0", 60], ["3:1:0", 70]]}])
    whole, = findings(one)["not_taken"]["found"]
    there, = findings(one, bars="3")["not_taken"]["found"]
    assert (whole["at"], there["at"], there["item"]["position"]) == ("2:1:0", "3:1:0", "3:1:0") and there["messages"] < whole["messages"]
    assert findings(one, bars="4") == {}


def test_general_midi_takes_no_gs_messages_and_plays_drums_on_channel_10_alone(one) -> None:
    for name in ("Drums", "Kit"):
        payload(tool(one, "create_track", {"track": name, "instrument": "drums"}))
        write(one, [note("1:1:0", 36), note("2:1:0", 36)], name)
    write(one, [note("1:1:0")], parameters=[{"nrpn": [1, 8], "points": [["2:1:0", 60], ["3:1:0", 70]]}])
    assert findings(one) == {}  # as GS, the second kit is made a drum part and the NRPNs are taken
    payload(tool(one, "set_song_info", {"system_exclusive": [{"section": "A", "bar": 1, "message": "gm_on"}]}))
    found = findings(one)
    assert set(found) == {"not_taken", "drum_channel"}
    row, = found["drum_channel"]["found"]  # once for the track, not for each note
    assert row["item"]["track"] == "Kit" and row["channel"] != 10 and "drum kit" in row["plays"]
    said = {row["message"]: row for row in found["not_taken"]["found"]}
    assert set(said) == {"GS or XG system exclusive", "non-registered parameter"} and found["not_taken"]["count"] == 2  # the curve once, not each value
    assert said["GS or XG system exclusive"]["track"] == "Kit" and isinstance(said["GS or XG system exclusive"]["item"], str)  # no item: what makes it a drum part
    assert (said["non-registered parameter"]["item"]["in"], said["non-registered parameter"]["item"]["position"]) == ("parameters", "2:1:0")
