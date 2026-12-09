"""Tags and memos: written by the person and by agents, kept apart from what a revert changes."""

from __future__ import annotations

import pytest

from bandroom.core import history, tagging, tags
from bandroom.core.events import EventStore
from bandroom.core.layout import song_layout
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
    made = tagging.create_tag(song, "human", text="bass hook\nkeep the push", tracks=["Piano"], from_bar=2, to_bar=3)
    assert made["tag"] == "Piano_A"  # named after its first track and section
    ids = song.state["structure"]["section_ids"]
    assert song.state["tags"]["Piano_A"]["location"] == {
        "tracks": [{"id": song.state["tracks"]["Piano"]["id"], "name": "Piano"}],
        "sections": [
            {"id": ids["A"], "name": "A", "occurrence": 1, "from_bar": 2, "to_bar": 2},
            {"id": ids["B"], "name": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1},
        ],
    }
    assert made["location"]["bars"] == "2-3" and made["location"]["labels"] == ["Piano@2-3"]
    assert made["memos"] == [{"memo": 1, "text": "bass hook\nkeep the push", "author": "human", "revision": made["revision"]}]
    assert tagging.create_tag(song, "ai.main", text="for the whole song")["tag"] == "song"
    assert tagging.create_tag(song, "ai.main", tracks=["Piano"], from_bar=1)["tag"] == "Piano_A_2"


def test_tags_are_not_in_the_midi_and_a_revert_leaves_them(song: EventStore) -> None:
    before = export_bytes(song.state).data
    tagging.create_tag(song, "human", tag="hook", text="this", tracks=["Piano"], from_bar=1, to_bar=2)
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
    tagging.create_tag(song, "human", tag="hook", text="the person's idea", tracks=["Piano"], from_bar=1)
    assert code(tagging.write_memo, song, "ai.main", "hook", "rewritten", memo=1) == "NOT_AUTHOR"
    assert code(tagging.delete_tag, song, "ai.main", "hook") == "NOT_AUTHOR"
    reply = tagging.write_memo(song, "ai.second", "hook", "a player may write too, @ai.main", status="open")
    assert [m["memo"] for m in reply["memos"]] == [1, 2] and reply["memos"][1]["status"] == "open"
    assert tagging.write_memo(song, "ai.second", "hook", "done", memo=2, status="done")["memos"][1]["status"] == "done"
    assert code(tagging.write_memo, song, "ai.second", "hook", "done", memo=2) == "NO_CHANGE"
    assert tagging.write_memo(song, "human", "hook", "edited by the person", memo=2)["memos"][1]["text"] == "edited by the person"
    assert tags.mentions_agent("ask @ai.main please", "ai.main") and not tags.mentions_agent("ask ai.main", "ai.main")


def test_deleting_keeps_the_name_and_restoring_brings_memos_back(song: EventStore) -> None:
    tagging.create_tag(song, "ai.main", tag="hook", text="one", tracks=["Piano"], from_bar=1)
    tagging.write_memo(song, "human", "hook", "two")
    tagging.create_tag(song, "human", tag="other", text="🎵 see #hook, not #hooked, then #hook")
    tagging.delete_tag(song, "ai.main", "hook")
    assert tags.listing(song.state, song_layout(song.state)) == [tags.view(song.state, "other")]
    # where each #hook starts, counted in characters (the studio links them there); shown dimmed
    assert tags.view(song.state, "other")["memos"][0]["mentions"] == [{"tag": "hook", "at": [6, 31], "deleted": True}]
    assert code(tagging.write_memo, song, "human", "hook", "three") == "TAG_DELETED"
    assert code(tagging.create_tag, song, "human", tag="hook") == "TAG_EXISTS"
    tagging.restore_tag(song, "human", "hook")
    assert [m["text"] for m in tags.view(song.state, "hook")["memos"]] == ["one", "two"]
    tagging.delete_memo(song, "human", "hook", 2)
    assert [m["memo"] for m in tags.view(song.state, "hook")["memos"]] == [1]
    tagging.restore_memo(song, "human", "hook", 2)
    assert [m["memo"] for m in tags.view(song.state, "hook")["memos"]] == [1, 2]


