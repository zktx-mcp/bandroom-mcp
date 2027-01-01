"""Studio pointers held by the stored id. The studio's reads here are made without an engine run
(``conftest.engine_not_run``)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from urllib.parse import quote

import pytest

from bandroom.core import replay
from bandroom.core.events import EventStore
from bandroom.core.project import create_project
from bandroom.core.selection import selection_path
from bandroom.errors import BandroomError
from bandroom.workspace import Workspace

from .authority_support import DEFAULT, ask, install, request, start, studio, studio_midi, tag_request, track_ref, track_row, write
from .conftest import error, finished, opened, tool
from .conftest import request as raw_request
from .waiting.harness import studio_of

pytestmark = pytest.mark.usefixtures("engine_not_run")


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def select(session, row, bar=1):
    body = {"selection": {"tracks": [track_ref(row)], "from_bar": bar, "to_bar": bar}}
    return studio(session, "selection", body)["selection"]


def test_selection_follows_the_renamed_track_when_its_name_is_reused(song):
    install(song)
    original = track_row(studio(song), "Piano")
    select(song, original)
    ask(song, "set_track", track="Piano", new_name="Keys")
    ask(song, "create_track", track="Piano", instrument="Flute")
    for view in (ask(song, "get_selection"), studio(song, "selection")):
        assert view["selection"]["tracks"] == ["Keys"]
        assert view["selection"]["labels"] == ["Keys@1"]
    now = studio(song)
    assert original["id"] == track_row(now, "Keys")["id"] != track_row(now, "Piano")["id"]


def test_identical_playback_bytes_do_not_transfer_selection_or_a_pending_lock(empty):
    install(empty)
    start(empty)

    def make_lead():
        ask(empty, "create_track", track="Lead", instrument=73)
        write(empty)
        return studio_midi(empty)

    before = make_lead()
    row = track_row(studio(empty))
    select(empty, row)
    lock = {"track": track_ref(row), "owner": "human"}
    ask(empty, "delete_track", track="Lead")
    assert make_lead() == before
    current = ask(empty, "get_selection")["selection"]
    status, data, _ = request(empty, "track", lock)
    assert current is None or not current.get("tracks"), current
    assert status == 400 and json.loads(data)["error"]["code"] == "TRACK_MISSING"
    assert track_row(studio(empty))["owner"] == "ai.main"


def test_what_the_page_made_on_another_projects_song_does_nothing(song, tmp_path):
    """Track ids, tags and bars are a project's own: a gesture or a read made on the song of one project is refused by a
    studio serving another at that address, and one whose folder now holds another project keeps nothing there."""
    install(song)
    ws = song["ws"]
    row = track_row(studio(song), "Piano")
    studio(song, "tags/create", {"tracks": [track_ref(row)], "from_bar": 1, "to_bar": 1, "tag": "hook"})
    tag, = studio(song)["tags"]
    shown = dict(song["store"].shown)  # the project and work of the song the page shows
    copy = tmp_path / "copy"
    shutil.copytree(str(ws.root), copy)
    made = {
        "track": {"track": track_ref(row), "owner": "human"},
        "selection": {"selection": {"tracks": [track_ref(row)], "from_bar": 1, "to_bar": 1}},
        "tags/delete": {"tag": tag["created_at_revision"]},
    }
    with opened(Workspace(copy).found()) as other:  # another project served at the same address
        before = other["store"].latest_revision()
        for path, body in made.items():
            status, data, _ = request(other, path, {**body, "project": shown})
            assert status == 400 and json.loads(data)["error"]["code"] == "PROJECT_REPLACED", path
        query = "project=" + quote(json.dumps(shown))
        for path in ("song.mid", "song.wav", "rmidi", "selection", "soundfonts", "sounds"):  # what the picker of the old page reads too
            status, data, _ = request(other, f"{path}?{query}")
            assert status == 400 and json.loads(data)["error"]["code"] == "PROJECT_REPLACED", path
        assert other["store"].latest_revision() == before and not _file(selection_path(other["ws"], other["store"].work.id)).exists()
    # The folder now holds the other project while this studio's song stays open: nothing is read or kept there for it.
    _file(ws.root).rename(tmp_path / "aside")
    copy.rename(str(ws.root))
    for path, body in (("selection", made["selection"]), ("track", {"track": track_ref(row), "instrument": {"program": 0, "bank": 0, "drums": False}, "soundfont": DEFAULT})):
        status, data, _ = request(song, path, body)
        assert status == 400 and json.loads(data)["error"]["code"] == "PROJECT_REPLACED", path
    for path in ("selection", "song.wav", "soundfonts", "sounds", "soundfont"):
        status, data, _ = request(song, path)
        assert status == 400 and json.loads(data)["error"]["code"] == "PROJECT_REPLACED", path
    assert error(tool(song, "get_selection"))["code"] == "PROJECT_REPLACED"
    assert not _file(selection_path(ws, shown["work"])).exists()
    # its song is the work the folder held: a tag change made on it now changes nothing of the folder's project
    with opened(Workspace(ws.root).found()) as there:
        before = there["store"].latest_revision()
        status, data, _ = request(song, "tags/delete", {"tag": tag["created_at_revision"]})
        assert status == 400 and json.loads(data)["error"]["code"] == "PROJECT_REPLACED"
        assert there["store"].latest_revision() == before


def test_a_gesture_naming_no_project_does_nothing(song):
    """A gesture names the project and work of the song the page shows (``Handling._made_in``): one sent without them is
    refused and changes nothing, apart from one naming another project's song (above)."""
    install(song)
    row = track_row(studio(song), "Piano")
    before = song["store"].latest_revision()
    body = json.dumps({"tracks": [track_ref(row)], "from_bar": 1, "to_bar": 1, "tag": "hook"}).encode()
    status, data, _ = raw_request(studio_of(song), "POST", "/api/tags/create", body, {"Content-Type": "application/json"})
    assert status == 400 and json.loads(data)["error"]["where"] == "project", data
    assert song["store"].latest_revision() == before


