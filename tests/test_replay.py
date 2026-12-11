import sqlite3
import threading

import pytest

from bandroom.core import replay
from bandroom.core.events import EventStore
from bandroom.core.rules import prepare
from bandroom.core.state import state_hash
from bandroom.core.tracks import create_track

from .conftest import new_occurrences, build_song


def test_a_write_makes_the_state_a_replay_of_its_record_gives_and_keeps_nothing_of_the_callers(store):
    build_song(store)
    clips = [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "E4", "duration": "4n"}]}]
    prepared = prepare(store.state, "ai.main", "clips_written", {"track": "Piano", "clips": clips})
    appended = store.append("ai.main", "clips_written", {"track": "Piano", "clips": clips})
    clips[0]["notes"].clear()  # the caller goes on using its objects, and those it was given back
    appended.payload["clips"][0]["clip"]["notes"].clear()
    prepared.payload["clips"][0]["clip"]["notes"].clear()
    assert state_hash(prepared.after) == state_hash(replay.replay(store.conn)) == store.state_hash()


def test_state_at_a_past_event(store):
    before = store.latest_revision()
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")})
    piano = create_track(store, "ai.main", "Piano", "Acoustic Grand Piano")["revision"]
    create_track(store, "ai.main", "Drums", "drums")
    assert store.state_at(before)["structure"] is None
    assert "Piano" in store.state_at(piano)["tracks"] and "Drums" not in store.state_at(piano)["tracks"]


def test_events_are_append_only(store):
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute("UPDATE events SET author = 'x' WHERE revision = 1")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute("DELETE FROM events WHERE revision = 1")


def test_another_writer_is_picked_up(project, store):
    other = EventStore.open(project.workspace.db_path)
    try:
        other.append("human", "library_added", {"item_id": "keys.piano", "kind": "instrument", "body": {"program": 0}})
    finally:
        other.close()
    assert "keys.piano" in store.state["library"]


def test_concurrent_writers_leave_no_gaps(project):
    stores = [EventStore.open(project.workspace.db_path) for _ in range(4)]
    errors: list[BaseException] = []

    def write(store, n):
        try:
            for i in range(10):
                store.append("human", "library_added", {"item_id": f"motif.w{n}_{i}", "kind": "motif", "body": {}})
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(s, n)) for n, s in enumerate(stores)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for s in stores:
        s.close()
    assert not errors
    check = EventStore.open(project.workspace.db_path)
    try:
        revisions = [row[0] for row in check.conn.execute("SELECT revision FROM events ORDER BY revision")]
    finally:
        check.close()
    assert revisions == list(range(1, 2 + 40 + 1))


def test_reverts_to_the_same_revision_each_bring_it_back(store):
    """A state the log goes back to more than once is copied for each use but the last, which takes it as it is."""
    build_song(store)
    back_to = store.latest_revision()
    for name in ("Keys", "Pad"):
        create_track(store, "ai.main", name, "Electric Piano 1")
        store.append("human", "reverted", {"to_revision": back_to})
        assert set(store.state["tracks"]) == set(store.state_at(back_to)["tracks"]) == {"Piano", "Drums"}
    assert state_hash(replay.replay(store.conn)) == store.state_hash()
