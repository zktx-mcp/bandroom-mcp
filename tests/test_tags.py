"""Tags and memos: written by the person and by agents, kept apart from what a revert changes."""

from __future__ import annotations

from pathlib import Path

import pytest

from bandroom.core import history, tagging, tags
from bandroom.core.answers import write_answer
from bandroom.core.events import EventStore
from bandroom.core.layout import song_layout
from bandroom.core.tracks import create_track, delete_track, set_track
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes

from .conftest import new_occurrences, error, payload, post, studio_song, tool


@pytest.fixture
def two_agents(song) -> EventStore:
    """The small song (A2 B1 A2, tracks Piano and Drums) with a player agent beside the main one."""
    store = song["store"]
    store.append("human", "library_added", {"item_id": "ai.second", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})
    return store


def code(fn, *args, **kwargs) -> str:
    with pytest.raises(BandroomError) as err:
        fn(*args, **kwargs)
    return err.value.code


def test_a_tag_on_selected_bars_is_kept_by_section(two_agents: EventStore) -> None:
    made = tagging.create_tag(two_agents, "human", text="bass hook\nkeep the push", tracks=["Piano"], from_bar=2, to_bar=3)
    assert made["tag"] == "Piano_A"  # named after its first track and section
    assert made["location"]["sections"] == [
        {"section": "A", "occurrence": 1, "from_bar": 2, "to_bar": 2},
        {"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1},
    ]
    assert made["location"]["bars"] == "2-3" and made["location"]["labels"] == ["Piano@2-3"]
    assert made["memos"] == [{"memo": 1, "text": "bass hook\nkeep the push", "author": "human", "revision": made["revision"]}]
    assert tagging.create_tag(two_agents, "ai.main", text="for the whole song")["tag"] == "song"
    assert tagging.create_tag(two_agents, "ai.main", tracks=["Piano"], from_bar=1)["tag"] == "Piano_A_2"


def test_tags_are_not_in_the_midi_and_a_revert_leaves_them(two_agents: EventStore) -> None:
    before = export_bytes(two_agents.state).data
    tagging.create_tag(two_agents, "human", tag="hook", text="this", tracks=["Piano"], from_bar=1, to_bar=2)
    assert export_bytes(two_agents.state).data == before
    at = two_agents.latest_revision()
    set_track(two_agents, "ai.main", "Piano", style="soft")
    tagging.write_memo(two_agents, "ai.second", "hook", "agreed")
    history.revert_to(two_agents, "ai.main", at - 1)  # back to before the tag was even made
    assert two_agents.state["tracks"]["Piano"]["style"] == "sparse"  # the song is back
    assert [m["text"] for m in tags.view(two_agents.state, "hook")["memos"]] == ["this", "agreed"]
    history.undo(two_agents, "human")  # and undoing the revert leaves them too
    assert len(tags.view(two_agents.state, "hook")["memos"]) == 2


def test_agents_change_only_what_they_wrote_and_reply_to_the_rest(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="hook", text="the person's idea", tracks=["Piano"], from_bar=1)
    assert code(tagging.write_memo, two_agents, "ai.main", "hook", "rewritten", memo=1) == "NOT_AUTHOR"
    assert code(tagging.delete_tag, two_agents, "ai.main", "hook") == "NOT_AUTHOR"
    reply = tagging.write_memo(two_agents, "ai.second", "hook", "a player may write too, @ai.main", status="open")
    assert [m["memo"] for m in reply["memos"]] == [1, 2] and reply["memos"][1]["status"] == "open"
    assert tagging.write_memo(two_agents, "ai.second", "hook", "done", memo=2, status="done")["memos"][1]["status"] == "done"
    assert code(tagging.write_memo, two_agents, "ai.second", "hook", "done", memo=2) == "NO_CHANGE"
    assert tagging.write_memo(two_agents, "human", "hook", "edited by the person", memo=2)["memos"][1]["text"] == "edited by the person"
    assert tags.mentions_agent("ask @ai.main please", "ai.main") and not tags.mentions_agent("ask ai.main", "ai.main")
    # periods ending a sentence end the id; what continues it makes another name, which calls only its own agent
    assert all(tags.mentions_agent(f"over to you @ai.main{end}", "ai.main") for end in (".", "...", ",", "!"))
    assert not any(tags.mentions_agent(f"ask @{other}.", "ai.main") for other in ("ai.main2", "ai.main.x", "ai.main-x"))
    assert tags.mentions_agent("ask @ai.main.x.", "ai.main.x")


def test_a_memo_is_credited_to_who_wrote_its_text_and_stays_with_who_started_it(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="hook", text="the person's idea", tracks=["Piano"], from_bar=1)
    tagging.write_memo(two_agents, "ai.second", "hook", "an answer")
    memo = lambda: tags.view(two_agents.state, "hook")["memos"][1]  # noqa: E731
    by = lambda author: [t["tag"] for t in tags.listing(two_agents.state, song_layout(two_agents.state), author=author)]  # noqa: E731
    tagging.write_memo(two_agents, "human", "hook", "an answer", memo=2, status="open")  # a status alone writes no text
    assert memo()["author"] == "ai.second" and by("ai.second") == ["hook"]
    tagging.write_memo(two_agents, "human", "hook", "the person's answer", memo=2)
    assert memo() == {"memo": 2, "text": "the person's answer", "author": "human", "revision": memo()["revision"], "status": "open"}
    assert by("ai.second") == []  # the text it holds is the person's
    replayed = two_agents.state_at(two_agents.latest_revision())["tags"]["hook"]["memos"][1]  # the log read again from the start
    assert (replayed["author"], replayed["started_by"]) == ("human", "ai.second") and "started_by" not in memo()
    # who started it may still change, delete and restore it; another agent may not
    assert code(tagging.write_memo, two_agents, "ai.main", "hook", "mine now", memo=2) == "NOT_AUTHOR"
    assert code(tagging.delete_memo, two_agents, "ai.main", "hook", 2) == "NOT_AUTHOR"
    tagging.delete_memo(two_agents, "ai.second", "hook", 2)
    tagging.restore_memo(two_agents, "ai.second", "hook", 2)
    assert tagging.write_memo(two_agents, "ai.second", "hook", "agreed", memo=2)["memos"][1]["author"] == "ai.second"


def test_deleting_keeps_the_name_and_restoring_brings_memos_back(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "ai.main", tag="hook", text="one", tracks=["Piano"], from_bar=1)
    tagging.write_memo(two_agents, "human", "hook", "two")
    tagging.create_tag(two_agents, "human", tag="other", text="🎵 see #hook, not #hooked, then #hook")
    tagging.delete_tag(two_agents, "ai.main", "hook")
    assert tags.listing(two_agents.state, song_layout(two_agents.state)) == [tags.view(two_agents.state, "other")]
    # where each #hook starts, counted in characters (the studio links them there); shown dimmed
    assert tags.view(two_agents.state, "other")["memos"][0]["mentions"] == [{"tag": "hook", "at": [6, 31], "deleted": True}]
    assert code(tagging.write_memo, two_agents, "human", "hook", "three") == "TAG_DELETED"
    assert code(tagging.create_tag, two_agents, "human", tag="hook") == "TAG_EXISTS"
    tagging.restore_tag(two_agents, "human", "hook")
    assert [m["text"] for m in tags.view(two_agents.state, "hook")["memos"]] == ["one", "two"]
    tagging.delete_memo(two_agents, "human", "hook", 2)
    assert [m["memo"] for m in tags.view(two_agents.state, "hook")["memos"]] == [1]
    tagging.restore_memo(two_agents, "human", "hook", 2)
    assert [m["memo"] for m in tags.view(two_agents.state, "hook")["memos"]] == [1, 2]


def test_a_tag_is_listed_under_who_made_it_or_wrote_a_memo_shown(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="hook", text="the person's idea", tracks=["Piano"], from_bar=1)
    tagging.create_tag(two_agents, "human", tag="fill", text="later")
    tagging.write_memo(two_agents, "ai.second", "hook", "an answer")
    by = lambda author, **kw: [t["tag"] for t in tags.listing(two_agents.state, song_layout(two_agents.state), author=author, **kw)]  # noqa: E731
    assert by("human") == ["hook", "fill"] and by("ai.second") == ["hook"]
    tagging.delete_memo(two_agents, "ai.second", "hook", 2)  # what is left of ai.second is not shown
    assert by("ai.second") == [] and by("ai.second", with_deleted=True) == ["hook"]


def test_a_tag_named_after_a_track_with_a_space_can_still_be_called_by_its_name(two_agents: EventStore) -> None:
    set_track(two_agents, "ai.main", "Piano", new_name="Grand Piano")
    made = tagging.create_tag(two_agents, "human", text="see #Grand_Piano_A", tracks=["Grand Piano"], from_bar=1)
    assert made["tag"] == "Grand_Piano_A" and made["location"]["labels"] == ["Grand Piano@1"]
    assert tags.view(two_agents.state, "Grand_Piano_A")["memos"][0]["mentions"] == [{"tag": "Grand_Piano_A", "at": [4]}]


def test_tags_follow_renamed_tracks_and_renamed_sections(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="second_a", text="x", tracks=["Piano"], from_bar=4, to_bar=5)  # the second A
    set_track(two_agents, "ai.main", "Piano", new_name="Keys")
    assert tags.view(two_agents.state, "second_a")["location"]["labels"] == ["Keys@4-5"]
    renamed = [{"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "B", "bars": 1}, {"name": "Verse", "bars": 2}]  # A leaves: Verse is A renamed
    two_agents.append("ai.main", "structure_set", {"sections": renamed[:2], "occurrences": new_occurrences("Verse", "B", "Verse")})
    location = tags.view(two_agents.state, "second_a")["location"]
    assert location["sections"] == [{"section": "Verse", "occurrence": 2, "from_bar": 1, "to_bar": 2}] and location["bars"] == "4-5"
    delete_track(two_agents, "ai.main", "Keys")
    location = tags.view(two_agents.state, "second_a")["location"]
    assert location["missing"] is True and location["missing_tracks"] == ["Piano"]  # the name it had when tagged


def test_a_copy_beside_its_source_is_new_music(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="second_a", text="x", from_bar=4, to_bar=5)  # the second A
    two_agents.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1}, {"name": "A2", "bars": 2, "copy_of": "A"}], "occurrences": new_occurrences("A", "B", "A2")})
    assert tags.view(two_agents.state, "second_a")["location"]["missing"] is True  # A plays once now; its second occurrence is gone


