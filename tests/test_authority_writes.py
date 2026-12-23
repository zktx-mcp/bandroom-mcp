"""What a write does is decided at the transaction boundary, from the log as it stands there, and its answer is made
in one place from what was submitted."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from .authority_support import ask, events, install, request, start, studio, track_ref, track_row, write
from .conftest import REFERENCE_FORM, error, new_occurrences, opened, payload, reference_name, reference_song, tool
from .midi_view import song_bytes

pytestmark = pytest.mark.usefixtures("engine_not_run")  # the studio's reads here are made without an engine run

@pytest.fixture
def shortened(empty):
    start(empty, 2)
    marker = {"bar": 2, "text": "solo"}
    ask(empty, "set_song_info", markers=[marker])
    cut = ask(empty, "set_structure", sections=[{"name": "A", "bars": 1}])
    return empty, marker, cut["revision"]


def test_refusal_points_into_the_submitted_list(shortened):
    session, kept, revision = shortened
    result = tool(session, "set_song_info", {"markers": [kept, {"bar": 3, "text": "coda"}]})
    refusal = error(result)
    assert ask(session, "get_state")["revision"] == revision
    assert ask(session, "get_state", detail="song")["markers"] == [kept]
    assert refusal["where"] == "markers[1].bar"


def test_empty_list_explains_why_a_kept_marker_stayed(shortened):
    session, kept, revision = shortened
    refusal = error(tool(session, "set_song_info", {"markers": []}))
    assert refusal["code"] == "NO_CHANGE"
    assert ask(session, "get_state")["revision"] == revision
    assert ask(session, "get_state", detail="song")["markers"] == [kept]
    explanation = f"{refusal['message']} {refusal['hint']}".lower()
    assert "marker" in explanation and "unset" in explanation
    ask(session, "set_song_info", unset=["markers"])  # the advice holds: the kept marker goes with its list
    assert not ask(session, "get_state", detail="song").get("markers")


@pytest.mark.parametrize("spelled", [{"beat": 1, "tick": 0}, {"beat": 1.0}])
def test_a_kept_entry_sent_back_with_its_address_defaults_written_out_is_the_same_entry(shortened, spelled):
    session, kept, revision = shortened
    refusal = error(tool(session, "set_song_info", {"markers": [{**kept, **spelled}]}))
    assert refusal["code"] == "NO_CHANGE" and ask(session, "get_state")["revision"] == revision


@pytest.mark.parametrize("spelled", [{"pass": 1}, {"pass": 1, "beat": 1, "tick": 0}, {"pass": 1.0}])
def test_a_kept_tempo_entry_sent_back_on_its_first_pass_written_out_is_the_same_entry(empty, spelled):
    start(empty, 4)
    entry = {"bar": 4, "bpm": 90}
    ask(empty, "set_structure", occurrence_settings=[{"occurrence": {"last": "A"}, "tempo_map": [entry]}])
    revision = ask(empty, "set_structure", sections=[{"name": "A", "bars": 2}])["revision"]  # bar 4 is kept, not played
    resent = [{"occurrence": {"last": "A"}, "tempo_map": [{**entry, **spelled}]}]
    refusal = error(tool(empty, "set_structure", {"occurrence_settings": resent}))
    assert refusal["code"] == "NO_CHANGE" and ask(empty, "get_state")["revision"] == revision
    assert "tempo_map" in refusal["hint"] and "unset" in refusal["hint"], refusal  # a list leaving it out keeps it: said so


def test_a_write_changing_one_field_with_an_unchanged_list_sent_back_changes_that_field_alone(shortened):
    session, kept, revision = shortened
    done = ask(session, "set_song_info", title="Night Bus", markers=[kept])
    assert done["revision"] == revision + 1
    assert done["not_played"] == ["markers[0] at bar 2"]  # the list it sent is what it reached: its kept entry is said
    song = ask(session, "get_state", detail="song")
    assert song["title"] == "Night Bus" and song["markers"] == [kept]  # the kept marker stays kept, once


def test_an_unchanged_clip_is_not_explained_by_another_clips_kept_notes(song):
    write(song, "Piano", section="B")
    write(song, "Piano", notes=[{"position": "2:1:0", "pitch": 67, "duration": "4n"}])
    ask(song, "set_structure", sections=[{"name": "A", "bars": 1}])
    clip = ask(song, "get_state", detail="clip", track="Piano", section="B")["clip"]
    assert ask(song, "get_state", detail="clip", track="Piano", section="A")["not_played"]
    refusal = error(tool(song, "write_clips", {"track": "Piano", "clips": [clip]}))
    assert refusal["code"] == "NO_CHANGE"
    assert "Piano@A" not in refusal["hint"] and "notes[" not in refusal["hint"]
    # its own clip without the note keeps it: said so, with the advice to edit it where it plays again and none to unset
    # it (neither "unset takes a kept ..." nor "... name it in unset"), which a clip cannot
    kept = error(tool(song, "write_clips", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": []}]}))
    assert kept["code"] == "NO_CHANGE" and "Piano@A: notes[0]" in kept["hint"], kept
    assert "Kept notes are edited in the clip once the section plays their place again" in kept["hint"], kept
    assert "unset takes a kept" not in kept["hint"] and "in unset" not in kept["hint"], kept
    assert error(tool(song, "write_clips", {"track": "Piano", "clips": [
        {"section": "A", "kind": "notes", "notes": [], "unset": ["notes"]}]}))["code"] == "BAD_PAYLOAD"


def test_a_clip_write_says_what_a_transposition_of_its_section_leaves_unplayed(song):
    """A clip rewritten is reached where its section is played, transposed occurrences included: a note it keeps that
    a transposition puts out of range is said again, as the clip's own kept notes are."""
    ask(song, "set_structure", occurrence_settings=[{"occurrence": {"last": "A"}, "transpose": 12}])
    high = {"position": "1:1:0", "pitch": 120, "duration": "4n"}
    assert write(song, "Piano", notes=[high]).get("not_played")
    low = {"position": "1:2:0", "pitch": 60, "duration": "4n"}
    again = write(song, "Piano", notes=[high, low])
    assert again.get("not_played"), again
    # the same clip again changes nothing, and that note is not one the write keeps in place: no advice to unset it
    refusal = error(tool(song, "write_clips", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [high, low]}]}))
    assert refusal["code"] == "NO_CHANGE" and "unset" not in refusal["hint"], refusal


