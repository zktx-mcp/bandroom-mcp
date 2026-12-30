"""A track's own mix settings and pitch-bend range, from the tools to the MIDI bytes; the person's mix of instrument and
vocal tracks in the studio, and where the studio is told the song holds a track's mix level."""

from __future__ import annotations

import pytest

from bandroom.core.state import state_hash
from bandroom.errors import BandroomError
from bandroom.export.mix import mix_for
from bandroom.midi.numbers import CHORUS, PAN, REVERB, VOLUME

from .conftest import error, payload, post, serving, studio_song, tool
from .midi_view import exported, track

NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 1440, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))


def messages(song, index=1) -> list:
    return track(exported(song), index, meta=False)


def at_start(song, track=1) -> dict[int, int]:
    return {m.control: m.value for t, m in messages(song, track) if t == 0 and m.type == "control_change" and m.control not in (0, 32)}  # mix, not the bank select


def test_a_track_plays_with_its_own_mix(empty) -> None:
    build(empty)
    made = payload(tool(empty, "create_track", {"track": "Strings", "instrument": "String Ensemble 1", "mix": {"volume": 78, "pan": 40}}))
    # What it plays with: its own volume and pan, the instrument's reverb, no chorus.
    strings = mix_for({"program": 48, "general_midi": True})
    assert made["mix"] == {"volume": 78, "pan": 40, "reverb": strings.reverb, "chorus": 0, "delay": 0} and made["own_mix"] == ["pan", "volume"]
    assert at_start(empty) == {VOLUME: 78, PAN: 40, REVERB: strings.reverb}
    changed = payload(tool(empty, "set_track", {"track": "Strings", "mix": {"reverb": 90, "chorus": 24}}))
    assert changed["mix"] == {"volume": 78, "pan": 40, "reverb": 90, "chorus": 24, "delay": 0}
    assert at_start(empty) == {VOLUME: 78, PAN: 40, REVERB: 90, CHORUS: 24}
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Strings"}))["mix"] == changed["mix"]
    # null gives a setting back to the instrument's default; the others stay.
    back = payload(tool(empty, "set_track", {"track": "Strings", "mix": {"pan": None, "chorus": None}}))
    assert back["mix"] == {"volume": 78, "pan": strings.pan, "reverb": 90, "chorus": 0, "delay": 0} and back["own_mix"] == ["reverb", "volume"]
    assert at_start(empty) == {VOLUME: 78, PAN: strings.pan, REVERB: 90}


def test_a_track_without_its_own_settings_plays_its_instruments(empty) -> None:
    build(empty)
    assert payload(tool(empty, "create_track", {"track": "Piano", "instrument": 0}))["own_mix"] == []
    before = state_hash(empty["store"].state)
    assert error(tool(empty, "set_track", {"track": "Piano", "mix": {"volume": None}}))["code"] == "NO_CHANGE"  # already the instrument's
    assert state_hash(empty["store"].state) == before
    # The standard range written is a range of the track's own: it is sent, over what another track gave the channel.
    ranges = lambda: [m.value for _, m in messages(empty) if m.type == "control_change" and m.control == 6]  # noqa: E731
    read = lambda: payload(tool(empty, "get_state", {"detail": "track", "track": "Piano"}))  # noqa: E731
    assert ranges() == [] and "bend_range" not in read()
    assert payload(tool(empty, "set_track", {"track": "Piano", "bend_range": 2}))["bend_range"] == read()["bend_range"] == 2 and ranges() == [2]
    assert error(tool(empty, "set_track", {"track": "Piano", "bend_range": 2}))["code"] == "NO_CHANGE"
    payload(tool(empty, "set_track", {"track": "Piano", "unset": ["bend_range"]}))  # and it is taken away again
    assert ranges() == [] and "bend_range" not in read()


