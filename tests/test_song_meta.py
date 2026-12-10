"""Meta events the song and its tracks carry: copyright, sequence number, SMPTE start, markers, cue points, texts,
program and device names."""

from __future__ import annotations



from .conftest import error, payload, tool
from .midi_view import track, written


BAR = 1920


def build(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "C5", "duration": "4n"}]}]}))
    return empty


def metas(empty, index):
    return [(t, m.type, m.text) for t, m in track(written(empty["ws"].common_mid), index) if m.type in ("marker", "cue_marker", "text", "copyright", "program_name", "device_name")]


def test_the_song_carries_copyright_sequence_number_smpte_start_markers_cue_points_and_texts(empty) -> None:
    build(empty)
    done = payload(tool(empty, "set_song_info", {
        "copyright": "(c) 2026 Someone", "sequence_number": 7,
        "smpte_offset": {"frame_rate": 29.97, "hours": 1, "frames": 29, "fractional_frames": 50},
        "markers": [{"bar": 3, "text": "drop"}], "cue_points": [{"bar": 1, "beat": 3, "text": "door"}],
        "texts": [{"bar": 2, "beat": 2, "tick": 120, "text": "breathe"}],
    }))
    assert done["copyright"] == "(c) 2026 Someone" and done["smpte_offset"]["frames"] == 29 and done["markers"] == [{"bar": 3, "text": "drop"}]
    state = payload(tool(empty, "get_state", {"detail": "song"}))
    assert state["sequence_number"] == 7 and state["cue_points"] == [{"bar": 1, "beat": 3, "text": "door"}]
    conductor = track(written(empty["ws"].common_mid), 0)
    head = [m.type for t, m in conductor if t == 0][:4]
    assert head == ["sequence_number", "track_name", "copyright", "smpte_offset"]  # the order the SMF specification asks for
    smpte = next(m for _, m in conductor if m.type == "smpte_offset")
    assert (smpte.frame_rate, smpte.hours, smpte.frames, smpte.sub_frames) == (29.97, 1, 29, 50)
    assert metas(empty, 0) == [
        (0, "copyright", "(c) 2026 Someone"), (0, "marker", "A"), (2 * 480, "cue_marker", "door"), (BAR + 480 + 120, "text", "breathe"),
        (2 * BAR, "marker", "B"), (2 * BAR, "marker", "drop"),  # the section's name, then the song's own marker
    ]