def test_a_tag_is_listed_under_who_made_it_or_wrote_a_memo_shown(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="hook", text="the person's idea", tracks=["Piano"], from_bar=1)
    tagging.create_tag(song, "human", tag="fill", text="later")
    tagging.write_memo(song, "ai.second", "hook", "an answer")
    by = lambda author, **kw: [t["tag"] for t in tags.listing(song.state, song_layout(song.state), author=author, **kw)]  # noqa: E731
    assert by("human") == ["hook", "fill"] and by("ai.second") == ["hook"]
    tagging.delete_memo(song, "ai.second", "hook", 2)  # what is left of ai.second is not shown
    assert by("ai.second") == [] and by("ai.second", with_deleted=True) == ["hook"]


def test_tags_follow_renamed_tracks_and_renamed_sections(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="second_a", text="x", tracks=["Piano"], from_bar=4, to_bar=5)  # the second A
    set_track(song, "ai.main", "Piano", new_name="Keys")
    assert tags.view(song.state, "second_a")["location"]["labels"] == ["Keys@4-5"]
    renamed = [{"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "B", "bars": 1}, {"name": "Verse", "bars": 2}]  # A leaves: Verse is A renamed
    song.append("ai.main", "structure_set", {"sections": renamed})
    location = tags.view(song.state, "second_a")["location"]
    assert location["sections"] == [{"section": "Verse", "occurrence": 2, "from_bar": 1, "to_bar": 2}] and location["bars"] == "4-5"
    delete_track(song, "ai.main", "Keys")
    location = tags.view(song.state, "second_a")["location"]
    assert location["missing"] is True and location["missing_tracks"] == ["Piano"]  # the name it had when tagged


def test_a_copy_beside_its_source_is_new_music(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="second_a", text="x", from_bar=4, to_bar=5)  # the second A
    song.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A2", "bars": 2, "copy_of": "A"}]})
    assert tags.view(song.state, "second_a")["location"]["missing"] is True  # A plays once now; its second occurrence is gone


def test_a_tag_whose_section_left_the_song_is_kept_as_missing(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="bridge", text="x", from_bar=3)  # B, all tracks
    for track in ("Piano", "Drums"):
        song.append("ai.main", "clips_written", {"track": track, "clips": [{"section": "B", "kind": "notes", "notes": []}]})
    song.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "A", "bars": 2}]})
    assert tags.view(song.state, "bridge")["location"] == {"tracks": [], "sections": [{"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1}], "missing": True}
    song.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}]})
    assert tags.view(song.state, "bridge")["location"]["missing"] is True  # a new B is not the B the tag was on
    assert tags.brief(song.state, song_layout(song.state))[0]["missing"] is True


def test_bad_input_is_refused_with_where_it_is(song: EventStore) -> None:
    assert code(tagging.create_tag, song, "human", tag="has space") == "BAD_TAG"
    assert code(tagging.create_tag, song, "human", tracks=["Nope"], from_bar=1) == "TRACK_MISSING"
    assert code(tagging.create_tag, song, "human", tracks=["Piano"], from_bar=9) == "BAD_LOCATION"
    assert code(tagging.create_tag, song, "human", text="   ") == "BAD_MEMO"
    assert code(tagging.write_memo, song, "human", "nope", "x") == "TAG_MISSING"
    tagging.create_tag(song, "human", tag="t", text="x")
    assert code(tagging.write_memo, song, "human", "t", "x", status="maybe") == "BAD_MEMO"
    assert code(tagging.delete_memo, song, "human", "t", 7) == "MEMO_MISSING"
    assert code(tagging.set_tag, song, "human", "t") == "NO_CHANGE"


def test_undo_steps_over_tags_and_takes_them_along_with_a_track_renamed_back(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="hook", text="x", tracks=["Piano"], from_bar=1)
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

    status, made = post("/api/tags/create", {"tracks": ["Piano"], "from_bar": 1, "to_bar": 2, "text": "keep this"})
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