def test_a_tag_whose_section_left_the_song_is_missing_until_the_section_comes_back(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="bridge", text="x", from_bar=3)  # B, all tracks
    two_agents.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A", "A")})
    assert tags.view(two_agents.state, "bridge")["location"] == {"tracks": [], "track_ids": [], "sections": [{"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1}], "missing": True}
    two_agents.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": " B ", "bars": 1}], "occurrences": new_occurrences("A", " B ")})  # B again, by its name
    location = tags.view(two_agents.state, "bridge")["location"]
    assert "missing" not in location and location["bars"] == "3"
    assert tags.listing(two_agents.state, song_layout(two_agents.state))[0]["location"]["bars"] == "3"


def test_bad_input_is_refused_with_where_it_is(two_agents: EventStore) -> None:
    assert code(tagging.create_tag, two_agents, "human", tag="has space") == "BAD_TAG"
    assert code(tagging.create_tag, two_agents, "human", tracks=["Nope"], from_bar=1) == "TRACK_MISSING"
    assert code(tagging.create_tag, two_agents, "human", tracks=["Piano"], from_bar=9) == "BAD_LOCATION"
    assert code(tagging.create_tag, two_agents, "human", text="   ") == "BAD_MEMO"
    assert code(tagging.write_memo, two_agents, "human", "nope", "x") == "TAG_MISSING"
    tagging.create_tag(two_agents, "human", tag="t", text="x")
    assert code(tagging.write_memo, two_agents, "human", "t", "x", status="maybe") == "BAD_MEMO"
    assert code(tagging.delete_memo, two_agents, "human", "t", 7) == "MEMO_MISSING"
    assert code(tagging.set_tag, two_agents, "human", "t") == "NO_CHANGE"


def test_undo_steps_over_tags_and_takes_them_along_with_a_track_renamed_back(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="hook", text="x", tracks=["Piano"], from_bar=1)
    set_track(two_agents, "ai.main", "Piano", new_name="Keys")
    tagging.write_memo(two_agents, "ai.second", "hook", "reply after the rename")
    undone = write_answer(history.undo(two_agents, "human"))  # the last change to the song is the rename, not the memo
    assert [c["type"] for c in undone["undone"]] == ["track_updated"] and "Piano" in two_agents.state["tracks"]
    assert tags.view(two_agents.state, "hook")["location"]["labels"] == ["Piano@1"]
    assert len(tags.view(two_agents.state, "hook")["memos"]) == 2
    rows = history.history(two_agents)["changes"]
    assert "in_effect" not in rows[1] and rows[1]["type"] == "memo_written"  # a memo is never undone
    history.redo(two_agents, "human")
    assert tags.view(two_agents.state, "hook")["location"]["labels"] == ["Keys@1"]


def test_tag_names_and_memos_have_no_length_limit(studio) -> None:
    """A memo of any length, even past a megabyte from the studio, and a tag name of any length, kept whole."""
    long_name = "the_turn_into_the_chorus_where_the_strings_swell_and_the_lead_rests"
    memo = "let the strings swell here. " * 40_000
    status, made = post(studio, "/api/tags/create", {"tracks": [studio.store.state["tracks"]["Piano"]["id"]], "from_bar": 1, "to_bar": 2, "text": memo})
    assert status == 200 and made["memos"][0]["text"] == memo and len(memo.encode()) > 1 << 20
    assert post(studio, "/api/tags/set", {"tag": made["created_at_revision"], "new_name": long_name})[1]["tag"] == long_name


@pytest.mark.usefixtures("engine_not_run")  # the song's tags are what is written
def test_the_studio_writes_tags_and_memos_as_the_person(studio) -> None:
    status, made = post(studio, "/api/tags/create", {"tracks": [studio.store.state["tracks"]["Piano"]["id"]], "from_bar": 1, "to_bar": 2, "text": "keep this"})
    assert status == 200 and made["tag"] == "Piano_A" and made["author"] == "human"
    tag = made["created_at_revision"]  # the studio names a tag by the revision it was made at, whatever it is called
    assert post(studio, "/api/memos/write", {"tag": tag, "text": "@ai.main softer here"})[0] == 200
    assert post(studio, "/api/tags/set", {"tag": tag, "new_name": "intro"})[1]["tag"] == "intro"
    assert post(studio, "/api/tags/delete", {"tag": tag})[1]["deleted"] is True
    assert "deleted" not in post(studio, "/api/tags/restore", {"tag": tag})[1]
    assert post(studio, "/api/memos/delete", {"tag": tag, "memo": 2})[1]["memos"][1]["deleted"] is True
    assert "deleted" not in post(studio, "/api/memos/restore", {"tag": tag, "memo": 2})[1]["memos"][1]
    status, err = post(studio, "/api/memos/write", {"tag": tag, "txt": "x"})
    assert status == 400 and err["error"]["code"] == "UNKNOWN_ARGUMENT"
    shown = studio_song(studio)
    assert [t["tag"] for t in shown["tags"]] == ["intro"] and len(shown["tags"][0]["memos"]) == 2
    # the studio's new tag on the selected bars: a name alone, or a name with its first memo, each one recorded change
    piano, before = studio.store.state["tracks"]["Piano"]["id"], studio.store.latest_revision()
    status, named = post(studio, "/api/tags/create", {"tracks": [piano], "from_bar": 3, "to_bar": 3, "tag": "turn"})
    assert status == 200 and (named["tag"], named["memos"], named["revision"]) == ("turn", [], before + 1)
    status, both = post(studio, "/api/tags/create", {"tracks": [piano], "from_bar": 4, "to_bar": 5, "tag": "lift", "text": "fuller here"})
    assert status == 200 and both["revision"] == before + 2 and [(m["memo"], m["text"]) for m in both["memos"]] == [(1, "fuller here")]


def test_a_tag_stays_on_its_music_when_sections_are_reordered(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="bridge", text="x", tracks=["Drums"], from_bar=3)  # B
    two_agents.append("ai.main", "structure_set", {"sections": [{"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "occurrences": new_occurrences("B", "A", "A")})
    location = tags.view(two_agents.state, "bridge")["location"]
    assert location["sections"] == [{"section": "B", "occurrence": 1, "from_bar": 1, "to_bar": 1}] and location["labels"] == ["Drums@1"]


def test_a_tag_whose_sections_moved_apart_is_shown_as_each_stretch(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="turn", text="x", tracks=["Piano"], from_bar=2, to_bar=3)  # the end of the first A, and B
    two_agents.append("ai.main", "structure_set", {"sections": [{"name": "B", "bars": 1}, {"name": "A", "bars": 2}], "occurrences": new_occurrences("B", "A", "A")})
    location = tags.view(two_agents.state, "turn")["location"]
    assert location["ranges"] == [[1, 1], [3, 3]] and location["bars"] == "1, 3" and location["labels"] == ["Piano@1", "Piano@3"]


def test_a_new_track_with_a_deleted_tracks_name_does_not_take_its_tags(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="keys", text="x", tracks=["Piano"], from_bar=1)
    delete_track(two_agents, "ai.main", "Piano")
    create_track(two_agents, "ai.main", "Piano", "Acoustic Grand Piano")
    location = tags.view(two_agents.state, "keys")["location"]
    assert location["missing"] is True and location["missing_tracks"] == ["Piano"]


def test_a_tag_gives_its_tracks_by_id_so_swapped_names_do_not_move_it(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="keys", text="x", tracks=["Piano"], from_bar=1)
    piano = two_agents.state["tracks"]["Piano"]["id"]
    set_track(two_agents, "ai.main", "Piano", new_name="Keys")
    set_track(two_agents, "ai.main", "Drums", new_name="Piano")
    location = tags.view(two_agents.state, "keys")["location"]
    assert location["tracks"] == ["Keys"] and location["track_ids"] == [piano] == [two_agents.state["tracks"]["Keys"]["id"]]


def test_a_status_needs_a_memo_to_belong_to(two_agents: EventStore) -> None:
    assert code(tagging.create_tag, two_agents, "human", status="done") == "BAD_MEMO"
    assert code(tagging.create_tag, two_agents, "human", text="x", status="maybe") == "BAD_MEMO"


def test_of_two_copies_of_a_section_that_leaves_only_the_first_is_it_renamed(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="first_a", text="x", from_bar=1, to_bar=2)
    sections = [{"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "B", "bars": 1}, {"name": "Chorus", "bars": 2, "copy_of": "A"}]
    two_agents.append("ai.main", "structure_set", {"sections": sections, "occurrences": new_occurrences(*(row["name"] for row in sections))})
    ids = {name: section["id"] for name, section in two_agents.state["structure"]["sections"].items()}
    assert ids["Verse"] != ids["Chorus"]
    assert tags.view(two_agents.state, "first_a")["location"]["sections"][0]["section"] == "Verse"


def test_a_section_respelled_beside_another_copy_of_it_is_the_one_renamed(two_agents: EventStore) -> None:
    # The respelling is that section, wherever the other copy stands in the list, and whether the section is in the song
    # or left out of it.
    tagging.create_tag(two_agents, "human", tag="on_b", text="x", from_bar=3, to_bar=3)
    for copy, left_out in (("X", False), ("Y", True)):
        b = two_agents.state["structure"]["sections"]["B"]["id"]
        if left_out:
            two_agents.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}], "occurrences": new_occurrences("A")})
        sections = [{"name": "A", "bars": 2}, {"name": copy, "bars": 1, "copy_of": "B"}, {"name": "B ", "bars": 1, "copy_of": "B"}]
        two_agents.append("ai.main", "structure_set", {"sections": sections, "occurrences": new_occurrences(*(row["name"] for row in sections))})
        ids = {name: section["id"] for name, section in two_agents.state["structure"]["sections"].items()}
        assert ids["B "] == b and ids[copy] != b and "B" not in ids
        assert tags.view(two_agents.state, "on_b")["location"]["sections"][0]["section"] == "B "
        two_agents.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}, {"name": "B", "bars": 1, "copy_of": "B "}], "occurrences": new_occurrences("A", "B")})


def test_a_revert_across_a_section_rename_finds_the_tag_under_each_name(two_agents: EventStore) -> None:
    tagging.create_tag(two_agents, "human", tag="second_a", text="x", from_bar=4, to_bar=5)
    two_agents.append("ai.main", "structure_set", {"sections": [{"name": "Verse", "bars": 2, "copy_of": "A"}, {"name": "B", "bars": 1}], "occurrences": new_occurrences("Verse", "B", "Verse")})
    history.undo(two_agents, "human")
    location = tags.view(two_agents.state, "second_a")["location"]
    assert location["sections"][0]["section"] == "A" and location["bars"] == "4-5"
    history.redo(two_agents, "human")
    assert tags.view(two_agents.state, "second_a")["location"]["sections"][0]["section"] == "Verse"


def test_every_tag_tool_returns_the_change_it_recorded(two_agents: EventStore) -> None:
    """`revision` in a tag tool's result is the change just recorded; the tag's own creation is `created_at_revision`."""
    made = tagging.create_tag(two_agents, "ai.main", tag="hook", text="one", tracks=["Piano"], from_bar=1)
    created = made["revision"]
    for call in (
        lambda: tagging.write_memo(two_agents, "ai.main", "hook", "two"),
        lambda: tagging.set_tag(two_agents, "ai.main", "hook", new_name="riff"),
        lambda: tagging.delete_memo(two_agents, "ai.main", "riff", 2),
        lambda: tagging.restore_memo(two_agents, "ai.main", "riff", 2),
        lambda: tagging.delete_tag(two_agents, "ai.main", "riff"),
        lambda: tagging.restore_tag(two_agents, "ai.main", "riff"),
    ):
        result = call()
        assert result["revision"] == two_agents.latest_revision() > created
        assert result["created_at_revision"] == created


def test_an_agent_marks_moves_and_reads_tags_through_the_tools(song) -> None:
    before = export_bytes(song["store"].state).data
    made = payload(tool(song, "create_tag", {"text": "lift here", "tracks": ["Piano"], "from_bar": 1, "to_bar": 2, "status": "open"}))
    assert (made["tag"], made["author"], made["location"]["labels"]) == ("Piano_A", "ai.main", ["Piano@1-2"])
    assert made["memos"] == [{"memo": 1, "text": "lift here", "author": "ai.main", "revision": made["revision"], "status": "open"}]

    moved = payload(tool(song, "set_tag", {"tag": "Piano_A", "tracks": ["Drums"], "from_bar": 3, "to_bar": 3}))
    assert moved["location"]["labels"] == ["Drums@3"] and moved["memos"] == made["memos"]
    assert [t["tag"] for t in payload(tool(song, "get_tags", {"track": "Drums"}))["tags"]] == ["Piano_A"]
    assert payload(tool(song, "get_tags", {"track": "Piano"}))["tags"] == []
    assert payload(tool(song, "set_tag", {"tag": "Piano_A", "whole_song": True}))["location"] is None

    payload(tool(song, "write_memo", {"tag": "Piano_A", "text": "done, a fill on the snare", "status": "done"}))
    payload(tool(song, "delete_memo", {"tag": "Piano_A", "memo": 2}))
    assert [m["memo"] for m in payload(tool(song, "get_tags", {"tag": "Piano_A"}))["tags"][0]["memos"]] == [1]
    payload(tool(song, "restore_memo", {"tag": "Piano_A", "memo": 2}))
    assert [t["tag"] for t in payload(tool(song, "get_tags", {"author": "ai.main"}))["tags"]] == ["Piano_A"]

    payload(tool(song, "delete_tag", {"tag": "Piano_A"}))
    assert payload(tool(song, "get_state"))["tag_count"] == 0 and payload(tool(song, "get_tags"))["tags"] == []
    assert payload(tool(song, "get_tags", {"deleted": True}))["tags"][0]["deleted"] is True
    payload(tool(song, "restore_tag", {"tag": "Piano_A"}))
    assert payload(tool(song, "get_state"))["tag_count"] == 1 and [t["tag"] for t in payload(tool(song, "get_tags"))["tags"]] == ["Piano_A"]
    missing = error(tool(song, "get_tags", {"tag": "nope"}))
    assert (missing["code"], missing["where"]) == ("TAG_MISSING", "tag") and "Piano_A" in missing["hint"]
    assert export_bytes(song["store"].state).data == before  # tags and memos are not in the music
    assert not Path(str(song["ws"].common_mid)).exists()  # and no call wrote a file


def test_a_memo_calling_the_agent_reaches_it_with_its_next_call(studio, song) -> None:
    payload(tool(song, "join"))  # the agent's first call: from here on it is told what others change
    status, _ = post(studio, "/api/tags/create", {"tracks": [studio.store.state["tracks"]["Piano"]["id"]], "from_bar": 1, "to_bar": 2, "text": "@ai.main softer here\nand slower"})
    assert status == 200
    told = payload(tool(song, "get_tags"))["changes_by_others"]["changes"]
    assert [(c["author"], c["type"], c.get("mentions_you")) for c in told] == [("human", "tag_created", True)]
    assert "first_line" not in told[0] and "text" not in told[0]  # the text is read with get_tags, never carried in the news
    post(studio, "/api/memos/write", {"tag": told[0]["revision"], "text": "no one called"})  # the tag made at that change
    told = payload(tool(song, "get_tags"))["changes_by_others"]["changes"]
    assert [(c["type"], c.get("mentions_you")) for c in told] == [("memo_written", None)]
