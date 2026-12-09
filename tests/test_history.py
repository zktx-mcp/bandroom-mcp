"""History: undo, redo and reverting to an earlier revision, from the tools and the studio."""

from __future__ import annotations

import http.client
import json

import pytest

from bandroom.core import history, replay, tagging
from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.studio.server import StudioServer
from tests.conftest import build_song

from .test_server import error, payload, tool
from .test_studio import get, studio  # noqa: F401
from .test_write_tools import empty  # noqa: F401

NOTE = {"position": "1:1:0", "pitch": "E4", "duration": 960, "velocity": 70}


def build(song) -> None:
    payload(tool(song, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    payload(tool(song, "create_track", {"track": "Lead", "instrument": "Flute"}))
    payload(tool(song, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]}))


def notes(song) -> list:
    return payload(tool(song, "get_state", {"detail": "notes", "section": "A", "track": "Lead"}))["notes"]


def test_undo_steps_back_one_change_at_a_time(empty) -> None:  # noqa: F811
    build(empty)
    first = export_bytes(empty["store"].state).data
    payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": "A", "kind": "notes", "notes": [{**NOTE, "pitch": "G4"}]}]}))
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": 20}}))
    undone = payload(tool(empty, "revert"))
    assert [c["type"] for c in undone["undone"]] == ["track_updated"] and undone["can_redo"] is True
    assert payload(tool(empty, "get_state"))["tracks"][0]["mix"]["pan"] == 64 and notes(empty)[0][1] == "G4"
    undone = payload(tool(empty, "revert"))
    assert [c["type"] for c in undone["undone"]] == ["clips_written"] and notes(empty)[0][1] == "E4"
    assert export_bytes(empty["store"].state).data == first  # exactly the song as it was
    # The log only grows: the two changes and the two steps back are all there.
    changes = payload(tool(empty, "get_history"))["changes"]
    assert [c["type"] for c in changes[:4]] == ["reverted", "reverted", "track_updated", "clips_written"]
    assert [c.get("in_effect") for c in changes[2:5]] == [False, False, True]


def test_redo_brings_changes_back_until_something_new_happens(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": 20}}))
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"volume": 50}}))
    with_both = state_hash({**empty["store"].state, "revision": 0})
    store = empty["store"]
    history.undo(store, "human")
    history.undo(store, "human")
    assert payload(tool(empty, "get_state"))["tracks"][0]["mix"] == {"volume": 96, "pan": 64, "reverb": 55, "chorus": 0}
    back = history.redo(store, "human")
    assert [c["type"] for c in back["redone"]] == ["track_updated"] and back["can_redo"] is True
    assert payload(tool(empty, "get_state"))["tracks"][0]["mix"]["pan"] == 20
    history.redo(store, "human")
    assert state_hash({**store.state, "revision": 0}) == with_both and history.status(store)["can_redo"] is False
    # A new change after an undo ends the chance to redo.
    history.undo(store, "human")
    payload(tool(empty, "set_track", {"track": "Lead", "style": "airy"}))
    assert history.status(store)["can_redo"] is False
    assert error(tool(empty, "revert", {"to_revision": 0}))["code"] == "BAD_REVISION"


def test_reverting_to_an_earlier_revision_and_undoing_that(empty) -> None:  # noqa: F811
    build(empty)
    after_build = empty["store"].latest_revision()
    at_creation = after_build - 3  # the song as it was created: build() made a structure, a track (with its instrument) and a clip
    full = state_hash({**empty["store"].state, "revision": 0})
    reverted = payload(tool(empty, "revert", {"to_revision": at_creation}))
    assert {c["type"] for c in reverted["undone"]} >= {"structure_set", "track_created", "clips_written"}
    assert payload(tool(empty, "get_state"))["tracks"] == []
    # History is a change too, so it can be undone: revert the point before it.
    payload(tool(empty, "revert", {"to_revision": after_build}))
    assert state_hash({**empty["store"].state, "revision": 0}) == full
    assert error(tool(empty, "revert", {"to_revision": empty["store"].latest_revision()}))["code"] == "NO_CHANGE"
    assert error(tool(empty, "revert", {"to_revision": 999}))["code"] == "BAD_REVISION"
    # The song cannot be reverted past its creation (which would remove the main agent itself).
    too_far = error(tool(empty, "revert", {"to_revision": at_creation - 1}))
    assert too_far["code"] == "BAD_REVISION" and "created" in too_far["hint"]


def test_nothing_to_undo_on_a_fresh_song(empty) -> None:  # noqa: F811
    assert error(tool(empty, "revert"))["code"] == "NOTHING_TO_UNDO"
    assert history.status(empty["store"]) == {"revision": empty["store"].latest_revision(), "can_undo": False, "can_redo": False}


def test_replay_gives_the_same_state_with_reverts_in_the_log(empty) -> None:  # noqa: F811
    build(empty)
    payload(tool(empty, "set_track", {"track": "Lead", "mix": {"pan": 20}}))
    payload(tool(empty, "revert"))
    payload(tool(empty, "set_track", {"track": "Lead", "style": "airy"}))
    payload(tool(empty, "revert", {"to_revision": 3}))
    live = state_hash(empty["store"].state)
    reopened = EventStore.open(empty["ws"].db_path)
    try:
        assert state_hash(reopened.state) == live  # rebuilt from the log alone
        assert state_hash(reopened.state_at(empty["store"].latest_revision() - 1)) != live
    finally:
        reopened.close()


