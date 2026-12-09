import sqlite3
import threading

import pytest

from bandroom.core import replay
from bandroom.core.events import EventStore
from bandroom.core.state import state_hash
from bandroom.errors import BandroomError

from .conftest import build_song


def test_a_full_replay_gives_the_state_the_store_built_as_it_went(store):
    build_song(store)
    assert state_hash(replay.replay(store.conn)) == store.state_hash()


def test_state_at_a_past_event(store):
    build_song(store)
    assert store.state_at(2)["structure"] is None
    assert "Piano" in store.state_at(6)["tracks"] and "Drums" not in store.state_at(6)["tracks"]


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
