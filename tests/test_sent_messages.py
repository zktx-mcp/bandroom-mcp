"""What each track of the file sends, message by message: single channel messages, their order at one tick, names and texts,
where each track ends, and the read that gives all of it back."""

from __future__ import annotations

from typing import Any

import pytest

from bandroom.core import views
from bandroom.export.smf import export_bytes
from bandroom.midi.read import TEXT_FIELDS, text_of, with_ports

from .conftest import error, nothing_held, payload, tool
from .midi_view import exported, named, track

BAR = 1920
B1 = {"section": "B", "bar": 1}


@pytest.fixture
def two(empty):
    """A (bars 1-2) and B (bars 3-4), a lead with a note in each and a bass with one in A."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    for name, instrument, sections in (("Lead", "Flute", ("A", "B")), ("Bass", "Acoustic Bass", ("A",))):
        payload(tool(empty, "create_track", {"track": name, "instrument": instrument}))
        payload(tool(empty, "write_clips", {"track": name, "clips": [{"section": section, "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n"}]} for section in sections]}))
    return empty


def sent(session, bars: str, **whose: Any) -> dict[str, Any]:
    """What the performed read gives of the messages a track (or the conductor) sends in those bars."""
    state = session["store"].state
    return views.performed_view(state, nothing_held(state["revision"]), bars, **whose)["sent"]


def ends(session) -> list[int]:
    """Where each track of the file ends: the conductor, Lead and Bass."""
    midi = exported(session)
    return [track(midi, i)[-1][0] for i in range(midi.track_count)]


# --- channel messages -------------------------------------------------------------------------------------------------


def test_single_channel_messages_go_out_as_written_and_read_back(two) -> None:
    written = [
        {**B1, "controller": 0, "value": 1, "program_name": "Pipes"}, {**B1, "program": 19}, {**B1, "controller": 101, "value": 0}, {**B1, "controller": 100, "value": 0},
        {**B1, "controller": 6, "value": 12}, {**B1, "beat": 2, "pitch_bend": -8192},
    ]
    done = payload(tool(two, "set_track", {"track": "Lead", "channel_messages": written}))
    assert done["channel_messages"] == written
    read = sent(two, "3", track="Lead")
    assert (read["track"], read["end"]) == ("Lead", "5:1:0")
    there = {"port": 1, "channel": 1}  # counted from 1, as they are written
    # and last the row of the written item each comes from: the note, then the entries in the order they are placed
    assert read["messages"] == [
        ["3:1:0", "program_name", {"name": "Pipes", "port": 1}, 1], ["3:1:0", "control_change", {"control": 0, "value": 1, **there}, 1], ["3:1:0", "program_change", {"program": 19, **there}, 2],
        ["3:1:0", "control_change", {"control": 101, "value": 0, **there}, 3], ["3:1:0", "control_change", {"control": 100, "value": 0, **there}, 4], ["3:1:0", "control_change", {"control": 6, "value": 12, **there}, 5],
        ["3:1:0", "note_on", {"note": 60, "velocity": 90, **there}, 0], ["3:2:0", "pitchwheel", {"pitch": -8192, **there}, 6], ["3:2:0", "note_off", {"note": 60, "velocity": 64, **there}, 0],
    ]  # fmt: skip
    payload(tool(two, "set_track", {"track": "Lead", "unset": ["channel_messages"]}))
    assert [kind for _, kind, *_ in sent(two, "3", track="Lead")["messages"]] == ["note_on", "note_off"]


@pytest.mark.parametrize("entry, where", [
    ({"controller": 7, "value": 1}, ".controller"),  # a clip's curve
    ({"controller": 123, "value": 0}, ".controller"),  # a mode message
    ({"controller": 0}, ".value"),
    ({"program": 128}, ".program"),
    ({"pitch_bend": 8192}, ".pitch_bend"),
    ({"program": 5, "value": 3}, ".value"),
    ({"controller": 6, "value": 1, "program_name": "x"}, ".program_name"),
    ({"program": 5, "pitch_bend": 0}, ""),
    ({}, ""),
    ({"program": 5, "beat": 5}, ".beat"),
    ({"program": 5, "tick_order": "first"}, ".tick_order"),
])  # fmt: skip
def test_a_wrong_channel_message_is_refused_where_it_is(two, entry, where) -> None:
    refused = error(tool(two, "set_track", {"track": "Lead", "channel_messages": [{**B1, **entry}]}))
    assert (refused["code"], refused["where"]) == ("BAD_CHANNEL_MESSAGE", f"channel_messages[0]{where}")


def test_a_bend_that_stands_is_sent_again_in_the_range_data_entry_sets(two) -> None:
    payload(tool(two, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [], "bend": [{"points": [["1:1:0", 2]]}]}]}))
    messages = [{**B1, "controller": 101, "value": 0}, {**B1, "controller": 100, "value": 0}, {**B1, "controller": 6, "value": 12}, {**B1, "controller": 38, "value": 0}]
    payload(tool(two, "set_track", {"track": "Lead", "channel_messages": messages}))
    # two semitones: the whole of the first range, a sixth of the second, before the note that sounds in it
    assert [(t, m.pitch) for t, m in named(exported(two), "Lead") if m.type == "pitchwheel"] == [(0, 8191), (2 * BAR, round(8192 / 6))]
    assert [kind for _, kind, *_ in sent(two, "3", track="Lead")["messages"]][-3:] == ["pitchwheel", "note_on", "note_off"]


def test_data_increment_is_written_and_the_build_says_what_it_does_to_the_range(two) -> None:
    select = [{**B1, "controller": 101, "value": 0}, {**B1, "controller": 100, "value": 0}]
    payload(tool(two, "set_track", {"track": "Lead", "channel_messages": [*select, {**B1, "controller": 96, "value": 0}]}))
    # a bend after it is written as any other
    payload(tool(two, "write_clips", {"track": "Lead", "clips": [{"section": "B", "kind": "notes", "notes": [], "bend": [{"points": [["2:1:0", 1.5]]}]}]}))
    warnings = export_bytes(two["store"].state).warnings
    assert len(warnings) == 1 and "Lead" in warnings[0] and "CC96" in warnings[0] and "3:1:0" in warnings[0]
    assert (3 * BAR, round(1.5 / 2 * 8192)) in [(t, m.pitch) for t, m in named(exported(two), "Lead") if m.type == "pitchwheel"]
    payload(tool(two, "set_track", {"track": "Lead", "channel_messages": [{**B1, "controller": 96, "value": 0}]}))  # no parameter selected: nothing to say
    assert export_bytes(two["store"].state).warnings == []


# --- order at one tick --------------------------------------------------------------------------------------------------


def test_tick_order_decides_the_order_at_one_tick(two) -> None:
    def kinds() -> list[str]:
        return [kind for at, kind, *_ in sent(two, "3", track="Lead")["messages"] if at == "3:1:0"]

    def write(order: dict[str, int]) -> None:
        payload(tool(two, "write_clips", {"track": "Lead", "clips": [{
            "section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n", **({"tick_order": order["note"]} if "note" in order else {})}],
            "controllers": [{"controller": "expression", "points": [["1:1:0", 80, None, order.get("curve", 0)]]}],
        }]}))
        payload(tool(two, "set_track", {"track": "Lead", "channel_messages": [{**B1, "program": 19, "tick_order": order.get("program", 0)}],
                                        "texts": [{**B1, "text": "in", "tick_order": order.get("text", 0)}]}))

    write({})
    assert kinds() == ["text", "program_change", "control_change", "note_on"]
    write({"note": -2, "curve": -1, "text": 1, "program": 2})
    assert kinds() == ["note_on", "control_change", "text", "program_change"]
    read = payload(tool(two, "get_state", {"detail": "track", "track": "Lead"}))
    assert (read["texts"][0]["tick_order"], read["channel_messages"][0]["tick_order"]) == (1, 2)


def test_another_tracks_resets_count_in_the_order_the_file_sends_them(two) -> None:
    """The last of two at one tick decides what the tracks after it play in, whichever is first in the list."""
    a = {"section": "A", "bar": 1}
    payload(tool(two, "set_track", {"track": "Bass", "system_exclusive": [{**a, "beat": 2, "settings": {"gs": {"pan": "random"}}}, {**a, "beat": 3, "settings": {}}]}))
    gs, gm = {**a, "message": "gs_reset", "tick_order": 1}, {**a, "message": "gm_on", "tick_order": -1}
    for entries in ([gs, gm], [gm, gs]):
        payload(tool(two, "set_track", {"track": "Lead", "system_exclusive": entries}))
        # in GS the part took the random pan, so the settings of its own take it back
        assert [t for t, m in named(exported(two), "Bass") if m.type == "control_change" and m.control == 10] == [0, 960]


# --- names, texts and mode messages ------------------------------------------------------------------------------------


def test_a_track_says_each_kind_of_text_and_the_names_it_is_given(two) -> None:
    kinds = {"lyric": "lyrics", "marker": "marker", "cue": "cue_marker", "text": "text"}
    payload(tool(two, "set_track", {"track": "Lead", "texts": [{**B1, "text": kind, "kind": kind} for kind in kinds], "midi_instrument_name": "Solo flute", "file_author": "Someone"}))
    lead = named(exported(two), "Lead")
    assert [(m.type, m.text) for t, m in lead if t == 2 * BAR and m.type in kinds.values()] == [(event, kind) for kind, event in kinds.items()]
    assert [m.name for _, m in lead if m.type == "instrument_name"] == ["Solo flute"] and [m.text for t, m in lead if t == 0 and m.type == "text"] == ["Someone"]
    payload(tool(two, "set_track", {"track": "Lead", "midi_instrument_name": "", "file_author": ""}))  # none is sent
    assert not [m for t, m in named(exported(two), "Lead") if m.type == "instrument_name" or t == 0 and m.type == "text"]
    unknown = error(tool(two, "set_track", {"track": "Lead", "texts": [{**B1, "text": "x", "kind": "copyright"}]}))
    assert (unknown["code"], unknown["where"]) == ("BAD_META", "texts[0].kind")


def test_local_control_says_whether_it_is_on(two) -> None:
    payload(tool(two, "set_track", {"track": "Lead", "mode_messages": [{**B1, "message": "local_control", "on": on} for on in (False, True)]}))
    assert [m.value for _, m in named(exported(two), "Lead") if m.type == "control_change" and m.control == 122] == [0, 127]
    for wrong in ({"message": "local_control"}, {"message": "poly_on", "on": True}):
        refused = error(tool(two, "set_track", {"track": "Lead", "mode_messages": [{**B1, **wrong}]}))
        assert (refused["code"], refused["where"]) == ("BAD_MODE_MESSAGE", "mode_messages[0].on")


def test_the_conductor_track_reads_back_too(two) -> None:
    payload(tool(two, "set_song_info", {"markers": [{**B1, "text": "drop"}]}))
    read = sent(two, "3-4", conductor=True)
    assert read["conductor"] is True
    assert read["messages"] == [["3:1:0", "marker", {"text": "B"}, "marker of section B"], ["3:1:0", "marker", {"text": "drop"}, 0], ["5:1:0", "end_of_track", {}, None]]


def test_what_is_read_is_what_the_file_has(two) -> None:
    payload(tool(two, "set_track", {"track": "Lead", "texts": [{**B1, "text": "café "}], "system_exclusive": [{**B1, "data": [65, 16, 66, 18, 64, 0, 127, 0, 65]}],
                                    "sequencer_specific": [{**B1, "data": [0, 0, 65, 200]}], "channel_messages": [{**B1, "beat": 3, "pitch_bend": -300}]}))
    payload(tool(two, "set_track", {"track": "Bass", "port": 2, "channel": 5, "mode_messages": [{**B1, "message": "all_notes_off", "port": 1}, {**B1, "beat": 2, "message": "all_notes_off"}]}))
    midi = exported(two)

    def told(event, port: int) -> list[Any]:
        """An event as the read tells it: its values, and where the file sends it."""
        values = {name: text_of(event) if name in TEXT_FIELDS else list(value) if isinstance(value, tuple) else value for name, value in event.values if event.kind != "midi_port"}
        return [event.kind, values, port if event.channel is not None or event.kind in ("sysex", "midi_port") else None, None if event.channel is None else event.channel + 1]

    for index, whose in enumerate(({"conductor": True}, {"track": "Lead"}, {"track": "Bass"})):
        in_file = [told(event, port) for event, port in with_ports(midi.track(index))]
        read = []
        for _, kind, values, _ in sent(two, "1-4", **whose)["messages"]:
            port, channel = values.pop("port", None), values.pop("channel", None)
            read.append([kind, values, None if channel is None and kind not in ("sysex", "midi_port") else port, channel])  # a name may say the port it goes with
        assert read == in_file


def test_a_channel_prefix_is_of_the_port_it_names_or_of_its_own_tracks(two) -> None:
    """A prefix gives a channel number alone (FF 20), so a port event stands before it wherever its port is another than
    the one in force, on the song's track as on any; what follows on the track's own port has that said again."""
    song = {"channel_prefixes": [{"section": "A", "bar": 2, "channel": 1}, {**B1, "channel": 3, "port": 2}], "texts": [{**B1, "text": "low strings"}]}
    lead = {"channel_prefixes": [{"section": "A", "bar": 2, "channel": 1}, {**B1, "channel": 5, "port": 3}], "texts": [{**B1, "text": "pad"}]}
    payload(tool(two, "set_song_info", song))
    payload(tool(two, "set_track", {"track": "Lead", **lead}))
    midi = exported(two)

    def at(read, tick: int) -> list[tuple[Any, ...]]:
        return [(m.type, *((m.port,) if m.type == "midi_port" else (m.channel,) if m.type == "channel_prefix" else ())) for t, m in read if t == tick]

    assert at(track(midi, 0), BAR) == [("channel_prefix", 0)] == at(named(midi, "Lead"), BAR)  # each on the port it is on already
    assert at(track(midi, 0), 2 * BAR) == [("midi_port", 1), ("channel_prefix", 2), ("marker",), ("text",)]
    assert at(named(midi, "Lead"), 2 * BAR) == [("midi_port", 2), ("channel_prefix", 4), ("text",), ("midi_port", 0), ("note_on",)]
    assert ["3:1:0", "channel_prefix", {"channel": 3, "port": 2}] in [row[:3] for row in sent(two, "3", conductor=True)["messages"]]
    assert ["3:1:0", "channel_prefix", {"channel": 5, "port": 3}] in [row[:3] for row in sent(two, "3", track="Lead")["messages"]]
    assert payload(tool(two, "get_state", {"detail": "song"}))["channel_prefixes"] == song["channel_prefixes"]
    assert payload(tool(two, "get_state", {"detail": "track", "track": "Lead"}))["channel_prefixes"] == lead["channel_prefixes"]
    refused = error(tool(two, "set_track", {"track": "Lead", "channel_prefixes": [{**B1, "channel": 5, "port": 0}]}))
    assert (refused["code"], refused["where"]) == ("BAD_META", "channel_prefixes[0].port")


# --- where each track ends ----------------------------------------------------------------------------------------------


def test_each_track_ends_where_it_says_and_the_others_with_the_song(two) -> None:
    assert ends(two) == [4 * BAR] * 3
    bass, song = track(exported(two), 2), export_bytes(two["store"].state).end
    done = payload(tool(two, "set_track", {"track": "Lead", "track_end": {"section": "B", "bar": 2, "beat": 3}}))  # a rest after its last note, then its end
    assert done["track_end"] == {"section": "B", "bar": 2, "beat": 3}
    payload(tool(two, "set_song_info", {"track_end": {"section": "B", "bar": 2}}))
    assert ends(two) == [3 * BAR, 3 * BAR + 960, 4 * BAR]
    assert [m.event for _, m in track(exported(two), 2)] == [m.event for _, m in bass]  # the bass is as it was
    assert export_bytes(two["store"].state).end == song  # and the song lasts as long as its sections
    assert payload(tool(two, "get_state", {"detail": "song"}))["track_end"] == {"section": "B", "bar": 2}
    assert sent(two, "4", track="Lead")["end"] == "4:3:0"

    payload(tool(two, "set_track", {"track": "Lead", "unset": ["track_end"]}))
    payload(tool(two, "set_song_info", {"unset": ["track_end"]}))
    assert ends(two) == [4 * BAR] * 3 and "track_end" not in payload(tool(two, "get_state", {"detail": "track", "track": "Lead"}))


def test_a_track_may_end_at_the_end_of_a_section_with_its_last_event(two) -> None:
    payload(tool(two, "set_track", {"track": "Bass", "track_end": {"section": "A", "bar": 3}}))  # A has two bars: its end
    assert ends(two)[2] == 2 * BAR
    payload(tool(two, "set_track", {"track": "Bass", "track_end": {"section": "A", "bar": 1, "beat": 2}}))  # where its note ends
    assert ends(two)[2] == 480


def test_an_end_before_the_last_event_is_refused_and_so_is_an_event_after_the_end(two) -> None:
    early = error(tool(two, "set_track", {"track": "Bass", "track_end": {"section": "A", "bar": 1}}))
    assert (early["code"], early["where"]) == ("BAD_TRACK_END", "track_end")
    outside = error(tool(two, "set_track", {"track": "Bass", "track_end": {"section": "A", "bar": 3, "beat": 2}}))
    assert (outside["code"], outside["where"]) == ("BAD_TRACK_END", "track_end.bar")
    payload(tool(two, "set_track", {"track": "Bass", "track_end": {"section": "A", "bar": 2}}))
    late = {"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C3", "duration": "4n"}]}
    refused = error(tool(two, "write_clips", {"track": "Bass", "clips": [late]}))
    assert (refused["code"], refused["where"]) == ("BAD_TRACK_END", "notes[0] of section B")
    payload(tool(two, "set_track", {"track": "Bass", "unset": ["track_end"]}))
    payload(tool(two, "write_clips", {"track": "Bass", "clips": [late]}))


@pytest.mark.parametrize("wrong", [{"beat": True}, {"tick": False}])
def test_a_sections_end_takes_no_beat_or_tick_that_is_no_number(two, wrong) -> None:
    refused = error(tool(two, "set_track", {"track": "Bass", "track_end": {"section": "A", "bar": 3, **wrong}}))
    assert (refused["code"], refused["where"]) == ("BAD_TRACK_END", f"track_end.{next(iter(wrong))}")


def test_an_end_that_is_early_already_lets_what_is_after_it_be_edited_and_nothing_more_be_put_there(two) -> None:
    def note(**more: Any) -> dict[str, Any]:
        return tool(two, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "4n", **more}]}]})

    payload(tool(two, "set_track", {"track": "Lead", "track_end": {"section": "B", "bar": 3}}))
    payload(tool(two, "set_structure", {"order": ["B", "A"]}))  # the end is before A now, and A's note after it
    refused = error(tool(two, "set_track", {"track": "Lead", "texts": [{"section": "A", "bar": 2, "text": "late"}]}))
    assert (refused["code"], refused["where"]) == ("BAD_TRACK_END", "texts[0]")
    longer = error(note(duration="2n"))
    assert (longer["code"], longer["where"]) == ("BAD_TRACK_END", "notes[0] of section A")
    payload(note(pitch="D4"))
    payload(note(duration="8n"))
    assert ends(two)[1] == 2 * BAR + 240
    payload(tool(two, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": []}]}))
    assert ends(two)[1] == 2 * BAR


def test_a_last_event_that_stays_hides_none_put_before_it_after_an_early_end(two) -> None:
    def write(lengths: tuple[int, int], pedal: list[list[Any]]) -> dict[str, Any]:
        notes = [{"position": position, "pitch": "C4", "duration": length} for position, length in zip(("1:1:0", "2:1:0"), lengths)]
        return tool(two, "write_clips", {"track": "Lead", "clips": [
            {"section": "A", "kind": "notes", "notes": notes, "controllers": [{"controller": "sustain", "points": [[at, value, "step"] for at, value in pedal]}]}]})

    down, up = ["1:2:0", 127], ["2:3:0", 0]
    payload(write((240, 480), [down, up]))
    payload(tool(two, "set_track", {"track": "Lead", "track_end": {"section": "B", "bar": 3}}))
    payload(tool(two, "set_structure", {"order": ["B", "A"]}))  # the end is before A now, and all of A after it
    for lengths, pedal, what in (
        ((240, 480), [down, ["1:3:0", 0], ["1:3:50", 127], up], "controller of section A"),  # two more between the two
        ((240, 480), [["1:2:120", 127], up], "controller of section A"),  # the first of the two later
        ((480, 480), [down, up], "notes[0] of section A"),  # the first of two notes longer
    ):
        refused = error(write(lengths, pedal))
        assert (refused["code"], refused["where"]) == ("BAD_TRACK_END", what)
    payload(write((240, 480), [["1:2:0", 100], ["2:2:0", 0]]))  # another value, and the release nearer
    payload(write((120, 240), [["1:2:0", 100]]))


def test_an_end_the_song_s_order_leaves_early_is_told_and_the_file_ends_with_the_last_event(two) -> None:
    payload(tool(two, "set_track", {"track": "Lead", "track_end": {"section": "B", "bar": 3}}))
    told = payload(tool(two, "set_structure", {"order": ["B", "A"]}))["track_ends_unmet"]  # B's end is before A now
    unmet = {"track_end": "3:1:0", "at": "3:2:0", "event": "notes[0] of section A"}
    assert told == [{"track": "Lead", **unmet}]
    assert payload(tool(two, "get_state", {"detail": "track", "track": "Lead"}))["track_end_unmet"] == unmet
    assert ends(two) == [4 * BAR, 2 * BAR + 480, 4 * BAR]
    assert any("End of Track" in warning and "Lead" in warning for warning in export_bytes(two["store"].state).warnings)
    payload(tool(two, "set_track", {"track": "Lead", "style": "airy"}))  # it stands in no other write's way
    payload(tool(two, "set_structure", {"order": ["A"]}))  # out of the song, the end is kept and the track ends with the song
    assert ends(two) == [2 * BAR] * 3
    assert "track_ends_unmet" not in payload(tool(two, "set_structure", {"order": ["A", "B"]}))
