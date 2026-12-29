"""Meta events the song and its tracks carry: copyright, sequence number, SMPTE start, markers, cue points, texts,
program and device names."""

from __future__ import annotations

from .conftest import error, payload, tool
from .midi_view import exported, track


BAR = 1920


def build(empty):
    """A is bars 1 and 2 of the song, B bars 3 and 4."""
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}], "order": ["A", "B"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C5", "duration": "4n"}]}]}))
    return empty


def metas(empty, index):
    return [(t, m.type, m.text) for t, m in track(exported(empty), index) if m.type in ("marker", "cue_marker", "text", "copyright", "program_name", "device_name")]


def test_the_song_carries_copyright_sequence_number_smpte_start_markers_cue_points_and_texts(empty) -> None:
    build(empty)
    done = payload(tool(empty, "set_song_info", {
        "copyright": "(c) 2026 Someone", "sequence_number": 7,
        "smpte_offset": {"frame_rate": 29.97, "hours": 1, "frames": 29, "fractional_frames": 50},
        "markers": [{"section": "B", "bar": 1, "text": "drop"}], "cue_points": [{"section": "A", "bar": 1, "beat": 3, "text": "door"}],
        "texts": [{"section": "A", "bar": 2, "beat": 2, "tick": 120, "text": "breathe"}],
    }))
    assert done["copyright"] == "(c) 2026 Someone" and done["smpte_offset"]["frames"] == 29 and done["markers"] == [{"section": "B", "bar": 1, "text": "drop"}]
    state = payload(tool(empty, "get_state", {"detail": "song"}))
    assert state["sequence_number"] == 7 and state["cue_points"] == [{"section": "A", "bar": 1, "beat": 3, "text": "door"}]
    conductor = track(exported(empty), 0)
    head = [m.type for t, m in conductor if t == 0][:4]
    assert head == ["copyright", "sequence_number", "track_name", "smpte_offset"]  # the copyright first, as the SMF specification asks
    smpte = next(m for _, m in conductor if m.type == "smpte_offset")
    assert (smpte.frame_rate, smpte.hours, smpte.frames, smpte.sub_frames) == (29.97, 1, 29, 50)
    assert metas(empty, 0) == [
        (0, "copyright", "(c) 2026 Someone"), (0, "marker", "A"), (2 * 480, "cue_marker", "door"), (BAR + 480 + 120, "text", "breathe"),
        (2 * BAR, "marker", "B"), (2 * BAR, "marker", "drop"),  # the section's name, then the song's own marker
    ]


def test_reset_and_empty_lists_take_them_away(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"copyright": "c", "markers": [{"section": "A", "bar": 2, "text": "x"}]}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert (song["copyright"], song["markers"]) == ("c", [{"section": "A", "bar": 2, "text": "x"}])
    payload(tool(empty, "set_song_info", {"unset": ["copyright"], "markers": []}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert not {"copyright", "markers", "cue_points", "texts", "sequence_number", "smpte_offset"} & song.keys()  # shown only when set
    assert error(tool(empty, "set_song_info", {"unset": ["copyright"]}))["code"] == "NO_CHANGE"  # nothing left to take away
    assert error(tool(empty, "set_song_info", {"copyright": "c", "unset": ["copyright"]}))["code"] == "BAD_PAYLOAD"
    assert error(tool(empty, "set_song_info", {"unset": ["title"]}))["code"] == "BAD_PAYLOAD"


def test_song_meta_is_checked(empty) -> None:
    build(empty)
    def bad(**given):
        return error(tool(empty, "set_song_info", given))
    assert bad(smpte_offset={"frame_rate": 60})["where"] == "smpte_offset.frame_rate"
    assert bad(smpte_offset={"frame_rate": 24, "frames": 24})["where"] == "smpte_offset.frames"
    assert bad(sequence_number=70000)["code"] == "BAD_META"
    assert bad(texts=[{"section": "A", "bar": 1, "text": None}])["code"] == "BAD_META"
    assert bad(markers=[{"section": "A", "bar": 3, "text": "late"}])["where"] == "markers[0].bar"
    assert bad(cue_points=[{"section": "A", "bar": 1, "beat": 5, "text": "x"}])["where"] == "cue_points[0].beat"
    assert bad(texts=[{"section": "A", "bar": 1, "words": "x"}])["code"] == "BAD_META"
    for unplaced in ({"bar": 1, "text": "x"}, {"section": "C", "bar": 1, "text": "x"}):  # an address names its section
        refused = bad(markers=[unplaced])
        assert (refused["code"], refused["where"]) == ("SECTION_MISSING", "markers[0].section")


def test_entries_given_in_any_order_are_kept_in_the_songs_order(empty) -> None:
    build(empty)
    given = [{"section": "B", "bar": 1, "text": "c"}, {"section": "A", "bar": 2, "text": "b"}, {"section": "A", "bar": 2, "text": "a"}, {"section": "A", "bar": 1, "text": "d"}]
    kept = payload(tool(empty, "set_song_info", {"markers": given}))["markers"]
    assert [entry["text"] for entry in kept] == ["d", "b", "a", "c"]  # those at one place stay as given
    assert payload(tool(empty, "set_structure", {"order": ["B", "A"]}))
    assert [text for _, kind, text in metas(empty, 0) if kind == "marker"] == ["B", "c", "A", "d", "b", "a"]  # each goes with its section


def test_texts_are_kept_as_given_empty_ones_too(empty) -> None:
    """A MIDI file may carry an empty text or one with spaces around it; other programs' files come in as they are."""
    build(empty)
    payload(tool(empty, "set_song_info", {"title": " Late ", "copyright": "", "texts": [{"section": "A", "bar": 1, "text": " "}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "program_name": ""}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert (song["title"], song["copyright"], song["texts"]) == (" Late ", "", [{"section": "A", "bar": 1, "text": " "}])
    assert (0, "copyright", "") in metas(empty, 0) and (0, "program_name", "") in metas(empty, 1)


def test_a_track_carries_program_and_device_names_and_texts(empty) -> None:
    build(empty)
    done = payload(tool(empty, "set_track", {"track": "Lead", "program_name": "Soft Flute", "device_name": "Synth A", "texts": [{"section": "B", "bar": 1, "text": "brighter"}]}))
    assert done["program_name"] == "Soft Flute" and done["texts"] == [{"section": "B", "bar": 1, "text": "brighter"}]
    assert metas(empty, 1) == [(0, "device_name", "Synth A"), (0, "text", "bandroom:author=ai.main"), (0, "program_name", "Soft Flute"), (2 * BAR, "text", "brighter")]
    sent = [m for _, m in track(exported(empty), 1)]
    after = sent[next(n for n, m in enumerate(sent) if m.type == "program_name") + 1:]
    change = next(n for n, m in enumerate(after) if m.type == "program_change")
    assert all(m.type == "control_change" and m.control in (0, 32) for m in after[:change])  # just before the selection it names
    payload(tool(empty, "set_track", {"track": "Lead", "unset": ["device_name"], "texts": []}))
    assert [kind for _, kind, _ in metas(empty, 1)] == ["text", "program_name"]
    assert error(tool(empty, "set_track", {"track": "Lead", "unset": ["style"]}))["code"] == "BAD_PAYLOAD"


def test_a_place_no_longer_in_the_song_is_kept_but_not_played(empty) -> None:
    build(empty)
    end = {"section": "B", "bar": 2, "beat": 4, "text": "end"}
    played = payload(tool(empty, "set_song_info", {"markers": [end]}))
    assert "not_played" not in played
    payload(tool(empty, "set_track", {"track": "Lead", "texts": [{"section": "B", "bar": 2, "text": "solo"}]}))
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 1}]}))  # its bar 2 does not play
    assert shorter["not_played"] == ["markers[0] at bar 2 of B", "Lead.texts[0] at bar 2 of B"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["markers"] == [end]
    assert "end" not in [text for _, _, text in metas(empty, 0)]


def test_writing_a_whole_list_keeps_what_the_song_does_not_play_until_unset_names_it(empty) -> None:
    build(empty)
    out = {"section": "B", "bar": 2, "text": "out"}
    new = {"section": "A", "bar": 2, "text": "new"}
    payload(tool(empty, "set_song_info", {"markers": [{"section": "A", "bar": 1, "text": "in"}, out]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "key_changes": [{"bar": 2, "key": "D"}]}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"section": "B", "bar": 2, "instrument": "Oboe"}]}))
    payload(tool(empty, "set_structure", {"order": ["A"]}))  # B is set aside
    assert payload(tool(empty, "get_state", {}))["not_played_count"] == 3
    assert payload(tool(empty, "get_state", {"detail": "song"}))["not_played"] == ["markers[1] at bar 2 of B", "B: all (section B is out of the song)"]
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["not_played"] == ["instrument_changes[0] at bar 2 of B"]
    # Whole lists written while B is out of the song replace what plays and keep the rest.
    done = payload(tool(empty, "set_song_info", {"markers": [new]}))
    assert done["markers"] == [new, out]
    section = payload(tool(empty, "get_state", {"detail": "section", "section": "B"}))
    assert section["key_changes"] == [{"bar": 2, "key": "D"}]
    changes = payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"section": "A", "bar": 2, "instrument": "Clarinet"}]}))["instrument_changes"]
    assert [(change["section"], change["bar"], change["instrument"]) for change in changes] == [("A", 2, "gm.clarinet@1"), ("B", 2, "gm.oboe@1")]
    payload(tool(empty, "set_structure", {"order": ["A", "B"]}))  # B plays again
    assert (BAR * 3, "marker", "out") in metas(empty, 0)
    # General MIDI programs, counted from 0: flute 73, clarinet 71, oboe 68.
    assert [(t, m.program) for t, m in track(exported(empty), 1) if m.type == "program_change"] == [(0, 73), (BAR, 71), (BAR * 3, 68)]
    # unset names a list and takes it away whole, what is kept included.
    payload(tool(empty, "set_structure", {"order": ["A"]}))
    # A kept entry given back changed is a place the song does not have, refused; an empty list over kept entries only changes nothing.
    changed = error(tool(empty, "set_song_info", {"markers": [new, {**out, "text": "changed"}]}))
    assert changed["code"] == "SECTION_MISSING" and changed["where"] == "markers[1].section"
    # Sent back as read, a kept entry is that entry, one for one, as a clip's kept notes are: a second copy is not kept.
    twice = error(tool(empty, "set_song_info", {"markers": [new, out, out]}))
    assert twice["code"] == "SECTION_MISSING" and twice["where"] == "markers[2].section"
    assert error(tool(empty, "set_structure", {"sections": [{"name": "B", "key_changes": section["key_changes"]}]}))["code"] == "NO_CHANGE"
    gone = payload(tool(empty, "set_song_info", {"unset": ["markers"]}))
    # a write answers what it keeps in what it wrote; what else is kept stays where get_state lists it
    assert "markers" not in gone and "not_played" not in gone
    track_gone = payload(tool(empty, "set_track", {"track": "Lead", "unset": ["instrument_changes"]}))
    assert "instrument_changes" not in track_gone and "not_played" not in track_gone
    assert payload(tool(empty, "get_state", {"detail": "song"}))["not_played"] == ["B: all (section B is out of the song)"]
