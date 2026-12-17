"""What a write does is decided at the transaction boundary, from the log as it stands there, and its answer is made
in one place from what was submitted."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from .authority_support import ask, events, install, request, start, studio, track_ref, track_row, write
from .conftest import REFERENCE_FORM, error, opened, payload, reference_name, reference_song, tool
from .midi_view import song_bytes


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
        sizes[field] = len(reply.content[0].text.encode())
        if not isinstance(body[field], list):  # given by whose they are: it says where to read them
            assert "get_" in str(body[field].get("read_more", "")), body
    assert max(sizes.values()) <= 2048, sizes


@contextmanager
def before_write(session, action):
    """Let another connection finish a real edit immediately before BEGIN IMMEDIATE."""
    conn = session["store"].conn
    outcomes = []

    def trace(sql):
        if not outcomes and sql.lstrip().upper().startswith("BEGIN IMMEDIATE"):
            try:
                outcomes.append(action())
            except Exception as exc:  # sqlite otherwise swallows trace callback failures
                outcomes.append(exc)

    conn.set_trace_callback(trace)
    try:
        yield outcomes
    finally:
        conn.set_trace_callback(None)
    assert outcomes, "No write transaction observed"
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