def test_reset_and_empty_lists_take_them_away(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"copyright": "c", "markers": [{"bar": 2, "text": "x"}]}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert (song["copyright"], song["markers"]) == ("c", [{"bar": 2, "text": "x"}])
    payload(tool(empty, "set_song_info", {"unset": ["copyright"], "markers": []}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert not {"copyright", "markers", "cue_points", "texts", "sequence_number", "smpte_offset"} & song.keys()  # shown only when set
    assert (song["time_sig_changes"], song["key_changes"]) == ([], [])  # the bars are read by these, so they are always shown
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
    assert bad(texts=[{"bar": 1, "text": None}])["code"] == "BAD_META"
    assert bad(markers=[{"bar": 3, "text": "b"}, {"bar": 2, "text": "a"}])["where"] == "markers[1]"  # time order
    assert bad(markers=[{"bar": 9, "text": "late"}])["where"] == "markers[0].bar"
    assert bad(cue_points=[{"bar": 1, "beat": 5, "text": "x"}])["where"] == "cue_points[0].beat"
    assert bad(texts=[{"bar": 1, "words": "x"}])["code"] == "BAD_META"


def test_texts_are_kept_as_given_empty_ones_too(empty) -> None:
    """A MIDI file may carry an empty text or one with spaces around it; other programs' files come in as they are."""
    build(empty)
    payload(tool(empty, "set_song_info", {"title": " Late ", "copyright": "", "texts": [{"bar": 1, "text": " "}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "program_name": ""}))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert (song["title"], song["copyright"], song["texts"]) == (" Late ", "", [{"bar": 1, "text": " "}])
    assert (0, "copyright", "") in metas(empty, 0) and (0, "program_name", "") in metas(empty, 1)


def test_a_track_carries_program_and_device_names_and_texts(empty) -> None:
    build(empty)
    done = payload(tool(empty, "set_track", {"track": "Lead", "program_name": "Soft Flute", "device_name": "Synth A", "texts": [{"bar": 3, "text": "brighter"}]}))
    assert done["program_name"] == "Soft Flute" and done["texts"] == [{"bar": 3, "text": "brighter"}]
    assert metas(empty, 1) == [(0, "device_name", "Synth A"), (0, "text", "bandroom:author=ai.main"), (0, "program_name", "Soft Flute"), (2 * BAR, "text", "brighter")]
    payload(tool(empty, "set_track", {"track": "Lead", "unset": ["device_name"], "texts": []}))
    assert [kind for _, kind, _ in metas(empty, 1)] == ["text", "program_name"]
    assert error(tool(empty, "set_track", {"track": "Lead", "unset": ["style"]}))["code"] == "BAD_PAYLOAD"


def test_a_place_no_longer_in_the_song_is_kept_but_not_played(empty) -> None:
    build(empty)
    played = payload(tool(empty, "set_song_info", {"markers": [{"bar": 4, "beat": 4, "text": "end"}]}))
    assert "not_played" not in played
    payload(tool(empty, "set_track", {"track": "Lead", "texts": [{"bar": 4, "text": "solo"}]}))
    cut = payload(tool(empty, "set_song_info", {"time_sig_changes": [{"bar": 3, "time_sig": "3/4"}]}))  # bar 4 has no fourth beat now
    assert cut["not_played"] == ["markers[0] at bar 4"]
    assert payload(tool(empty, "get_state", {"detail": "song"}))["markers"] == [{"bar": 4, "beat": 4, "text": "end"}]
    assert "end" not in [text for _, _, text in metas(empty, 0)]
    shorter = payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))  # bar 4 is gone
    assert shorter["not_played"] == ["markers[0] at bar 4", "Lead.texts[0] at bar 4"]


def test_writing_a_whole_list_keeps_what_the_song_does_not_play_until_unset_names_it(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"markers": [{"bar": 1, "text": "in"}, {"bar": 4, "text": "out"}], "key_changes": [{"bar": 4, "key": "D"}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"bar": 4, "instrument": "Oboe"}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))  # bars 3 and 4 are gone
    assert payload(tool(empty, "get_state", {}))["not_played_count"] == 3
    assert payload(tool(empty, "get_state", {"detail": "song"}))["not_played"] == ["key_changes[0] at bar 4", "markers[1] at bar 4"]
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))["not_played"] == ["instrument_changes[0] at bar 4"]
    # Whole lists written while the song is shorter replace what is on its bars and keep the rest.
    done = payload(tool(empty, "set_song_info", {"markers": [{"bar": 2, "text": "new"}], "key_changes": []}))
    assert done["markers"] == [{"bar": 2, "text": "new"}, {"bar": 4, "text": "out"}] and done["key_changes"] == [{"bar": 4, "key": "D"}]
    changes = payload(tool(empty, "set_track", {"track": "Lead", "instrument_changes": [{"bar": 2, "instrument": "Clarinet"}]}))["instrument_changes"]
    assert [(change["bar"], change["instrument"]) for change in changes] == [(2, "gm.clarinet@1"), (4, "gm.oboe@1")]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 2}]}))  # the song reaches bar 4 again
    assert (BAR * 3, "marker", "out") in metas(empty, 0)
    # General MIDI programs, counted from 0: flute 73, clarinet 71, oboe 68.
    assert [(t, m.program) for t, m in track(written(empty["ws"].common_mid), 1) if m.type == "program_change"] == [(0, 73), (BAR, 71), (BAR * 3, 68)]
    # unset names a list and takes it away whole, what is kept included.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    # A kept entry given back changed is a place the song does not have, refused; an empty list over kept entries only changes nothing.
    changed = error(tool(empty, "set_song_info", {"markers": [{"bar": 2, "text": "new"}, {"bar": 4, "text": "changed"}]}))
    assert changed["code"] == "BAD_META" and changed["where"] == "markers[1].bar"
    assert error(tool(empty, "set_song_info", {"key_changes": [{"bar": 4, "key": "E"}]}))["code"] == "BAD_KEY"
    # Sent back as read, a kept entry is that entry, one for one, as a clip's kept notes are: a second copy is not kept.
    twice = error(tool(empty, "set_song_info", {"markers": [{"bar": 2, "text": "new"}, {"bar": 4, "text": "out"}, {"bar": 4, "text": "out"}]}))
    assert twice["code"] == "BAD_META"
    assert error(tool(empty, "set_song_info", {"key_changes": []}))["code"] == "NO_CHANGE"
    gone = payload(tool(empty, "set_song_info", {"unset": ["markers"]}))
    assert "markers" not in gone and gone["not_played"] == ["key_changes[0] at bar 4", "Lead.instrument_changes[1] at bar 4"]
    track_gone = payload(tool(empty, "set_track", {"track": "Lead", "unset": ["instrument_changes"]}))
    assert "instrument_changes" not in track_gone and track_gone["not_played"] == ["key_changes[0] at bar 4"]


def test_what_a_write_reaches_is_judged_on_the_song_as_the_call_leaves_it(empty) -> None:
    build(empty)
    payload(tool(empty, "set_song_info", {"markers": [{"bar": 2, "beat": 4, "text": "end"}]}))
    # In 3/4, bar 2 has no fourth beat: a list written in the same call cannot reach the marker, so it stays.
    shorter = payload(tool(empty, "set_song_info", {"time_sig": "3/4", "markers": [{"bar": 1, "text": "start"}]}))
    assert shorter["markers"] == [{"bar": 1, "text": "start"}, {"bar": 2, "beat": 4, "text": "end"}]
    # Back in 4/4 the call reaches beat 4 again, so the list it writes replaces the marker there.
    assert payload(tool(empty, "set_song_info", {"time_sig": "4/4", "markers": [{"bar": 1, "text": "start"}]}))["markers"] == [{"bar": 1, "text": "start"}]


def test_before_the_song_has_bars_a_list_replaces_all_of_itself(empty) -> None:
    payload(tool(empty, "set_song_info", {"key_changes": [{"bar": 5, "key": "D"}]}))
    second = payload(tool(empty, "set_song_info", {"key_changes": [{"bar": 3, "key": "E"}]}))
    assert second["key_changes"] == [{"bar": 3, "key": "E"}] and "not_played" not in second
    assert "not_played_count" not in payload(tool(empty, "get_state", {}))