def test_a_mix_curve_leaves_its_last_value_where_it_ends(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Pad", "instrument": "Pad 2 (warm)", "mix": {"volume": 60}}))
    fade = {"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [{"controller": "volume", "points": [["1:1:0", 60], ["2:4:0", 10]]}]}
    payload(tool(empty, "write_clips", {"track": "Pad", "clips": [fade, {"section": "B", "kind": "notes", "notes": [NOTE]}]}))
    volume = [(t, m.value) for t, m in messages(empty) if m.type == "control_change" and m.control == VOLUME]
    assert volume[0] == (0, 60) and volume[-1] == (1920 + 3 * 480, 10)  # and nothing at B's start: it plays at 10 on


def test_bend_range_widens_bends_and_is_sent_to_the_synth(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    dive = {"section": "A", "kind": "notes", "notes": [NOTE], "bend": [{"points": [["1:1:0", 0], ["1:3:0", -7]]}]}
    too_wide = error(tool(empty, "write_clips", {"track": "Lead", "clips": [dive]}))
    assert (too_wide["code"], too_wide["where"]) == ("BEND_TOO_WIDE", "Lead@A.bend[0]")
    assert "set_track" in too_wide["hint"] and "bend_range" in too_wide["hint"]  # how to widen it
    widened = payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 12}))["bend_range"]
    assert widened == 12 and type(widened) is int  # a number is recorded as it was sent
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [dive]}))
    events = messages(empty)
    # Registered parameter 0 (bend range): select, 12 semitones, 0 cents, deselect; in this order, with nothing between
    # them, before the first bend.
    setup = [(m.control, m.value) if m.type == "control_change" else m.type for t, m in events if t == 0]
    first = setup.index((101, 0))
    assert setup[first:first + 6] == [(101, 0), (100, 0), (6, 12), (38, 0), (101, 127), (100, 127)]
    assert setup.count((101, 0)) == 1 and first + 6 <= setup.index("pitchwheel")
    bends = [m.pitch for t, m in events if m.type == "pitchwheel"]
    assert bends[0] == 0 and bends[-1] == round(-7 / 12 * 8192)
    # The range cannot shrink below a bend that is already written.
    err = error(tool(empty, "set_track", {"track": "Lead", "bend_range": 5}))
    assert err["code"] == "BEND_TOO_WIDE" and "Lead@A" in err["message"]
    assert payload(tool(empty, "set_track", {"track": "Lead", "bend_range": 7}))["bend_range"] == 7
    gone = error(tool(empty, "set_track", {"track": "Lead", "unset": ["bend_range"]}))  # nor go, which leaves 2 semitones
    assert (gone["code"], gone["where"]) == ("BEND_TOO_WIDE", "bend_range") and "Lead@A" in gone["message"]


