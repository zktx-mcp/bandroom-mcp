"""The project's active work and its backups (bandroom/works.py) and the log read from it (core/events.py), through
the Node host: run under Pyodide (tests/pyodide.mjs), skipped elsewhere."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

pytest.importorskip("bandroom_host")

from bandroom import db, host, works  # noqa: E402
from bandroom.core import exports  # noqa: E402
from bandroom.core.events import EventStore  # noqa: E402
from bandroom.core.lyrics import vocal_mix  # noqa: E402
from bandroom.core.state import NEW_SONG, SONG_INFO_SET  # noqa: E402
from bandroom.errors import BandroomError  # noqa: E402
from bandroom.workspace import Workspace  # noqa: E402

from .support import finished  # noqa: E402

SONG = {"title": "Song", **NEW_SONG, "main_app": "mcp-client"}
MADE = "2026-01-01T00:00:00.000Z"


@pytest.fixture
def ws(tmp_path):
    root = PurePosixPath(str(tmp_path))
    host.make_dir(root / ".bandroom")
    host.make_dir(root / "Work")
    return Workspace(root).found()


def names(ws: Workspace) -> list[str]:
    return sorted(name for name, _ in host.list_dir(ws.work_dir))


def refused(code: str, action, *args):
    with pytest.raises(BandroomError) as told:
        action(*args)
    assert told.value.code == code, told.value.message
    return told.value


def title(store: EventStore) -> str:
    return store.state["song"]["title"]


def work_format(path) -> int:
    with host.Db.open(path, readonly=True) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


# a work another Bandroom saved, by how it is refused and its work format
OTHERS = pytest.mark.parametrize(("code", "number"), [("WORK_NEWER", db.FORMAT + 1), ("WORK_OLDER", db.FORMAT - 1)])


def saved_by_another_bandroom(path, number: int) -> bytes:
    """The work file at ``path`` as a Bandroom of work format ``number`` leaves it: the same song under that number
    (what such a format holds differently is not made up here). Its bytes, for what must leave it as it is."""
    with host.Db.open(path) as conn:
        conn.script(f"PRAGMA user_version = {number}")
    return host.read_bytes(path)


def test_a_project_without_a_work_says_so_and_starts_one(ws):
    assert works.current(ws) is None
    refused("NO_WORK", lambda: EventStore.open(ws).state)
    made = works.new_work(ws, SONG)
    assert made["backup"] is None and made["work"]["origin"] == {"kind": "new"}
    assert names(ws) == ["work.bandroom"]
    store = EventStore.open(ws)
    assert title(store) == "Song" and store.latest_revision() == 2
    assert works.current(ws).id == made["work"]["id"] == store.work.id
    assert store.shown == {"project": list(ws.project), "work": made["work"]["id"]}


def test_backups_are_whole_copies_numbered_past_the_highest(ws):
    works.new_work(ws, SONG)
    store = EventStore.open(ws)
    store.append("human", SONG_INFO_SET, {"title": "Second"})
    assert works.backup(ws)["backup"] == "001.work.bak"
    host.rename(ws.work_dir / "001.work.bak", ws.work_dir / "001.first take.bak")
    made = works.backup(ws)
    assert made["backup"] == "002.work.bak" and made["work"]["id"] == store.work.id
    listed = works.backups(ws)  # as the studio's status lists them: numbers and names, from one listing
    assert listed == [{"number": 1, "file": "001.first take.bak"}, {"number": 2, "file": "002.work.bak"}]
    saved = works.backups(ws, saved=True)  # as get_backups lists them, with when each was saved
    assert [(b["number"], b["file"]) for b in saved] == [(1, "001.first take.bak"), (2, "002.work.bak")]
    assert all(b["saved"].endswith("Z") for b in saved)
    assert title(EventStore.private(ws.work_dir / "001.first take.bak")) == "Second"
    assert names(ws) == ["001.first take.bak", "002.work.bak", "work.bandroom"]


def test_a_restore_puts_a_stamped_copy_in_place_after_backing_up_the_work(ws):
    works.new_work(ws, SONG)
    store = EventStore.open(ws)
    store.append("human", SONG_INFO_SET, {"title": "Kept"})
    before = store.work
    saved = ws.work_dir / works.backup(ws)["backup"]
    source = host.read_bytes(saved)
    store.append("human", SONG_INFO_SET, {"title": "Later"})
    done = works.restore(ws, 1)
    assert done["restored"] == "001.work.bak" and done["backup"] == "002.work.bak"
    assert done["work"]["origin"] == {"kind": "restored", "backup": "001.work.bak"}
    assert done["work"]["id"] != before.id
    assert host.read_bytes(saved) == source  # the backup stays as it is
    assert title(store) == "Kept" and store.work.id == done["work"]["id"]
    assert title(EventStore.private(ws.work_dir / "002.work.bak")) == "Later"


def test_a_vocal_tracks_sends_are_kept_through_a_reopening_a_backup_and_a_restore(ws):
    works.new_work(ws, SONG)
    store = EventStore.open(ws)
    store.append("ai.main", "track_created", {"track": "lead", "kind": "vocal", "mix": {"reverb": 0, "delay": 70}})

    def mix(opened: EventStore) -> dict[str, int]:
        return vocal_mix(opened.state["tracks"]["lead"])

    kept = {"volume": 100, "pan": 64, "reverb": 0, "chorus": 0, "delay": 70}
    assert mix(store) == mix(EventStore.open(ws)) == kept
    works.backup(ws)
    store.append("human", "mix_set", {"tracks": {"lead": {"reverb": 90, "delay": None}}})
    assert mix(store) == mix(EventStore.open(ws)) == {**kept, "reverb": 90, "delay": 0}
    works.restore(ws, 1)
    assert mix(EventStore.open(ws)) == kept


def _sing_rows(conn) -> list[int]:
    """How many sing requests and steps a work file holds."""
    return [len(conn.execute(f"SELECT id FROM {table}")) for table in ("sing_requests", "sing_steps")]


def test_sing_requests_belong_to_their_work_alone(ws):
    """A request is of use only in the work it was asked in, and only while it is: the next request for its vocal track
    lets go of the others but those a call may still wait for (made at ``before`` or later: ended or not, the call that
    asked may still read how it stands) and the track's newest claimed one while it is not finished (a page may still be
    rendering it). None is in a backup, so a work put in place from one takes none up."""
    works.new_work(ws, SONG)
    later = "2026-01-01T00:05:00.000Z"  # when no call that asked at MADE waits any more
    track_ids = {"A": 3, "B": 4}  # two vocal tracks, by id

    def ask(conn, part, made=MADE):
        job = {"action": "ask", "revision": 2, "before": made, "request": {"track": track_ids[part], "input": "x", "agent": "ai.main", "made": made}}
        return conn.work(job)["request"]

    def step(conn, request, *names):
        for name in names:
            conn.work({"action": "step", "request": request, "step": name, "detail": "{}", "made": MADE, "needs": [], "unless": [name]})

    def kept(conn):
        return [row["id"] for row in conn.execute("SELECT id FROM sing_requests ORDER BY id")]

    with works.opened(ws) as (conn, _):
        withdrawn, ended, taken_over, claimed, pending = (ask(conn, "A") for _ in range(5))
        other = ask(conn, "B")
        step(conn, withdrawn, "withdrawn")
        step(conn, ended, "claimed", "finished")
        step(conn, taken_over, "claimed")  # its page closed: never finished, and a later one was claimed
        step(conn, claimed, "claimed")
        step(conn, other, "claimed")
        recent = ask(conn, "A")  # every one may still be waited for: none is let go
        assert kept(conn) == [withdrawn, ended, taken_over, claimed, pending, other, recent]
        newest = ask(conn, "A", later)
        assert kept(conn) == [claimed, other, newest]  # track A's newest claimed one, not finished, and track B's stay
        assert [(row["request"], row["step"]) for row in conn.execute("SELECT request, step FROM sing_steps ORDER BY id")] == [(claimed, "claimed"), (other, "claimed")]
        assert newest > recent > other  # an id is never used again
    works.backup(ws)
    with host.Db.open(ws.work_dir / "001.work.bak", readonly=True) as conn:
        assert _sing_rows(conn) == [0, 0]
    with works.opened(ws) as (conn, _):
        assert _sing_rows(conn) == [3, 2]  # the work backed up keeps its own
    works.restore(ws, 1)
    with works.opened(ws) as (conn, _):
        assert _sing_rows(conn) == [0, 0]


def test_the_work_keeps_each_mute_as_it_is_now(ws):
    """One setting per track, with no history of it: a setting put in place of another is a new row, so the newest id a
    poll compares changes with it."""
    works.new_work(ws, SONG)
    with works.opened(ws) as (conn, _):
        mute = lambda *rows: conn.work({"action": "mute", "revision": 2, "mutes": [dict(zip(("track", "muted"), row)) for row in rows]})["mutes"]  # noqa: E731
        first = mute((3, True), (4, True))
        again = mute((3, False))
        read = conn.work({"action": "read"})
    assert again > first and read["changes"]["mutes"] == again
    assert read["mutes"] == [{"track": 4, "muted": True}, {"track": 3, "muted": False}]


def test_a_new_draft_backs_up_the_work_and_starts_over(ws):
    works.new_work(ws, SONG)
    store = EventStore.open(ws)
    store.append("human", SONG_INFO_SET, {"title": "Old"})
    first = store.work.id
    made = works.new_work(ws, SONG)
    assert made["backup"] == "001.work.bak" and made["work"]["origin"] == {"kind": "draft"} and made["work"]["id"] != first
    assert title(store) == "Song" and store.latest_revision() == 2
    assert title(EventStore.private(ws.work_dir / "001.work.bak")) == "Old"


def test_an_action_for_one_work_is_refused_on_another(ws):
    first = works.new_work(ws, SONG)["work"]["id"]
    store = EventStore.open(ws)
    assert title(store) == "Song"
    works.new_work(ws, SONG)
    with store.expecting(first):
        refused("WORK_REPLACED", store.append, "human", SONG_INFO_SET, {"title": "Lost"})
    assert title(store) == "Song" and store.latest_revision() == 2


def test_the_reads_of_one_call_are_of_one_work(ws):
    first = works.new_work(ws, SONG)["work"]["id"]
    store = EventStore.open(ws)
    with store.reads() as read:
        store.state  # noqa: B018 (the call's first read)
        works.new_work(ws, SONG)
        refused("WORK_REPLACED", lambda: store.latest_revision())  # a later read of the same call: not of the new work
    assert [work.id for work in read] == [first]
    assert title(store) == "Song" and store.work.id != first  # the next call reads the work there now


def test_work_files_it_cannot_tell_apart_stop_everything(ws):
    works.new_work(ws, SONG)
    host.link(ws.work_dir / "work.bandroom", ws.work_dir / "other.bandroom")
    refused("WORK_AMBIGUOUS", lambda: EventStore.open(ws).state)
    refused("WORK_AMBIGUOUS", works.new_work, ws, SONG)
    host.unlink(ws.work_dir / "work.bandroom")
    refused("WORK_MISNAMED", lambda: EventStore.open(ws).state)
    refused("WORK_MISNAMED", works.new_work, ws, SONG)
    assert names(ws) == ["other.bandroom"]


def test_a_backup_is_found_by_its_number_alone(ws):
    works.new_work(ws, SONG)
    works.backup(ws)
    refused("NO_SUCH_BACKUP", works.restore, ws, 2)
    host.link(ws.work_dir / "001.work.bak", ws.work_dir / "1.again.bak")
    refused("BACKUP_AMBIGUOUS", works.restore, ws, 1)
    host.rename(host.stage(ws.work_dir, "broken", b"not a database"), ws.work_dir / "003.broken.bak")
    refused("RESTORE_FAILED", works.restore, ws, 3)
    assert names(ws) == ["001.work.bak", "003.broken.bak", "1.again.bak", "work.bandroom"]


def test_a_work_that_does_not_read_back_as_a_song_is_never_replaced(ws):
    works.new_work(ws, SONG)
    works.backup(ws)
    host.unlink(ws.work_dir / "work.bandroom")
    host.Db.open(ws.work_dir / "work.bandroom").close()  # an SQLite file at the active path, holding no song
    for action, args in ((works.new_work, (ws, SONG)), (works.restore, (ws, 1)), (works.backup, (ws,))):
        refused("BAD_EVENT_LOG", action, *args)
    assert names(ws) == ["001.work.bak", "work.bandroom"]  # no backup of it, nothing put in its place, nothing left over


def test_a_work_is_made_with_this_bandrooms_work_format_and_its_copies_carry_it(ws):
    """Only making a work sets the number (``db.create``). A backup and the copy a restore puts in place are copies of
    the file, its number included, and each was opened by the same check on the way."""
    works.new_work(ws, SONG)
    works.backup(ws)
    works.restore(ws, 1)
    assert names(ws) == ["001.work.bak", "002.work.bak", "work.bandroom"]
    assert [work_format(ws.work_dir / name) for name in names(ws)] == [db.FORMAT] * 3


@OTHERS
def test_a_work_another_bandroom_saved_is_refused_at_every_opening_and_left_as_it_is(ws, code, number):
    """The work format is checked each time the file is opened (``db.open_existing``): a store that read the work
    before is refused like one that opens it first. What backs up the work there before replacing it (a restore, a new
    draft) makes nothing: the file keeps every byte, and Work/ holds what it held."""
    works.new_work(ws, SONG)
    works.backup(ws)
    store = EventStore.open(ws)
    assert title(store) == "Song"  # read, and its state kept, while the work was this Bandroom's
    saved = saved_by_another_bandroom(ws.work_dir / "work.bandroom", number)
    told = refused(code, lambda: store.state)
    assert told.where == "work" and "do not move, rename or replace it" in told.hint
    refused(code, store.append, "human", SONG_INFO_SET, {"title": "Lost"})
    refused(code, lambda: EventStore.open(ws).state)
    for action, args in ((works.current, (ws,)), (works.backup, (ws,)), (works.new_work, (ws, SONG)), (works.restore, (ws, 1))):
        refused(code, action, *args)
    assert host.read_bytes(ws.work_dir / "work.bandroom") == saved
    assert names(ws) == ["001.work.bak", "work.bandroom"]


@OTHERS
def test_a_backup_another_bandroom_saved_is_not_restored(ws, code, number):
    first = works.new_work(ws, SONG)["work"]["id"]
    works.backup(ws)
    saved = saved_by_another_bandroom(ws.work_dir / "001.work.bak", number)
    told = refused(code, works.restore, ws, 1)  # not RESTORE_FAILED: the backup is a song, and stays one
    assert "001.work.bak" in told.message
    assert host.read_bytes(ws.work_dir / "001.work.bak") == saved
    assert names(ws) == ["001.work.bak", "work.bandroom"] and works.current(ws).id == first
    assert title(EventStore.open(ws)) == "Song" and works.backup(ws)["backup"] == "002.work.bak"  # the work there is as usable as before


def test_what_is_put_in_place_stays_and_a_failure_after_it_says_so(ws, monkeypatch):
    """Once a work or a backup is in Work/, that is the outcome: a failure after it (here Work/ not written to the disk)
    is told with what was put there, never as nothing done, and nothing is undone."""
    sync = host.sync

    def failing(path):
        if str(path) == str(ws.work_dir):
            raise OSError(5, "Input/output error")
        sync(path)

    monkeypatch.setattr(host, "sync", failing)
    told = refused("WORK_UNCONFIRMED", works.new_work, ws, SONG)
    assert "put in place as the active work" in told.message and "Input/output error" in told.message
    assert names(ws) == ["work.bandroom"]
    told = refused("WORK_UNCONFIRMED", works.backup, ws)
    assert "Work/001.work.bak was made" in told.message and names(ws) == ["001.work.bak", "work.bandroom"]
    monkeypatch.setattr(host, "sync", sync)
    assert title(EventStore.open(ws)) == "Song" and works.current(ws).origin == {"kind": "new"}


def test_an_export_goes_in_place_only_while_its_work_is_the_active_one(ws, monkeypatch):
    """The person is asked before a file there is replaced; meanwhile the song may move on, or another work may be put
    in place. A revision of the same work is still written as it was read; the song of a work put away is not."""
    works.new_work(ws, SONG)
    store = EventStore.open(ws)
    store.append("human", SONG_INFO_SET, {"title": "Snapshot"})
    out = Path(str(ws.root)) / "song.mid"
    meanwhile = []

    async def replace(command, timeout):
        meanwhile.pop()()
        return host.Ran(0, None, False, b"Replace\n", "")

    monkeypatch.setattr(exports, "run_dialog", replace)
    out.write_bytes(b"the person's file")
    meanwhile.append(lambda: EventStore.open(ws).append("human", SONG_INFO_SET, {"title": "Later"}))
    done = finished(exports.export_project(store, ws, at_revision=3, out=out))
    assert done["revision"] == 3 and out.read_bytes() != b"the person's file"

    out.write_bytes(b"the person's file")
    meanwhile.append(lambda: works.new_work(ws, SONG))
    refused("WORK_REPLACED", lambda: finished(exports.export_project(store, ws, out=out)))
    assert out.read_bytes() == b"the person's file" and sorted(p.name for p in out.parent.iterdir() if p.name.endswith(".tmp")) == []


def test_a_change_of_the_work_decided_from_another_is_refused(ws):
    first = works.new_work(ws, SONG)["work"]["id"]
    works.backup(ws)
    for action, args in ((works.new_work, (ws, SONG)), (works.restore, (ws, 1)), (works.backup, (ws,))):
        refused("WORK_REPLACED", lambda: action(*args, expect="another work"))
    assert names(ws) == ["001.work.bak", "work.bandroom"] and works.current(ws).id == first
    assert works.restore(ws, 1, expect=first)["backup"] == "002.work.bak"


def test_no_link_is_followed_in_or_to_work(ws):
    from pathlib import Path

    works.new_work(ws, SONG)
    works.backup(ws)
    work = Path(str(ws.work_dir))
    (work / "002.linked.bak").symlink_to(work / "001.work.bak")
    refused("RESTORE_FAILED", works.restore, ws, 2)
    assert works.backup(ws)["backup"] == "003.work.bak"  # the link keeps its number
    elsewhere = Path(str(ws.root)) / "Elsewhere"
    work.rename(elsewhere)
    work.symlink_to(elsewhere)
    refused("WORK_MISNAMED", lambda: EventStore.open(ws).state)
    refused("WORK_MISNAMED", works.backups, ws)


def test_another_project_put_in_the_folder_is_not_read(ws):
    works.new_work(ws, SONG)
    host.rename(ws.dot, ws.root / ".old")
    host.make_dir(ws.dot)
    refused("PROJECT_REPLACED", lambda: EventStore.open(ws).state)
