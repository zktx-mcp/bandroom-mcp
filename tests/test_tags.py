"""Tags and memos: written by the person and by agents, kept apart from what a revert changes."""

from __future__ import annotations

import pytest

from bandroom.core import history, tagging, tags
from bandroom.core.events import EventStore
from bandroom.core.tracks import delete_track, set_track
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes

from .conftest import build_song
from .test_studio import studio  # noqa: F401


@pytest.fixture
def song(store: EventStore) -> EventStore:
    build_song(store)  # A2 B1 A2, tracks Piano and Drums
    store.append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    return store


def code(fn, *args, **kwargs) -> str:
    with pytest.raises(BandroomError) as err:
        fn(*args, **kwargs)
    return err.value.code


def test_a_tag_on_selected_bars_is_kept_by_section(song: EventStore) -> None:
    made = tagging.create_tag(song, "human", memo="bass hook\nkeep the push", tracks=["Piano"], from_bar=2, to_bar=3)
    assert made["tag"] == "Piano_A"  # named after its first track and section
    assert song.state["tags"]["Piano_A"]["location"] == {
        "tracks": ["Piano"],
        "sections": [{"section": "A", "occurrence": 1, "from_bar": 2, "to_bar": 2}, {"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1}],
    }
    assert made["location"]["bars"] == "2-3" and made["location"]["labels"] == ["Piano@2-3"]
    assert made["memos"] == [{"memo": 1, "text": "bass hook\nkeep the push", "author": "human", "revision": made["revision"]}]
    assert tagging.create_tag(song, "ai.main", memo="for the whole song")["tag"] == "song"
    assert tagging.create_tag(song, "ai.main", tracks=["Piano"], from_bar=1)["tag"] == "Piano_A_2"


def test_tags_are_not_in_the_midi_and_a_revert_leaves_them(song: EventStore) -> None:
    before = export_bytes(song.state).data
    tagging.create_tag(song, "human", tag="hook", memo="this", tracks=["Piano"], from_bar=1, to_bar=2)
    assert export_bytes(song.state).data == before
    at = song.latest_revision()
    set_track(song, "ai.main", "Piano", style="soft")
    tagging.write_memo(song, "ai.second", "hook", "agreed")
    history.revert_to(song, "ai.main", at - 1)  # back to before the tag was even made
    assert song.state["tracks"]["Piano"]["style"] == "sparse"  # the song is back
    assert [m["text"] for m in song.state["tags"]["hook"]["memos"]] == ["this", "agreed"]
    history.undo(song, "human")  # and undoing the revert leaves them too
    assert len(song.state["tags"]["hook"]["memos"]) == 2


def test_agents_change_only_what_they_wrote_and_reply_to_the_rest(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="hook", memo="the person's idea", tracks=["Piano"], from_bar=1)
    assert code(tagging.write_memo, song, "ai.main", "hook", "rewritten", memo=1) == "NOT_AUTHOR"
    assert code(tagging.delete_tag, song, "ai.main", "hook") == "NOT_AUTHOR"
    reply = tagging.write_memo(song, "ai.second", "hook", "a player may write too, @ai.main", status="open")
    assert [m["memo"] for m in reply["memos"]] == [1, 2] and reply["memos"][1]["status"] == "open"
    assert tagging.write_memo(song, "ai.second", "hook", "done", memo=2, status="done")["memos"][1]["status"] == "done"
    assert code(tagging.write_memo, song, "ai.second", "hook", "done", memo=2) == "NO_CHANGE"
    assert tagging.write_memo(song, "human", "hook", "edited by the person", memo=2)["memos"][1]["text"] == "edited by the person"
    assert tags.mentions_agent("ask @ai.main please", "ai.main") and not tags.mentions_agent("ask ai.main", "ai.main")


def test_deleting_keeps_the_name_and_restoring_brings_memos_back(song: EventStore) -> None:
    tagging.create_tag(song, "ai.main", tag="hook", memo="one", tracks=["Piano"], from_bar=1)
    tagging.write_memo(song, "human", "hook", "two")
    tagging.create_tag(song, "human", tag="other", memo="see #hook")
    tagging.delete_tag(song, "ai.main", "hook")
    assert tags.listing(song.state) == [tags.view(song.state, "other")]
    assert tags.view(song.state, "other")["memos"][0]["mentions"] == [{"tag": "hook", "deleted": True}]  # shown dimmed
    assert code(tagging.write_memo, song, "human", "hook", "three") == "TAG_DELETED"
    assert code(tagging.create_tag, song, "human", tag="hook") == "TAG_EXISTS"
    tagging.restore_tag(song, "human", "hook")
    assert [m["text"] for m in tags.view(song.state, "hook")["memos"]] == ["one", "two"]
    tagging.delete_memo(song, "human", "hook", 2)
    assert [m["memo"] for m in tags.view(song.state, "hook")["memos"]] == [1]
    tagging.restore_memo(song, "human", "hook", 2)
    assert [m["memo"] for m in tags.view(song.state, "hook")["memos"]] == [1, 2]


def test_tags_follow_renamed_tracks_and_copied_sections(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="second_a", memo="x", tracks=["Piano"], from_bar=4, to_bar=5)  # the second A
    set_track(song, "ai.main", "Piano", new_name="Keys")
    assert tags.view(song.state, "second_a")["location"]["labels"] == ["Keys@4-5"]
    sections = [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A2", "bars": 2, "copy_of": "A"}]
    song.append("ai.main", "structure_set", {"sections": sections})
    location = tags.view(song.state, "second_a")["location"]
    assert location["sections"][0]["section"] == "A2" and location["sections"][0]["occurrence"] == 1 and location["bars"] == "4-5"
    delete_track(song, "ai.main", "Keys")
    location = tags.view(song.state, "second_a")["location"]
    assert location["missing"] is True and location["missing_tracks"] == ["Keys"]


def test_a_tag_whose_section_left_the_song_is_kept_as_missing(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="bridge", memo="x", from_bar=3)  # B, all tracks
    for track in ("Piano", "Drums"):
        song.append("ai.main", "clips_written", {"track": track, "clips": [{"section": "B", "kind": "notes", "notes": []}]})
    song.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "A", "bars": 2}]})
    assert tags.view(song.state, "bridge")["location"] == {"tracks": [], "sections": [{"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1}], "missing": True}
    assert tags.brief(song.state)[0]["location"] == "missing"


def test_bad_input_is_refused_with_where_it_is(song: EventStore) -> None:
    assert code(tagging.create_tag, song, "human", tag="has space") == "BAD_TAG"
    assert code(tagging.create_tag, song, "human", tracks=["Nope"], from_bar=1) == "TRACK_MISSING"
    assert code(tagging.create_tag, song, "human", tracks=["Piano"], from_bar=9) == "BAD_LOCATION"
    assert code(tagging.create_tag, song, "human", memo="   ") == "BAD_MEMO"
    assert code(tagging.write_memo, song, "human", "nope", "x") == "TAG_MISSING"
    tagging.create_tag(song, "human", tag="t", memo="x")
    assert code(tagging.write_memo, song, "human", "t", "x", status="maybe") == "BAD_MEMO"
    assert code(tagging.delete_memo, song, "human", "t", 7) == "MEMO_MISSING"
    assert code(tagging.set_tag, song, "human", "t") == "NO_CHANGE"


def test_undo_steps_over_tags_and_takes_them_along_with_a_track_renamed_back(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="hook", memo="x", tracks=["Piano"], from_bar=1)
    set_track(song, "ai.main", "Piano", new_name="Keys")
    tagging.write_memo(song, "ai.second", "hook", "reply after the rename")
    undone = history.undo(song, "human")  # the last change to the song is the rename, not the memo
    assert [c["type"] for c in undone["undone"]] == ["track_updated"] and "Piano" in song.state["tracks"]
    assert tags.view(song.state, "hook")["location"]["labels"] == ["Piano@1"]
    assert len(tags.view(song.state, "hook")["memos"]) == 2
    rows = history.history(song)["changes"]
    assert "in_effect" not in rows[1] and rows[1]["type"] == "memo_written"  # a memo is never undone
    history.redo(song, "human")
    assert tags.view(song.state, "hook")["location"]["labels"] == ["Keys@1"]


def test_the_studio_writes_tags_and_memos_as_the_person(studio) -> None:  # noqa: F811
    import http.client
    import json

    def post(path, body):
        conn = http.client.HTTPConnection("127.0.0.1", studio.server_port, timeout=5)
        conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
        res = conn.getresponse()
        out = json.loads(res.read())
        conn.close()
        return res.status, out

    status, made = post("/api/tags/create", {"tracks": ["Piano"], "from_bar": 1, "to_bar": 2, "memo": "keep this"})
    assert status == 200 and made["tag"] == "Piano_A" and made["author"] == "human"
    assert post("/api/memos/write", {"tag": "Piano_A", "text": "@ai.main softer here"})[0] == 200
    assert post("/api/tags/set", {"tag": "Piano_A", "new_name": "intro"})[1]["tag"] == "intro"
    assert post("/api/tags/delete", {"tag": "intro"})[1]["deleted"] is True
    assert "deleted" not in post("/api/tags/restore", {"tag": "intro"})[1]
    status, err = post("/api/memos/write", {"tag": "intro", "txt": "x"})
    assert status == 400 and err["error"]["code"] == "UNKNOWN_ARGUMENT"
    song = studio_song(studio)
    assert [t["tag"] for t in song["tags"]] == ["intro"] and len(song["tags"][0]["memos"]) == 2


def studio_song(studio):
    import http.client
    import json

    conn = http.client.HTTPConnection("127.0.0.1", studio.server_port, timeout=5)
    conn.request("GET", "/api/song")
    out = json.loads(conn.getresponse().read())
    conn.close()
    return out
