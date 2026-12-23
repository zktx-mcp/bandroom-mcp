import pytest

from bandroom.core import replay
from bandroom.core.events import EventStore
from bandroom.core.rules import prepare
from bandroom.core.state import state_hash
from bandroom.core.tracks import create_track
from bandroom.host import DbError

from .conftest import build_song, new_occurrences
from .support import work_file


def test_a_write_makes_the_state_a_replay_of_its_record_gives_and_keeps_nothing_of_the_callers(store):
    build_song(store)
    clips = [{"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "E4", "duration": "4n"}]}]
    prepared = prepare(store.state, "ai.main", "clips_written", {"track": "Piano", "clips": clips})
    appended = store.append("ai.main", "clips_written", {"track": "Piano", "clips": clips})
    clips[0]["notes"].clear()  # the caller goes on using its objects, and those it was given back
    appended.payload["clips"][0]["clip"]["notes"].clear()
    prepared.payload["clips"][0]["clip"]["notes"].clear()
    with work_file(store.ws) as conn:
        replayed = replay.replay(conn)
    assert state_hash(prepared.after) == state_hash(replayed) == store.state_hash()


def test_state_at_a_past_event(store):
    before = store.latest_revision()
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")})
    piano = create_track(store, "ai.main", "Piano", "Acoustic Grand Piano")["revision"]
    create_track(store, "ai.main", "Drums", "drums")
    assert store.state_at(before)["structure"] is None
    assert "Piano" in store.state_at(piano)["tracks"] and "Drums" not in store.state_at(piano)["tracks"]


def test_events_are_append_only(store):
    with work_file(store.ws) as conn:
        for change in ("UPDATE events SET author = 'x' WHERE revision = 1", "DELETE FROM events WHERE revision = 1"):
            with pytest.raises(DbError, match="append-only"):
                conn.run(change)
    assert store.events(until=1)[0].author == "human"


def test_another_writer_is_picked_up(project, store):
    assert "keys.piano" not in store.state["library"]  # this store's state is cached from here
    EventStore.open(project.workspace).append("human", "library_added", {"item_id": "keys.piano", "kind": "instrument", "body": {"program": 0}})
    assert "keys.piano" in store.state["library"]


def test_writers_taking_turns_leave_no_gaps(project):
    """Four writers of one project, each with its own cached state, writing in turn: each write is decided on the log
    as the others left it and takes the next revision. Writers in separate processes at the same moment, kept apart by
    the project's gate and the write's own transaction (``EventStore.append``), are checked by ``test/boundaries.test.mjs``."""
    stores = [EventStore.open(project.workspace) for _ in range(4)]
    for store in stores:
        store.state  # noqa: B018 (each caches the log as it is before the others write)
    made = [store.append("human", "library_added", {"item_id": f"motif.w{n}_{i}", "kind": "motif", "body": {}}).revision
            for i in range(10) for n, store in enumerate(stores)]
    assert made == list(range(3, 2 + 40 + 1))
    with work_file(project.workspace) as conn:
        revisions = [row[0] for row in conn.execute("SELECT revision FROM events ORDER BY revision")]
    assert revisions == list(range(1, 2 + 40 + 1))
    assert all(store.state["revision"] == 42 for store in stores)


def test_reverts_to_the_same_revision_each_bring_it_back(store):
    """A state the log goes back to more than once is copied for each use but the last, which takes it as it is."""
    build_song(store)
    back_to = store.latest_revision()
    for name in ("Keys", "Pad"):
        create_track(store, "ai.main", name, "Electric Piano 1")
        store.append("human", "reverted", {"to_revision": back_to})
        assert set(store.state["tracks"]) == set(store.state_at(back_to)["tracks"]) == {"Piano", "Drums"}
    with work_file(store.ws) as conn:
        replayed = replay.replay(conn)
    assert state_hash(replayed) == store.state_hash()