def test_any_bend_range_a_midi_file_sets_is_sent(empty) -> None:
    """RPN 0 carries semitones (MSB, 0-127) and cents (LSB): 48 is the usual range of MPE notes; 0 turns bending off."""
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin", "bend_range": 48.5}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": [{"points": [["1:1:0", 0], ["2:1:0", 36]]}]}]}))
    rpn = [(m.control, m.value) for t, m in messages(empty) if t == 0 and m.type == "control_change" and m.control in (6, 38)][:2]
    assert rpn == [(6, 48), (38, 50)]
    assert max(m.pitch for _, m in messages(empty) if m.type == "pitchwheel") == round(36 / 48.5 * 8192)
    assert error(tool(empty, "set_track", {"track": "Lead", "bend_range": 0}))["code"] == "BEND_TOO_WIDE"  # the bend is written
    payload(tool(empty, "create_track", {"track": "Flat", "instrument": "Flute", "bend_range": 0}))
    payload(tool(empty, "write_clips", {"track": "Flat", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": [{"points": [["1:1:0", 0]]}]}]}))
    assert error(tool(empty, "write_clips", {"track": "Flat", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": [{"points": [["1:1:0", 0.5]]}]}]}))["code"] == "BEND_TOO_WIDE"


@pytest.mark.usefixtures("engine_not_run")
def test_the_person_mixes_instrument_and_vocal_tracks_in_one_change(song, studio) -> None:
    # the vocal track verse1 follows the Piano, the main agent's track: the person links its volume with both instrument
    # tracks' and moves them in one change, as the Mix view sends it, each by its row's id: the Piano (the highest of the
    # levels picked at, 100) moved to 40, so each track at 0.4 of its own (the Drums 96 → 38, verse1 100 → 40), its
    # volume alone
    melody = payload(tool(song, "get_state", {"detail": "melody", "track": "Piano"}))["melody"]
    payload(tool(song, "create_track", {"track": "verse1", "kind": "vocal"}))
    payload(tool(song, "write_lyrics", {"track": "verse1", "text": "La\n", "fit": {"track": "Piano", "melody": melody, "syllables": [[3, [1]]]}}))
    shown = studio_song(studio)
    piano, drums = shown["tracks"]
    [verse1] = shown["vocals"]
    assert (piano["mix"]["volume"], drums["mix"]["volume"], verse1["mix"]["volume"]) == (100, 96, 100)
    status, answer = post(studio, "/api/mix", {"tracks": {str(piano["id"]): {"volume": 40}, str(drums["id"]): {"volume": 38}, str(verse1["id"]): {"volume": 40}}})
    assert status == 200, answer
    assert answer["tracks"]["Piano"]["mix"]["volume"] == 40 and answer["tracks"]["Drums"]["own_mix"] == ["volume"]
    mixed = {"volume": 40, "pan": 64, "reverb": 40, "chorus": 0, "delay": 0}  # its own defaults, not its guide's
    assert answer["tracks"]["verse1"] == {"mix": mixed, "own_mix": ["volume"]}
    change, = [c for c in payload(tool(song, "get_history"))["changes"] if c["type"] == "mix_set"]
    assert (change["author"], change["target"]) == ("human", "tracks Piano, Drums, verse1")
    # what the AI reads: the mix heard, and the fit still current (the mix is not part of what is sung)
    read = payload(tool(song, "get_state", {"detail": "lyrics", "track": "verse1"}))
    assert (read["mix"], read["own_mix"], read["state"]) == (mixed, ["volume"], "current")
    again = studio_song(studio)
    assert [t["mix"]["volume"] for t in again["tracks"]] == [40, 38]
    assert [v["mix"] for v in again["vocals"]] == [mixed]
    # its sends move as an instrument track's do, in one change with them; a 0 the person sets is a level of its own
    status, answer = post(studio, "/api/mix", {"tracks": {str(piano["id"]): {"delay": 20}, str(verse1["id"]): {"reverb": 0, "delay": 90}}})
    assert status == 200, answer
    assert answer["tracks"]["verse1"] == {"mix": {**mixed, "reverb": 0, "delay": 90}, "own_mix": ["delay", "reverb", "volume"]}
    # a level that is none refuses the whole change
    revision = song["store"].latest_revision()
    status, refused = post(studio, "/api/mix", {"tracks": {str(piano["id"]): {"volume": 50}, str(verse1["id"]): {"chorus": 128}}})
    assert (status, refused["error"]["code"], song["store"].latest_revision()) == (400, "BAD_MIX", revision)


def test_only_the_person_mixes_several_parts_in_one_change(song) -> None:
    revision = song["store"].latest_revision()
    with pytest.raises(BandroomError) as refused:
        song["store"].append("ai.main", "mix_set", {"tracks": {"Piano": {"volume": 40}}})  # the main agent too
    assert refused.value.code == "FORBIDDEN"
    assert song["store"].latest_revision() == revision


@pytest.mark.usefixtures("engine_not_run")
def test_a_mix_finds_each_track_by_the_id_of_the_row_the_person_saw(song, studio) -> None:
    piano = studio_song(studio)["tracks"][0]
    payload(tool(song, "set_track", {"track": "Piano", "new_name": "Keys"}))  # renamed after the page read the song
    status, answer = post(studio, "/api/mix", {"tracks": {str(piano["id"]): {"volume": 50}}})
    assert status == 200 and answer["tracks"]["Keys"]["mix"]["volume"] == 50
    revision = song["store"].latest_revision()
    for body, code in (
        ({"tracks": {str(piano["id"]): {"volume": 50}}}, "NO_CHANGE"),  # the level it has already
        ({"tracks": {str(piano["id"]): {"volume": 128}}}, "BAD_MIX"),
        ({"tracks": {"Keys": {"volume": 10}}}, "BAD_ARGUMENT"),  # a name, not the row's id
    ):
        status, refused = post(studio, "/api/mix", body)
        assert (status, refused["error"]["code"]) == (400, code), body
    assert song["store"].latest_revision() == revision


@pytest.mark.usefixtures("engine_not_run")
def test_the_studio_is_told_where_the_song_holds_a_tracks_mix_level(empty) -> None:
    # A volume curve that starts on beat 2: the track's mix holds up to it, and the curve's value from there on.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}], "order": ["A", "B"]}))
    payload(tool(empty, "create_track", {"track": "Keys", "instrument": 0, "mix": {"volume": 60}}))
    dip = {"controller": "volume", "shape": "step", "points": [["1:2:0", 30]]}

    def volumes(studio, points):
        payload(tool(empty, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], "controllers": [{**dip, "points": points}]}]}))
        song = studio_song(studio)
        keys = song["tracks"][0]["id"]
        held = {m["tick"]: (m["data"][2], m.get("mix", False)) for m in song["playback"]["schedule"]["messages"]
                if m["origin"] == keys and m["data"][0] & 0xF0 == 0xB0 and m["data"][1] == VOLUME}
        return song["playback"], held

    with serving(empty["ws"], empty["store"]) as studio:
        before, held = volumes(studio, dip["points"])
        assert held == {0: (60, True), 480: (30, False)}
        # a point where the mix level was, at its value: the curve's level there from now on, not the mix's, so
        # another performance
        after, held = volumes(studio, [["1:1:0", 60], *dip["points"]])
        assert held == {0: (60, False), 480: (30, False)}
        assert after["performance"] != before["performance"]


def test_wrong_settings_are_refused(empty) -> None:
    build(empty)
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Violin"}))
    revision = empty["store"].latest_revision()
    for args, code, where in (
        ({"mix": {"volume": 128}}, "BAD_MIX", "mix.volume"),
        ({"mix": {"loudness": 90}}, "BAD_MIX", "mix"),
        ({"bend_range": -1}, "BAD_BEND_RANGE", "bend_range"),
        ({"bend_range": 128}, "BAD_BEND_RANGE", "bend_range"),  # RPN 0 holds up to 127 semitones 99 cents
        ({"bend_range": 2.004}, "BAD_BEND_RANGE", "bend_range"),  # finer than a cent: the file could not send it
        ({"bend_range": 2.000000001}, "BAD_BEND_RANGE", "bend_range"),
        ({"bend_range": 1e-9}, "BAD_BEND_RANGE", "bend_range"),
    ):
        err = error(tool(empty, "set_track", {"track": "Lead", **args}))
        assert (err["code"], err["where"]) == (code, where)
    assert error(tool(empty, "create_track", {"track": "Bass", "instrument": 33, "mix": {"pan": -1}}))["code"] == "BAD_MIX"
    assert empty["store"].latest_revision() == revision and "gm.electric_bass_finger" not in empty["store"].state["library"]