def test_a_log_whose_folder_is_swapped_while_it_is_opened_is_not_taken_for_the_one_there(tmp_path, monkeypatch):
    """The identity a log is opened with is the project's it was found in: two project folders swapped just after the
    log was read leave nothing read under the other one's identity, and each path then reads the log it holds."""
    one = _file(finished(create_project(tmp_path / "one", title="One")).workspace.root)
    two = _file(finished(create_project(tmp_path / "two", title="Two")).workspace.root)
    read = replay.replay

    def then_swapped(conn, **upto):
        state = read(conn, **upto)
        one.rename(tmp_path / "aside")
        two.rename(one)
        (tmp_path / "aside").rename(two)
        return state

    found = Workspace(one).found()  # the project at that path, by its identity, as it is opened
    store = EventStore.open(found)
    monkeypatch.setattr(replay, "replay", then_swapped)
    assert store.state["song"]["title"] == "One"  # read inside the gate, of the project it was found as, before the swap
    with pytest.raises(BandroomError) as exc:
        store.state  # the next read finds the other project there: nothing of it is read under this one's identity
    assert exc.value.code == "PROJECT_REPLACED"
    monkeypatch.setattr(replay, "replay", read)
    for folder, title in ((one, "Two"), (two, "One")):
        assert EventStore.open(Workspace(folder).found()).state["song"]["title"] == title


def test_a_pending_memo_edit_stays_on_the_original_tag(song):
    install(song)
    ask(song, "create_tag", tag="hook", text="old")
    original, = studio(song)["tags"]
    pending = tag_request(original, text="edited", memo=1)
    ask(song, "set_tag", tag="hook", new_name="chorus")
    ask(song, "create_tag", tag="hook", text="other")
    studio(song, "memos/write", pending)
    tags = {row["tag"]: row for row in ask(song, "get_tags")["tags"]}
    assert tags["hook"]["memos"][0]["text"] == "other"
    assert tags["chorus"]["memos"][0]["text"] == "edited"
    assert tags["chorus"]["created_at_revision"] == original["created_at_revision"]


def test_a_mention_links_the_tag_it_names_by_the_revision_it_was_made_at(song):
    install(song)
    hook = ask(song, "create_tag", tag="hook", text="the hook")
    ask(song, "create_tag", tag="note", text="see #hook and #hook")
    ask(song, "delete_tag", tag="hook")
    rows = {row["tag"]: row for row in studio(song)["tags"]}
    mention, = rows["note"]["memos"][0]["mentions"]
    assert (mention["tag"], mention["at"], mention["created_at_revision"], mention["deleted"]) == ("hook", [4, 14], hook["created_at_revision"], True)
    # the tools' reply is as it was
    note, = (row for row in ask(song, "get_tags")["tags"] if row["tag"] == "note")
    assert note["memos"][0]["mentions"] == [{"tag": "hook", "at": [4, 14], "deleted": True}]


def test_the_studio_gets_the_authors_that_match_visible_memos(song):
    install(song)
    tag = ask(song, "create_tag", tag="solo", text="lift here")
    studio(song, "memos/write", tag_request(tag, text="softer"))
    first, = studio(song)["tags"]
    assert [t["tag"] for t in ask(song, "get_tags", author="human")["tags"]] == ["solo"]
    studio(song, "memos/delete", tag_request(tag, memo=2))
    later, = studio(song)["tags"]
    assert not ask(song, "get_tags", author="human")["tags"]
    assert set(first.get("authors", [])) == {"ai.main", "human"}
    assert set(later.get("authors", [])) == {"ai.main"}


def test_the_studio_shows_the_tags_and_memos_get_tags_shows(song):
    install(song)
    kept = ask(song, "create_tag", tag="solo", text="lift here")
    studio(song, "memos/write", tag_request(kept, text="softer"))
    studio(song, "memos/delete", tag_request(kept, memo=2))
    ask(song, "create_tag", tag="intro", text="quiet")
    ask(song, "delete_tag", tag="intro")
    rows = studio(song)["tags"]
    for deleted, field in ((False, "shown"), (True, "shown_with_deleted")):
        listed = {row["created_at_revision"]: [m["memo"] for m in row["memos"]] for row in ask(song, "get_tags", deleted=deleted)["tags"]}
        assert {row["created_at_revision"]: [m["memo"] for m in row["memos"] if m[field]] for row in rows if row[field]} == listed
    assert len(listed) == 2 and sum(map(len, listed.values())) == 3


def test_written_overlap_is_not_reported_as_sounding_notes(song):
    install(song)
    write(song, "Piano", notes=[{"position": "2:3:0", "pitch": 60, "duration": "1n"}])
    ask(song, "set_track", track="Piano", mode_messages=[{"section": "A", "bar": 2, "beat": 4, "message": "all_sound_off"}])
    select(song, track_row(studio(song), "Piano"), bar=3)
    selection = ask(song, "get_selection")["selection"]
    assert selection["tracks"] == ["Piano"]
    assert not selection.get("ringing_in"), selection