def post(server: StudioServer, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    conn.request("POST", path, body=b"", headers={"Content-Length": "0"})
    res = conn.getresponse()
    out = (res.status, json.loads(res.read()))
    conn.close()
    return out


def test_the_studio_undoes_and_redoes_as_the_person(studio: StudioServer) -> None:  # noqa: F811
    assert json.loads(get(studio, "/api/status")[1]) == {"revision": studio.store.latest_revision(), "can_undo": True, "can_redo": False}
    status, body = post(studio, "/api/undo")
    assert status == 200 and body["undone"][0]["type"] == "clips_written" and body["can_redo"] is True
    assert "Drums" not in studio.store.state["clips"] or not studio.store.state["clips"]["Drums"]
    status, body = post(studio, "/api/redo")
    assert status == 200 and body["can_redo"] is False and studio.store.state["clips"]["Drums"]
    last = studio.store.events()[-1]
    assert (last.author, last.type, last.payload["step"]) == ("human", "reverted", "redo")
    assert post(studio, "/api/redo")[1]["error"]["code"] == "NOTHING_TO_REDO"


def test_revert_many_times_keeps_replay_to_one_pass(empty, monkeypatch) -> None:  # noqa: F811
    """Undo and redo point at earlier points of the log, some of them revert events themselves; a replay still applies each event once."""
    from bandroom.core import fold, replay

    build(empty)
    store = empty["store"]
    for _ in range(30):
        history.undo(store, "human")
        history.redo(store, "human")
    applied = 0
    real = fold.apply_event

    def counting(*args, **kwargs):
        nonlocal applied
        applied += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(fold, "apply_event", counting)
    rebuilt = replay.replay(store.conn)
    assert applied == store.latest_revision()  # each event once
    assert state_hash(rebuilt) == store.state_hash()
    assert notes(empty)[0][1] == "E4"


def test_a_revert_reaches_another_process(project) -> None:
    ws = project.workspace
    store = EventStore.open(ws.db_path)
    other = EventStore.open(ws.db_path)
    try:
        build_song(store)
        assert other.state["revision"] == store.latest_revision()  # the other process has caught up to here
        history.undo(store, "human")
        history.undo(store, "human")
        history.redo(store, "human")
        history.revert_to(store, "human", 4)
        history.undo(store, "human")
        # A reader that was already open and a replay from the start agree with the writer.
        assert state_hash(other.state) == state_hash(replay.replay(store.conn)) == store.state_hash()
    finally:
        store.close()
        other.close()


def test_the_studio_reads_the_log_only_when_it_grew(studio: StudioServer, monkeypatch) -> None:  # noqa: F811
    calls = 0
    real = history.status

    def counting(store):
        nonlocal calls
        calls += 1
        return real(store)

    monkeypatch.setattr(history, "status", counting)
    first = json.loads(get(studio, "/api/status")[1])
    assert json.loads(get(studio, "/api/status")[1]) == first and calls == 1
    studio.store.append("ai.main", "track_updated", {"track": "Piano", "style": "louder"})
    assert json.loads(get(studio, "/api/status")[1])["revision"] == first["revision"] + 1 and calls == 2


def test_a_midi_file_that_cannot_be_written_does_not_hide_the_change(studio: StudioServer, monkeypatch) -> None:  # noqa: F811
    from bandroom.core import exports
    from bandroom.workspace import MAIN_AGENT_ID, load_config

    song = {"ws": studio.ws, "store": studio.store, "token": load_config(studio.ws)["agents"][MAIN_AGENT_ID]["token"]}

    def refuse(path, data):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(exports, "atomic_write_bytes", refuse)
    before = studio.store.latest_revision()
    # From the studio: the undo is made and answered, with the trouble told alongside.
    status, body = post(studio, "/api/undo")
    assert status == 200 and body["revision"] == before + 1 and body["export_warning"]["code"] == "EXPORT_FAILED"
    # From a tool: the change is recorded and its revision returned.
    changed = payload(tool(song, "set_track", {"track": "Piano", "style": "sparse, low"}))
    assert changed["revision"] == before + 2 and changed["export_warning"]["code"] == "EXPORT_FAILED" and changed["export_warning"]["hint"]


def test_a_revert_to_the_song_as_it_already_is_is_refused_and_keeps_the_redo(store: EventStore) -> None:
    build_song(store)
    store.append("ai.main", "track_updated", {"track": "Piano", "style": "loud"})
    undone_to = history.undo(store, "human")["reverted_to"]
    tagging.create_tag(store, "human", text="a note about the song")
    before = store.latest_revision()
    with pytest.raises(BandroomError) as refused:
        history.revert_to(store, "human", undone_to)
    assert refused.value.code == "NO_CHANGE"
    assert store.latest_revision() == before and history.status(store)["can_redo"]
