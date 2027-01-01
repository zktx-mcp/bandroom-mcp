"""Independent work files, save points (bandroom/works.py) and the log read from it (core/events.py), through
the Node host: run under Pyodide (tests/pyodide.mjs), skipped elsewhere."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

pytest.importorskip("bandroom_host")

from bandroom import db, host, works  # noqa: E402
from bandroom.core import exports, tagging  # noqa: E402
from bandroom.core.events import EventStore  # noqa: E402
from bandroom.core.lyrics import vocal_mix  # noqa: E402
from bandroom.core.state import NEW_SONG, SONG_INFO_SET  # noqa: E402
from bandroom.errors import BandroomError  # noqa: E402
from bandroom.workspace import Workspace
from bandroom.server import create_server  # noqa: E402

from .conftest import call, error, finished, payload, tool  # noqa: E402

SONG = {"title": "Song", **NEW_SONG, "main_app": "mcp-client"}
MADE = "2026-01-01T00:00:00.000Z"


@pytest.fixture
def ws(tmp_path):
    root = PurePosixPath(str(tmp_path))
    host.make_dir(root / ".bandroom")
    host.make_dir(root / "works")
    return Workspace(root).found()


def names(ws: Workspace) -> list[str]:
    return sorted(name for name, _ in host.list_dir(ws.works_dir))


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
    assert works.get_works(ws) == {"target": None, "works": []}
    refused("NO_WORK", lambda: EventStore.open(ws).state)
    made = works.new_work(ws, "first.bandroom", SONG)
    assert made.file == "first.bandroom"
    assert names(ws) == ["first.bandroom"]
    store = EventStore.open(ws)
    assert title(store) == "Song" and store.latest_revision() == 2
    assert works.open_work(ws, "first.bandroom") == made == store.work
    assert store.shown == {"project": list(ws.project), "file": made.file, "work": store.work.id}


def test_named_point_replays_exact_history_locks_annotations_and_mix(song):
    ws, store = song["ws"], song["store"]
    client = create_server(store, ws)
    tagging.create_tag(store, "human", text="Keep this", tag="hook", tracks=["Piano"], from_bar=1)
    store.append("human", "track_updated", {"track": "Piano", "owner": "human"})
    store.append("ai.main", "track_created", {"track": "lead", "kind": "vocal", "mix": {"reverb": 0, "delay": 70}})
    before = store.events()
    point = payload(call(client, "save_point", {"name": "First arrangement"}))["save_point"]
    assert point["revision"] == len(before) and point["saved"].endswith("Z")
    assert names(ws) == ["song.bandroom"] and store.events() == before
    store.append("human", "mix_set", {"tracks": {"lead": {"reverb": 90, "delay": None}}})
    later = store.state
    source = host.read_bytes(ws.works_dir / "song.bandroom")
    result = payload(call(client, "copy_work", {"file": "take.bandroom", "save_point": point["id"]}))
    assert result["target"] == "song.bandroom" and result["origin"]["save_point"] == point
    assert host.read_bytes(ws.works_dir / "song.bandroom") == source
    payload(call(client, "open_work", {"file": "take.bandroom"}))
    assert payload(call(client, "join"))["work"]["file"] == "take.bandroom"
    store = EventStore.open(ws, file="take.bandroom")
    assert store.events() == before and EventStore.open(ws, file="take.bandroom").state == store.state
    assert vocal_mix(store.state["tracks"]["lead"]) == {"volume": 100, "pan": 64, "reverb": 0, "delay": 70, "chorus": 0}
    assert error(call(client, "delete_tag", {"tag": "hook"}))["code"] == "NOT_AUTHOR"
    assert error(call(client, "delete_track", {"track": "Piano"}))["code"] == "NOT_OWNER"
    assert payload(call(client, "get_save_points"))["save_points"] == []
    payload(call(client, "set_song_info", {"title": "Second"}))
    other = payload(call(client, "save_point", {"name": point["name"]}))["save_point"]
    assert other["id"] != point["id"]
    assert payload(call(client, "get_save_points", {"file": "song.bandroom"}))["save_points"] == [point]
    assert error(call(client, "copy_work", {"file": "wrong.bandroom", "save_point": point["id"]}))["code"] == "NO_SUCH_SAVE_POINT"
    assert names(ws) == ["song.bandroom", "take.bandroom"] and title(store) == "Second"
    payload(call(client, "open_work", {"file": "song.bandroom"}))
    assert EventStore.open(ws, file="song.bandroom").state == later and work_format(ws.works_dir / "take.bandroom") == db.FORMAT


def _sing_rows(conn) -> list[int]:
    """How many sing requests and steps a work file holds."""
    return [len(conn.execute(f"SELECT id FROM {table}")) for table in ("sing_requests", "sing_steps")]


def test_sing_requests_belong_to_their_work_alone(ws):
    """A request is of use only in the work it was asked in, and only while it is: the next request for its vocal track
    lets go of the others but those a call may still wait for (made at ``before`` or later: ended or not, the call that
    asked may still read how it stands) and the track's newest claimed one while it is not finished (a page may still be
    rendering it). No copy takes over pending requests."""
    works.new_work(ws, "first.bandroom", SONG)
    later = "2026-01-01T00:05:00.000Z"  # when no call that asked at MADE waits any more
    track_ids = {"A": 3, "B": 4}  # two vocal tracks, by id

    def ask(conn, part, made=MADE):
        job = {"action": "ask", "work": active.id, "revision": 2, "before": made, "request": {"track": track_ids[part], "input": "x", "agent": "ai.main", "made": made}}
        return conn.work(job)["request"]

    def step(conn, request, *names):
        for name in names:
            conn.work({"action": "step", "work": active.id, "request": request, "step": name, "detail": "{}", "made": MADE, "needs": [], "unless": [name]})

    def kept(conn):
        return [row["id"] for row in conn.execute("SELECT id FROM sing_requests ORDER BY id")]

    with works.opened(ws) as (conn, active):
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
    works.copy_work(ws, "copy.bandroom", None, target=active)
    with host.Db.open(ws.works_dir / "copy.bandroom", readonly=True) as conn:
        assert _sing_rows(conn) == [0, 0]
    with works.opened(ws, file=active.file) as (conn, _):
        assert _sing_rows(conn) == [3, 2]
    store = EventStore.open(ws, file="copy.bandroom")
    assert store.work_job({"action": "read"})["requests"] == []
    # A filesystem copy contains the request rows, but cannot take over or display them.
    Path(str(ws.works_dir / "raw.bandroom")).write_bytes(host.read_bytes(ws.works_dir / active.file))
    store = EventStore.open(ws, file="raw.bandroom")
    assert store.work_job({"action": "read"})["requests"] == []
    with pytest.raises(host.WorkExit) as stopped:
        store.work_job({"action": "steps", "request": claimed})
    assert stopped.value.status == 6  # MISSING


def test_the_work_keeps_each_mute_as_it_is_now(ws):
    """One setting per track, with no history of it: a setting put in place of another is a new row, so the newest id a
    poll compares changes with it."""
    works.new_work(ws, "first.bandroom", SONG)
    with works.opened(ws) as (conn, active):
        mute = lambda *rows: conn.work({"action": "mute", "revision": 2, "mutes": [dict(zip(("track", "muted"), row)) for row in rows]})["mutes"]  # noqa: E731
        first = mute((3, True), (4, True))
        again = mute((3, False))
        read = conn.work({"action": "read", "work": active.id})
    assert again > first and read["changes"]["mutes"] == again
    assert read["mutes"] == [{"track": 4, "muted": True}, {"track": 3, "muted": False}]


def test_a_duplicate_and_a_replacement_with_identical_contents_are_distinct_works(ws):
    first = works.new_work(ws, "first.bandroom", SONG)
    store = EventStore.open(ws, file=first.file)
    path = Path(str(ws.works_dir))
    source = (path / first.file).read_bytes()
    (path / "other.bandroom").write_bytes(source)
    refused("WORK_AMBIGUOUS", lambda: EventStore.open(ws).state)
    assert works.get_works(ws)["target"] is None
    assert works.open_work(ws, first.file) == first
    with store.reads():
        assert title(store) == "Song"
        second = works.open_work(ws, "other.bandroom")
        assert second.id != first.id and store.latest_revision() == 2
        (path / first.file).rename(path / "aside")
        (path / first.file).write_bytes(source)
        refused("WORK_REPLACED", store.latest_revision)
    with store.expecting(first.id):
        refused("WORK_REPLACED", store.append, "human", SONG_INFO_SET, {"title": "Lost"})
    assert title(store) == "Song" and store.work.id != first.id
    assert (path / first.file).read_bytes() == (path / "other.bandroom").read_bytes() == source


def test_missing_or_unreadable_target_is_never_replaced_with_a_sibling(ws):
    first = works.new_work(ws, "first.bandroom", SONG)
    client = create_server(EventStore.open(ws), ws)
    assert payload(call(client, "join"))["work"]["file"] == first.file
    works.new_work(ws, "second.bandroom", SONG)
    path = Path(str(ws.works_dir))
    (path / first.file).rename(path / "aside")
    assert error(call(client, "join"))["code"] == "NO_WORK"
    assert error(call(client, "set_song_info", {"title": "Lost"}))["code"] == "NO_WORK"
    (path / first.file).write_bytes(b"not a database")
    assert error(call(client, "join"))["code"] == "BAD_EVENT_LOG"
    listed = payload(call(client, "get_works"))
    assert listed["works"][0]["unavailable"]["code"] == "BAD_EVENT_LOG"
    assert listed["works"][1]["file"] == "second.bandroom" and "unavailable" not in listed["works"][1]
    works.new_work(ws, "third.bandroom", SONG)
    payload(call(client, "open_work", {"file": "second.bandroom"}))
    assert error(call(client, "open_work", {"file": first.file}))["code"] == "BAD_EVENT_LOG"
    assert payload(call(client, "get_works"))["target"] == "second.bandroom"
    assert (path / first.file).read_bytes() == b"not a database"
    assert payload(call(client, "join"))["work"]["file"] == "second.bandroom"


@OTHERS
def test_an_incompatible_work_is_left_intact_and_other_works_can_open(ws, code, number):
    works.new_work(ws, "first.bandroom", SONG)
    store = EventStore.open(ws)
    assert title(store) == "Song"
    path = ws.works_dir / "first.bandroom"
    saved = saved_by_another_bandroom(path, number)
    refused(code, lambda: store.state)
    refused(code, store.append, "human", SONG_INFO_SET, {"title": "Lost"})
    refused(code, lambda: works.copy_work(ws, "lost.bandroom", None, target=None))
    refused(code, works.get_save_points, ws, "first.bandroom")
    works.new_work(ws, "second.bandroom", SONG)
    works.open_work(ws, "second.bandroom")
    refused(code, works.open_work, ws, "first.bandroom")
    assert host.read_bytes(path) == saved and names(ws) == ["first.bandroom", "second.bandroom"]
    store = EventStore.open(ws, file="second.bandroom")
    assert title(store) == "Song" and store.work.file == "second.bandroom"


def test_work_folder_sync_failure_reports_the_published_file_and_cause(ws, monkeypatch, caplog):
    sync = host.sync

    def failed(path):
        if path == ws.works_dir:
            raise OSError(5, "Input/output error", "private-path")
        sync(path)

    with monkeypatch.context() as publishing:
        publishing.setattr(host, "sync", failed)
        why = refused("WORK_UNCONFIRMED", works.new_work, ws, "first.bandroom", SONG)
    assert "first.bandroom was created" in why.message and "Input/output error" in why.message
    assert "private-path" in caplog.text and "private-path" not in str(why.to_dict())
    assert names(ws) == ["first.bandroom"] and works.get_works(ws)["target"] is None
    store = EventStore.open(ws)
    assert title(store) == "Song" and store.work.origin == {"kind": "new"}


def test_failure_to_open_the_first_work_reports_the_file_already_created(ws, monkeypatch):
    def failed(*args):
        raise OSError(5, "Input/output error", "private-path")

    monkeypatch.setattr(works, "open_work", failed)
    why = refused("WORK_UNCONFIRMED", works.new_work, ws, "first.bandroom", SONG)
    assert "first.bandroom was created" in why.message and names(ws) == ["first.bandroom"]
    assert "Input/output error" in why.message and "private-path" not in str(why.to_dict())
    assert works.get_works(ws)["target"] is None


def test_failure_before_publication_reports_the_cause_and_leaves_only_the_source(ws, monkeypatch, caplog):
    works.new_work(ws, "first.bandroom", SONG)
    source = host.read_bytes(ws.works_dir / "first.bandroom")

    def failed(path):
        raise OSError(28, "No space left on device", "private-path")

    monkeypatch.setattr(host, "sync", failed)
    why = refused("WORK_FAILED", lambda: works.copy_work(ws, "other.bandroom", None, target=None))
    assert "other.bandroom" in why.message and "No space left on device" in why.message
    assert "private-path" in caplog.text and "private-path" not in str(why.to_dict())
    assert names(ws) == ["first.bandroom"] and host.read_bytes(ws.works_dir / "first.bandroom") == source


@pytest.mark.parametrize(("committed", "code"), [(False, "WORK_FAILED"), (True, "WORK_UNCONFIRMED")])
def test_save_point_failure_reports_the_sqlite_result_and_distinguishes_a_lost_commit_reply(song, monkeypatch, caplog, committed, code):
    script = host.Db.script

    def failed(conn, sql):
        if sql == ("COMMIT" if committed else "BEGIN IMMEDIATE"):
            if committed:
                script(conn, sql)
            raise host.DbError("SQLITE_IOERR", "private database details")
        script(conn, sql)

    with monkeypatch.context() as saving:
        saving.setattr(host.Db, "script", failed)
        why = error(tool(song, "save_point", {"name": "First mix"}))
    assert why["code"] == code and "SQLITE_IOERR" in why["message"]
    assert "private database details" in caplog.text and "private database details" not in str(why)
    points = payload(tool(song, "get_save_points"))["save_points"]
    if committed:
        assert len(points) == 1 and points[0]["id"] in why["message"] and "get_save_points" in why["hint"]
    else:
        assert points == []


def test_an_export_goes_in_place_only_while_its_work_is_still_there(ws, monkeypatch):
    """The person is asked before a file there is replaced; meanwhile the song may move on, or another work may be put
    in place. A revision of the same work is still written as it was read; the song of a work put away is not."""
    works.new_work(ws, "first.bandroom", SONG)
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
    works.new_work(ws, "other.bandroom", SONG)
    store = EventStore.open(ws, file="first.bandroom")
    meanwhile.append(lambda: host.rename(ws.works_dir / "other.bandroom", ws.works_dir / "first.bandroom"))
    refused("WORK_REPLACED", lambda: finished(exports.export_project(store, ws, out=out)))
    assert out.read_bytes() == b"the person's file" and sorted(p.name for p in out.parent.iterdir() if p.name.endswith(".tmp")) == []


def test_a_leftover_temporary_link_is_explained_without_repairing_the_work(ws, monkeypatch):
    def failed(path):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as during_creation:
        during_creation.setattr(host, "unlink", failed)
        refused("WORK_UNCONFIRMED", works.new_work, ws, "first.bandroom", SONG)
    before = names(ws)
    assert len(before) == 2 and before[0].endswith(".tmp") and before[1] == "first.bandroom"
    why = works.get_works(ws)["works"][0]["unavailable"]
    assert why["code"] == "WORK_MISNAMED" and "hidden temporary file" in why["hint"]
    assert names(ws) == before
    host.unlink(ws.works_dir / before[0])  # release the extra test link
    assert title(EventStore.open(ws)) == "Song"


def test_work_names_are_exclusive_direct_files_and_never_links(ws):
    works.new_work(ws, "first.bandroom", SONG)
    path = Path(str(ws.works_dir))
    host.link(path / "first.bandroom", path / "alias.bandroom")
    refused("WORK_MISNAMED", works.open_work, ws, "alias.bandroom")
    host.unlink(path / "alias.bandroom")
    (path / "subfolder").mkdir()
    (path / "alias.bandroom").symlink_to(path / "first.bandroom")
    for name in ("../other.bandroom", "subfolder/new.bandroom", "/other.bandroom", "other", ".bandroom"):
        refused("BAD_ARGUMENT", works.new_work, ws, name, SONG)
    refused("WORK_MISNAMED", works.open_work, ws, "alias.bandroom")
    refused("WORK_EXISTS", works.new_work, ws, "first.bandroom", SONG)
    assert names(ws) == ["alias.bandroom", "first.bandroom", "subfolder"]
    elsewhere = Path(str(ws.root)) / "Elsewhere"
    path.rename(elsewhere)
    path.symlink_to(elsewhere)
    refused("WORK_MISNAMED", lambda: EventStore.open(ws).state)
    refused("WORK_MISNAMED", works.get_works, ws)


def test_another_project_put_in_the_folder_is_not_read(ws):
    works.new_work(ws, "first.bandroom", SONG)
    host.rename(ws.dot, ws.root / ".old")
    host.make_dir(ws.dot)
    refused("PROJECT_REPLACED", lambda: EventStore.open(ws).state)