def test_a_signature_change_of_a_section_out_of_the_song_is_not_said_to_be_kept_by_a_write(empty):
    """A section out of the order keeps its signature change unplayed, but a list written whole replaces the changes on
    the bars the section has: the list sent back as read changes nothing and is not explained as one a write keeps."""
    changes = [{"bar": 2, "time_sig": "3/4"}]
    ask(empty, "set_structure", sections=[{"name": "A", "bars": 2, "time_sig_changes": changes}, {"name": "B", "bars": 1}], occurrences=new_occurrences("A", "B"))
    ask(empty, "set_structure", occurrences=ask(empty, "get_state")["occurrences"][1:])
    refusal = error(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig_changes": changes}]}))
    assert refusal["code"] == "NO_CHANGE" and "unset" not in refusal["hint"], refusal
    ask(empty, "set_structure", sections=[{"name": "A", "time_sig_changes": []}])  # as the write rules have it: replaced
    assert not ask(empty, "get_state", detail="section", section="A").get("time_sig_changes")


def test_marks_another_rows_setting_replaces_are_not_said_to_be_kept_by_a_write(empty):
    """An occurrence id's marks replace the last row's at the same addresses, so those are not played; a list written
    whole on the last row replaces them all the same (see the tempo guide), and is not explained as keeping them."""
    a = start(empty, 2)
    last = {"occurrence": {"last": "A"}, "tempo_map": [{"bar": 2, "bpm": 90}], "key_changes": [{"bar": 2, "key": "D"}]}
    own = {"occurrence": {"id": a}, "tempo_map": [{"bar": 2, "bpm": 100}], "key_changes": [{"bar": 2, "key": "E"}]}
    ask(empty, "set_structure", occurrence_settings=[last, own])
    refusal = error(tool(empty, "set_structure", {"occurrence_settings": [last]}))
    assert refusal["code"] == "NO_CHANGE" and "unset" not in refusal["hint"], refusal


def test_things_of_two_holders_whose_lines_read_alike_stay_apart(empty):
    """Track Keys@Bridge in section A and track Keys in section Bridge@A: each kept note is said on its own line."""
    ask(empty, "set_structure", sections=[{"name": "A", "bars": 2}, {"name": "Bridge@A", "bars": 2}], occurrences=new_occurrences("A", "Bridge@A"))
    for track, section in (("Keys@Bridge", "A"), ("Keys", "Bridge@A")):
        ask(empty, "create_track", track=track, instrument="Flute")
        write(empty, track, section=section, notes=[{"position": "2:1:0", "pitch": 60, "duration": "4n"}])
    for bars, field in ((1, "not_played"), (2, "returned")):
        told = ask(empty, "set_structure", sections=[{"name": "A", "bars": bars}, {"name": "Bridge@A", "bars": bars}])[field]
        assert len(told) == 2 and len(set(told)) == 2, told


def test_a_track_named_song_is_counted_apart_from_the_song(empty):
    """Given by whose they are, the song's things and a track called song are never counted as one."""
    ask(empty, "set_structure", sections=[{"name": "A", "bars": 85}], occurrences=new_occurrences("A"))
    ask(empty, "set_song_info", markers=[{"bar": bar, "text": f"mark {bar}"} for bar in range(2, 86)])
    ask(empty, "create_track", track="song", instrument="Flute")
    write(empty, "song", notes=[{"position": "5:1:0", "pitch": 60, "duration": "4n"}])
    for bars, field in ((1, "not_played"), (85, "returned")):
        told = ask(empty, "set_structure", sections=[{"name": "A", "bars": bars}])[field]
        assert isinstance(told, dict) and told["by_track"] == {"song": 1} and told["count"] == told["song"] + 1 == 85, told


def test_cut_and_restore_summarize_the_change_on_the_reference_song(empty):
    reference_song(empty, in_multibyte=True)
    sections = {reference_name(name, True): bars for name, bars in dict(REFERENCE_FORM).items()}
    sizes = {}
    for field in ("not_played", "returned"):
        rows = [{"name": name, "bars": 1 if field == "not_played" else bars} for name, bars in sections.items()]
        reply = tool(empty, "set_structure", {"sections": rows})
        body = payload(reply)
        assert body["revision"] == ask(empty, "get_state")["revision"]
        assert body.get(field), body
        assert "changes_by_others" not in body  # isolated writer, so measure the actual text
        sizes[field] = len(reply["content"][0]["text"].encode())
        if not isinstance(body[field], list):  # given by whose they are: it says where to read them
            told = body[field]
            assert "get_" in str(told.get("read_more", "")), body
            # each one counted once: the song's apart from the tracks', whatever a track is called
            assert set(told) <= {"count", "song", "by_track", "read_more"}, told
            assert told["count"] == told.get("song", 0) + sum(told.get("by_track", {}).values()), told
    assert max(sizes.values()) <= 2048, sizes


@contextmanager
def before_write(session, action):
    """Let another connection finish a real edit immediately before the session's first write. The write opens the work
    inside the project's gate and holds it through its BEGIN IMMEDIATE to its COMMIT (``EventStore.append``), so no other
    connection can act in between: just before the write opens the work is the last place one can. Everything the
    request resolved before then (a name, a track, a step in the history) is behind the edit."""
    store = session["store"]
    append = store.append
    outcomes = []

    def after_another(*args, **kwargs):
        if not outcomes:
            try:
                outcomes.append(action())
            except Exception as exc:  # told after the write, as it is done
                outcomes.append(exc)
        return append(*args, **kwargs)

    store.append = after_another
    try:
        yield outcomes
    finally:
        del store.append
    assert outcomes, "No write observed"
    if isinstance(outcomes[0], Exception):
        raise outcomes[0]


def availability(session, revision, undo, redo, *answers):
    for view in (*answers, studio(session, "status"), ask(session, "get_history")):
        assert (view["revision"], view["can_undo"], view["can_redo"]) == (revision, undo, redo)


def test_a_pending_sound_change_keeps_the_tracks_identity_through_commit(song):
    install(song)
    original = track_row(studio(song), "Piano")
    change = {"track": track_ref(original), "instrument": 73}
    with opened(song["ws"]) as agent:
        def reuse_name():
            ask(agent, "set_track", track="Piano", new_name="Keys")
            return ask(agent, "create_track", track="Piano", instrument=40)

        # Even a name resolved as the request arrives can be stale by BEGIN.
        with before_write(song, reuse_name) as others:
            reply = studio(song, "track", change)
    now = studio(song)
    assert track_row(now, "Piano")["program"] == 40
    assert track_row(now, "Keys")["program"] == 73
    assert reply["track"] == "Keys" and reply["revision"] == others[0]["revision"] + 1


def test_undo_uses_the_last_change_at_commit_and_leaves_the_tag(empty):
    install(empty)
    start(empty)
    made = ask(empty, "create_track", track="Lead", instrument="Flute")
    tag = ask(empty, "create_tag", tag="solo", text="keep this")
    with opened(empty["ws"]) as person:
        row = track_row(studio(person))
        body = {"track": track_ref(row), "instrument": "Violin"}
        with before_write(empty, lambda: studio(person, "track", body)) as edits:
            answer = tool(empty, "revert")
    change, = edits
    assert change["revision"] == tag["revision"] + 1
    undone = payload(answer)
    assert [item["revision"] for item in undone["undone"]] == [change["revision"]]
    assert track_row(ask(empty, "get_state"))["instrument"] == made["instrument"]
    assert ask(empty, "get_tags", tag="solo")["tags"][0]["memos"][0]["text"] == "keep this"
    availability(empty, change["revision"] + 1, True, True, undone)
    redone = studio(empty, "redo", {})
    assert track_row(ask(empty, "get_state"))["instrument"] == change["instrument"]
    availability(empty, undone["revision"] + 1, True, False, redone)


def test_a_new_edit_cancels_a_pending_studio_redo(song):
    studio(song, "undo", {})
    with opened(song["ws"]) as agent:
        with before_write(song, lambda: ask(agent, "set_track", track="Piano", style="lighter")) as changes:
            status, raw, _ = request(song, "redo", {})
    assert status == 400 and json.loads(raw)["error"]["code"] == "NOTHING_TO_REDO"
    assert ask(song, "get_state", detail="track", track="Piano")["style"] == "lighter"
    availability(song, changes[0]["revision"], True, False)


def test_explicit_revert_is_classified_against_the_current_redo_stack(empty):
    start(empty)
    ask(empty, "set_song_info", title="Verse")
    ask(empty, "set_song_info", title="Chorus")
    target = ask(empty, "set_song_info", title="Finale")["revision"]
    ask(empty, "revert")
    with opened(empty["ws"]) as person:
        with before_write(empty, lambda: studio(person, "undo", {})):
            result = tool(empty, "revert", {"to_revision": target})
    back = payload(result)
    assert ask(empty, "get_state")["title"] == "Finale"
    # The intervening undo put Verse in effect. Returning directly to Finale skips Chorus.
    availability(empty, target + 3, True, False, back)


def test_an_instrument_undone_before_the_pick_is_registered_with_that_pick(empty):
    install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument="Violin")
    ask(empty, "create_track", track="Guide", instrument="Flute")
    with opened(empty["ws"]) as person:
        with before_write(empty, lambda: studio(person, "undo", {})) as undos:
            result = tool(empty, "set_track", {"track": "Lead", "instrument": 73})
    chosen = payload(result)
    assert chosen["revision"] == undos[0]["revision"] + 1
    assert [m.program for _, m in events(song_bytes(empty), "Lead") if m.type == "program_change"] == [73]
    undo = ask(empty, "revert")
    assert [row["revision"] for row in undo["undone"]] == [chosen["revision"]]
    assert chosen["instrument"] not in ask(empty, "get_state", detail="song")["library"]["instrument"]