def test_a_tag_stays_on_its_music_when_sections_are_reordered(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="bridge", text="x", tracks=["Drums"], from_bar=3)  # B
    song.append("ai.main", "structure_set", {"sections": [{"name": "B", "bars": 1}, {"name": "A", "bars": 2}, {"name": "A", "bars": 2}]})
    location = tags.view(song.state, "bridge")["location"]
    assert location["sections"] == [{"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1}] and location["labels"] == ["Drums@1"]


def test_a_tag_whose_sections_moved_apart_is_shown_as_each_stretch(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="turn", text="x", tracks=["Piano"], from_bar=2, to_bar=3)  # the end of the first A, and B
    song.append("ai.main", "structure_set", {"sections": [{"name": "B", "bars": 1}, {"name": "A", "bars": 2}, {"name": "A", "bars": 2}]})
    location = tags.view(song.state, "turn")["location"]
    assert location["ranges"] == [[1, 1], [3, 3]] and location["bars"] == "1, 3" and location["labels"] == ["Piano@1", "Piano@3"]


def test_a_new_track_with_a_deleted_tracks_name_does_not_take_its_tags(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="keys", text="x", tracks=["Piano"], from_bar=1)
    delete_track(song, "ai.main", "Piano")
    song.append("ai.main", "track_created", {"track": "Piano", "instrument": "keys.piano"})
    location = tags.view(song.state, "keys")["location"]
    assert location["missing"] is True and location["missing_tracks"] == ["Piano"]


def test_a_status_needs_a_memo_to_belong_to(song: EventStore) -> None:
    assert code(tagging.create_tag, song, "human", status="done") == "BAD_MEMO"
    assert code(tagging.create_tag, song, "human", text="x", status="maybe") == "BAD_MEMO"


def test_of_two_copies_of_a_section_that_leaves_only_the_first_is_it_renamed(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="first_a", text="x", from_bar=1, to_bar=2)
    sections = [{"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "B", "bars": 1}, {"name": "Chorus", "bars": 2, "copy_of": "A"}]
    song.append("ai.main", "structure_set", {"sections": sections})
    ids = song.state["structure"]["section_ids"]
    assert ids["Verse"] != ids["Chorus"]
    assert tags.view(song.state, "first_a")["location"]["sections"][0]["section"] == "Verse"


def test_a_revert_across_a_section_rename_finds_the_tag_under_each_name(song: EventStore) -> None:
    tagging.create_tag(song, "human", tag="second_a", text="x", from_bar=4, to_bar=5)
    song.append("ai.main", "structure_set", {"sections": [{"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "B", "bars": 1}, {"name": "Verse", "bars": 2}]})
    history.undo(song, "human")
    location = tags.view(song.state, "second_a")["location"]
    assert location["sections"][0]["section"] == "A" and location["bars"] == "4-5"
    history.redo(song, "human")
    assert tags.view(song.state, "second_a")["location"]["sections"][0]["section"] == "Verse"


def test_every_tag_tool_returns_the_change_it_recorded(song: EventStore) -> None:
    """`revision` in a tag tool's result is the change just recorded; the tag's own creation is `created_at_revision`."""
    made = tagging.create_tag(song, "ai.main", tag="hook", text="one", tracks=["Piano"], from_bar=1)
    created = made["revision"]
    for call in (
        lambda: tagging.write_memo(song, "ai.main", "hook", "two"),
        lambda: tagging.set_tag(song, "ai.main", "hook", new_name="riff"),
        lambda: tagging.delete_memo(song, "ai.main", "riff", 2),
        lambda: tagging.restore_memo(song, "ai.main", "riff", 2),
        lambda: tagging.delete_tag(song, "ai.main", "riff"),
        lambda: tagging.restore_tag(song, "ai.main", "riff"),
    ):
        result = call()
        assert result["revision"] == song.latest_revision() > created
        assert result["created_at_revision"] == created
