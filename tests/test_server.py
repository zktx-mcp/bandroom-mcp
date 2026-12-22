"""The MCP server: the tools in-process, and the stdio process configured in .mcp.json."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from bandroom.core.history import CHANGES_SHOWN, HISTORY_PAGE, MEMO_TEXT
from bandroom.core.tracks import set_track
from bandroom.errors import BandroomError
from bandroom.mcp_tools import _answer
from bandroom.server import create_server, resolve_workspace
from bandroom.workspace import MAIN_AGENT_ID, read_json

from .conftest import new_occurrences, REFERENCE_OWNERS, REFERENCE_TRACKS, SECOND_AGENT, call, error, multibyte, payload, reference_name, reference_song, registered_tools, tool


def mcp_json_params(ws, *, cwd) -> StdioServerParameters:
    """Read the command, arguments and environment from the project's .mcp.json."""
    entry = read_json(ws.mcp_json)["mcpServers"]["bandroom"]
    assert entry["type"] == "stdio"
    return StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"], cwd=cwd)


# --- tools ---------------------------------------------------------------


def test_join(song):
    data = payload(tool(song, "join"))
    assert (set(data), data["agent_id"], data["role"]) == ({"agent_id", "role", "song"}, MAIN_AGENT_ID, "main")
    assert [(s["section"], s["bars"]) for s in data["song"]["occurrences"]] == [("A", 2), ("B", 1), ("A", 2)]


def test_get_state_views(song):
    summary = payload(tool(song, "get_state"))
    assert [t["track"] for t in summary["tracks"]] == ["Piano", "Drums"]
    whole = payload(tool(song, "get_state", {"detail": "song"}))
    assert whole["library"]["instrument"] == sorted(t["instrument"] for t in song["store"].state["tracks"].values())

    section = payload(tool(song, "get_state", {"detail": "section", "section": "A"}))
    assert [o["start_bar"] for o in section["occurrences"]] == [1, 4] and "Piano" in section["clips"]

    notes = payload(tool(song, "get_state", {"detail": "notes", "section": "A", "track": "Piano"}))
    assert notes["notes"] == [["1:1:0", "C4", 960, 90]]

    err = error(tool(song, "get_state", {"detail": "notes", "section": "A"}))
    assert err["code"] == "BAD_ARGUMENT"


def test_export_midi(song):
    latest = payload(tool(song, "export_midi"))
    assert latest["path"] == str(song["ws"].common_mid) and latest["notes"] == 3
    past = payload(tool(song, "export_midi", {"at_revision": 2}))
    assert past["path"].endswith("exports/at-000002.mid") and past["notes"] == 0
    assert error(tool(song, "export_midi", {"at_revision": 999}))["code"] == "BAD_REVISION"


def test_a_server_started_without_a_token_refuses_calls(song):
    err = error(tool(song, "join", token=None))
    assert err["code"] == "NO_TOKEN" and "bandroom connect" in err["hint"]


def test_a_server_started_with_a_foreign_token_refuses_calls(song):
    assert error(tool(song, "get_state", token="nope"))["code"] == "BAD_TOKEN"


# --- the stdio process ---------------------------------------------------


def test_stdio_server_started_from_mcp_json(song):
    async def run():
        async with Client(mcp_json_params(song["ws"], cwd=song["ws"].root)) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            return names, await client.call_tool("join", {}), await client.call_tool("get_state", {})

    names, joined, summary = asyncio.run(run())
    served_here = sorted(t.name for t in registered_tools(song))
    assert names == served_here and "join" in names  # the process serves every tool
    assert payload(joined)["agent_id"] == MAIN_AGENT_ID
    assert [t["track"] for t in payload(summary)["tracks"]] == ["Piano", "Drums"]


def test_stdio_server_started_outside_the_folder_uses_the_project_path(song, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    summary = payload(call(mcp_json_params(song["ws"], cwd=elsewhere), "get_state"))
    assert [t["track"] for t in summary["tracks"]] == ["Piano", "Drums"]


def test_stdio_server_outside_any_project_fails_on_stderr_only(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "bandroom", "mcp"],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""  # stdout belongs to the MCP protocol
    assert "NOT_A_PROJECT" in proc.stderr


def test_the_working_directory_wins_over_the_project_path(project, tmp_path, monkeypatch):
    original = project.workspace.root
    copy = tmp_path / "copy"
    shutil.copytree(original, copy)

    monkeypatch.chdir(copy)  # a copied folder must never write to the original
    assert resolve_workspace(original).root == copy.resolve()

    monkeypatch.chdir(tmp_path)  # not inside a project: fall back to the path from .mcp.json
    assert resolve_workspace(original).root == original
    with pytest.raises(BandroomError) as exc:
        resolve_workspace(None)
    assert exc.value.code == "NOT_A_PROJECT"


@pytest.mark.parametrize(
    ("tool_name", "args", "where", "takes"),
    [
        ("get_state", {"detail": "bogus"}, "detail", "one of: summary, song, track, section, notes, clip"),
        ("get_state", {"detail": "section", "section": 5}, "section", "text, or leave it out"),
        ("create_track", {"track": "Lead"}, "instrument", "is required and takes a whole number or text or an object"),
        ("set_track", {"track": "Piano", "mix": "loud"}, "mix", "an object, or leave it out"),
        # a value is taken as it is, as the studio and the write rules take it
        ("create_track", {"track": "Lead", "instrument": True}, "instrument", "a whole number or text or an object"),
        ("create_track", {"track": "Lead", "instrument": 73.0}, "instrument", "a whole number"),
        ("create_track", {"track": "Lead", "instrument": ["Flute"]}, "instrument", "a whole number or text or an object"),
        ("set_track", {"track": "Piano", "bend_range": "12"}, "bend_range", "a number, or leave it out"),
        ("create_tag", {"text": "x", "from_bar": True}, "from_bar", "a whole number, or leave it out"),
        ("create_tag", {"text": "x", "tracks": "Piano"}, "tracks", "a list of text, or leave it out"),
    ],
)
def test_an_argument_of_the_wrong_type_is_an_error_like_any_other(song, tool_name, args, where, takes):
    revision = song["store"].latest_revision()
    refused = error(tool(song, tool_name, args))
    assert (refused["code"], refused["where"]) == ("BAD_ARGUMENT", where) and takes in refused["message"]
    assert song["store"].latest_revision() == revision


def test_an_unexpected_failure_is_an_error_like_any_other(song, monkeypatch):
    from bandroom import mcp_tools

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setitem(mcp_tools._GET_STATE, "summary", (broken, (), False))
    refused = error(tool(song, "get_state"))
    assert refused["code"] == "INTERNAL_ERROR" and "doctor" in refused["hint"] and "boom" not in refused["message"]


def test_calls_faster_than_the_server_takes_them_are_refused_before_anything_is_done(song, monkeypatch):
    """One server, its clock in the test's hands. A burst of composing (a write and its readback, over and over) is
    taken whole; past it, a call is refused as it comes, with how long to wait: nothing is written, made or told for
    it, and what others changed meanwhile is told by the next call taken. A call to no tool is told as before."""
    from bandroom import listening, mcp_tools

    now = [0.0]
    server = create_server(song["store"], song["ws"], song["token"])
    server.admission = mcp_tools.Admission(clock=lambda: now[0])
    monkeypatch.setattr(listening, "common_audio", lambda *args: pytest.fail("made for a refused call"))
    store, seen = song["store"], song["ws"].cache_dir / "seen.json"

    async def run():
        async with Client(server) as client:
            taken = [await client.call_tool("join", {})]
            for volume in range(1, (mcp_tools.ADMITTED - 1) // 2 + 1):
                taken.append(await client.call_tool("set_track", {"track": "Piano", "mix": {"volume": volume}}))
                taken.append(await client.call_tool("get_state", {"detail": "track", "track": "Piano"}))
            taken.append(await client.call_tool("get_history", {"limit": 1}))
            assert len(taken) == mcp_tools.ADMITTED and not [answer for answer in taken if answer.is_error]
            store.append("human", "track_updated", {"track": "Drums", "mix": {"volume": 30}})  # the person, meanwhile
            revision, told = store.latest_revision(), seen.read_bytes()
            refused = [await client.call_tool("set_track", {"track": "Piano", "mix": {"volume": 100}}),
                       await client.call_tool("listen", {"bars": "1"})]
            assert store.latest_revision() == revision and seen.read_bytes() == told
            now[0] += 1 / mcp_tools.REFILL  # the time one call takes back
            news = await client.call_tool("get_state", {})
            unknown = await client.call_tool("no_such_tool", {})
            return refused, news, unknown, await client.call_tool("join", {})

    refused, news, unknown, again = asyncio.run(run())
    for answer in refused:
        assert [c.type for c in answer.content] == ["text"]  # no audio, and the usual error and nothing else
        body = error(answer)
        assert set(body) == {"code", "message", "where", "hint"} and body["code"] == "TOO_MANY_CALLS"
        assert "Nothing was done" in body["hint"] and "Wait 1 second," in body["hint"]
    assert [change["target"] for change in payload(news)["changes_by_others"]["changes"]] == ["Drums"]
    assert error(unknown)["code"] == "UNKNOWN_TOOL"  # neither counted nor refused
    assert error(again)["code"] == "TOO_MANY_CALLS"  # the one call that time gave back was taken
    now[0] += 3600  # a long pause gives back no more than the burst
    assert [server.admission.wait() for _ in range(mcp_tools.ADMITTED)] == [0.0] * mcp_tools.ADMITTED
    assert server.admission.wait() == 1 / mcp_tools.REFILL


def test_export_midi_says_when_the_file_cannot_be_written(song):
    song["ws"].common_mid.mkdir()
    refused = error(tool(song, "export_midi"))
    assert refused["code"] == "EXPORT_FAILED" and refused["where"] == str(song["ws"].common_mid)
    assert song["ws"].common_mid.is_dir()


def test_an_argument_means_what_its_declared_type_takes(song):
    """A value is read by one reading, as the tool's declared type takes it, for the check and the call alike (the same
    reader for both, not one shared read): text is text where
    an argument takes text, the text "null" is not a null, and text holding a list is a list only where the argument
    takes a list and no text."""
    revision = song["store"].latest_revision()
    refused = error(tool(song, "revert", {"to_revision": "null"}))  # not an undo of the last change
    assert (refused["code"], refused["where"]) == ("BAD_ARGUMENT", "to_revision") and song["store"].latest_revision() == revision
    payload(tool(song, "set_song_info", {"title": "[1]"}))
    assert payload(tool(song, "get_state"))["title"] == "[1]"
    payload(tool(song, "create_tag", {"tag": "word", "text": "null", "tracks": '["Piano"]', "from_bar": 1}))
    made, = payload(tool(song, "get_tags"))["tags"]
    assert made["memos"][0]["text"] == "null" and made["location"]["tracks"] == ["Piano"]
    undone = payload(tool(song, "revert", {"to_revision": None}))  # a JSON null keeps its meaning: undo the last change
    assert undone["revision"] == song["store"].latest_revision() and undone["undone"]


def own_bytes(answer) -> int:
    """The size of an answer without what others changed, which rides on every answer and is bounded instead by how
    many changes it shows (``CHANGES_SHOWN``): the text an agent would read, less that part."""
    body = payload(answer)
    body.pop("changes_by_others", None)
    return len(_answer(body).content[0].text.encode())


def test_the_summary_and_the_history_fit_in_2_kb_on_the_reference_song(empty):
    """Sizes are of the text an agent reads, the only form these reads take, on the reference song with its names in
    multibyte letters. The summary leaves out what is one level down and says where; the history gives one page and says how to
    read the rest."""
    reference_song(empty, in_multibyte=True)
    summary = tool(empty, "get_state")
    assert [c.type for c in summary.content] == ["text"] and summary.structured_content is None  # given once, as text
    assert len(summary.content[0].text.encode()) <= 2048
    assert all(f"'{level}'" in payload(summary)["read_more"] for level in ("song", "track", "section"))
    assert all("output_schema" not in t.model_dump(exclude_none=True) for t in registered_tools(empty))
    history = tool(empty, "get_history")
    assert len(history.content[0].text.encode()) <= 2048
    first = payload(history)
    assert first["older"] > 0 and "limit=0" in first["read_more"]
    cursor = int(first["read_more"].split("before=")[1].split(",")[0])
    second = payload(tool(empty, "get_history", {"before": cursor}))  # the next page, as read_more says
    assert [r["revision"] for r in second["changes"]] == list(range(cursor - 1, cursor - 1 - HISTORY_PAGE, -1))
    assert second["older"] == first["older"] - HISTORY_PAGE and f"before={cursor - HISTORY_PAGE}," in second["read_more"]
    last = payload(tool(empty, "get_history", {"before": 4}))  # the last page: nothing older, nowhere further
    assert [r["revision"] for r in last["changes"]] == [3, 2, 1] and "older" not in last and "read_more" not in last
    assert len(payload(tool(empty, "get_history", {"limit": 0}))["changes"]) == empty["store"].latest_revision()
    # With what others changed on top, as an hour in the studio brings it (a few mix moves, a clip and a memo calling
    # the agent), the whole answer fits too; at their largest, the changes shown may take it a little past (below).
    edits_in_the_studio(empty["store"], memos=1, volumes=3, tag=MULTIBYTE_TAG, in_multibyte=True)
    told = tool(empty, "get_state")
    assert len(told.content[0].text.encode()) <= 2048 and len(payload(told)["changes_by_others"]["changes"]) == CHANGES_SHOWN
    for volume in (70, 71, 72):  # and again before the history is read
        empty["store"].append("human", "track_updated", {"track": reference_name("Bass", True), "mix": {"volume": volume}})
    empty["store"].append("human", "tag_created", {"tag": f"{MULTIBYTE_TAG}_2", "location": None, "text": f"@ai.main {LONG_MEMO}"})
    told = tool(empty, "get_history")
    assert len(told.content[0].text.encode()) <= 2048 and len(payload(told)["changes_by_others"]["changes"]) == CHANGES_SHOWN


# A long memo in multibyte letters, and a tag name in multibyte letters as long as a person would give it; RENAMED is what a renamed tag's
# name gains.
LONG_MEMO = multibyte("*** * ** ** * ** *** * ** **** ") * 6
MULTIBYTE_TAG = multibyte("**_**_***")
RENAMED = multibyte("_*")


def edits_in_the_studio(store, memos: int = 1, volumes: int = 16, tag: str = "Lead_air", in_multibyte: bool = False) -> None:
    """The person works for a while: mix moves on every track, writes in Lead (the track they locked), then leaves
    memos that call the agent (on the reference song with its names in multibyte letters when asked)."""
    name = lambda english: reference_name(english, in_multibyte)  # noqa: E731
    for i in range(volumes):
        store.append("human", "track_updated", {"track": name(REFERENCE_TRACKS[i % len(REFERENCE_TRACKS)][0]), "mix": {"volume": 50 + i}})
    store.append("human", "clips_written", {"track": name("Lead"), "clips": [{"section": name("Verse"), "kind": "notes", "notes": [{"position": "1:1:0", "pitch": "E5", "duration": "2n"}]}]})
    for n in range(memos):
        store.append("human", "tag_created", {"tag": f"{tag}_{n}", "location": {"tracks": [name("Lead")], "from_bar": 13, "to_bar": 20}, "text": f"@ai.main {LONG_MEMO}"})


def the_largest_summary(empty):
    """A large default answer as the person and agents would make it: the summary of the reference song in
    multibyte letters (its track and section names too, every track saying its owner), with memos in multibyte letters on tag names in
    multibyte letters, most of them not shown, each renamed and deleted since, after a thousand changes. Names have no byte bound
    (a title has no length limit at all), so this is measured on names as long as a person gives them."""
    reference_song(empty, in_multibyte=True)
    store = empty["store"]
    last = payload(tool(empty, "get_state"))["occurrences"][-1]["section"]
    payload(tool(empty, "set_structure", {"occurrence_settings": [{"occurrence": {"last": last},
        "tempo_map": [{"bar": 1, "bpm": 96}, {"bar": 3, "bpm": 70, "ramp": True}], "key_changes": [{"bar": 1, "key": "Bb"}]}]}))
    for i in range(1000):  # a long session, so revisions take four digits
        store.append("human", "track_updated", {"track": reference_name("Bass", True), "mix": {"volume": i % 100}})
    payload(tool(empty, "get_state"))
    edits_in_the_studio(store, memos=12, tag=MULTIBYTE_TAG, in_multibyte=True)
    for n in range(12):  # each memo row at its largest: renamed since (in multibyte letters) and deleted since
        store.append("human", "tag_updated", {"tag": f"{MULTIBYTE_TAG}_{n}", "new_name": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
        store.append("human", "tag_deleted", {"tag": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
    for part in ("verse1", "verse2", "harmony", "tenor", "bass", "bridge"):  # vocal parts with their voices, which the summary counts
        store.append("ai.main", "lyrics_written", {"lyrics": f"{multibyte('**')}_{part}", "text": LONG_MEMO, "voice": f"choir/{part}"})
    return tool(empty, "get_state")


def test_the_largest_summary_fits_in_2_kb_and_tells_a_few_changes_by_where_they_are(empty):
    """The summary keeps within 2 KB; what others changed rides on it, a few changes, each memo told by its tag, never
    its text."""
    answer = the_largest_summary(empty)
    assert own_bytes(answer) <= 2048
    summary = payload(answer)
    assert [set(a) for a in summary["agents"]] == [{"agent_id", "role"}] * 2 and all("owner" in t for t in summary["tracks"])
    assert summary["lyrics_count"] == 6 and "'lyrics'" in summary["read_more"]
    told = summary["changes_by_others"]
    assert len(told["changes"]) == CHANGES_SHOWN
    assert all(c["tag"].endswith(RENAMED) and c["deleted"] for c in told["changes"])  # the news says where they are now
    assert all(set(c) == {"revision", "author", "type", "target", "tag", "deleted", "mentions_you"} for c in told["changes"])  # no text
    assert (told["not_shown"], told["not_shown_mentions_you"]) == (16 + 1 + 12 + 24 - CHANGES_SHOWN, 12 - CHANGES_SHOWN)
    assert MEMO_TEXT in told["read_more"]


def test_a_page_of_history_stays_within_2_kb(empty):
    """Its largest rows: memos in multibyte letters by a second agent calling this one, on tag names in multibyte letters, each renamed and
    deleted since, after a thousand changes and with a redo waiting; read first, so the news of those changes rides
    on it. Measured on names as long as a person gives them, as the news is."""
    reference_song(empty, in_multibyte=True)
    store = empty["store"]
    for i in range(1000):
        store.append("human", "track_updated", {"track": reference_name("Bass", True), "mix": {"volume": i % 100}})
    payload(tool(empty, "revert"))  # an undo: the history says where to redo
    first = store.latest_revision() + 1
    for n in range(HISTORY_PAGE):
        store.append("ai.second", "tag_created", {"tag": f"{MULTIBYTE_TAG}_{n}", "location": None, "text": f"@ai.main {LONG_MEMO}"})
    for n in range(HISTORY_PAGE):
        store.append("ai.second", "tag_updated", {"tag": f"{MULTIBYTE_TAG}_{n}", "new_name": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
        store.append("ai.second", "tag_deleted", {"tag": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
    page = tool(empty, "get_history", {"before": first + HISTORY_PAGE})  # the page of those memos
    assert own_bytes(page) <= 2048 and len(payload(page)["changes_by_others"]["changes"]) == CHANGES_SHOWN and "redo_to" in payload(page)
    rows = payload(page)["changes"]
    assert all(set(r) >= {"tag", "deleted", "mentions_you"} for r in rows) and len(rows) == HISTORY_PAGE


def test_the_news_says_where_a_memo_is_read_now(empty):
    reference_song(empty)
    store = empty["store"]
    payload(tool(empty, "get_state"))
    store.append("human", "track_updated", {"track": "Bass", "mix": {"volume": 40}})
    assert "read_more" not in payload(tool(empty, "get_state"))["changes_by_others"]  # no memo, nothing more to read
    store.append("human", "memo_written", {"tag": "song", "text": "a thought for no one"})
    for volume in (41, 42):
        store.append("human", "track_updated", {"track": "Bass", "mix": {"volume": volume}})
    told = payload(tool(empty, "get_state"))["changes_by_others"]
    assert [c["type"] for c in told["changes"]] == ["track_updated"] * 2 and told["read_more"].startswith(MEMO_TEXT)  # a memo not shown too
    store.append("human", "tag_created", {"tag": "old_name", "location": None, "text": "@ai.main do this"})
    store.append("human", "tag_updated", {"tag": "old_name", "new_name": "new_name"})
    store.append("human", "memo_written", {"tag": "new_name", "memo": 1, "text": "@ai.main do this, and that"})  # edited since
    store.append("human", "tag_updated", {"tag": "new_name", "new_name": "newest"})
    store.append("human", "tag_created", {"tag": "old_name", "location": None, "text": "another tag of the old name"})
    store.append("human", "memo_written", {"tag": "newest", "text": "and this, then forget it"})
    store.append("human", "memo_deleted", {"tag": "newest", "memo": 2})
    told = payload(tool(empty, "get_state"))["changes_by_others"]
    assert told["read_more"].startswith(MEMO_TEXT)  # memos among the news, shown or not, say where their text is
    rows = payload(tool(empty, "get_history", {"limit": 8}))["changes"]
    created = next(c for c in rows if c["type"] == "tag_created" and c.get("mentions_you"))
    edited, written = reversed([c for c in rows if c["type"] == "memo_written"])  # oldest first
    assert (created["target"], created["tag"], created.get("deleted")) == ("old_name", "newest", None)  # renamed since
    assert (edited["target"], edited["tag"]) == ("new_name", "newest")  # an edit says it as well
    assert (written.get("tag"), written["deleted"]) == (None, True)  # deleted since: read with deleted=true
    memo = payload(tool(empty, "get_tags", {"tag": created["tag"], "deleted": True}))["tags"][0]["memos"]
    assert [m["text"] for m in memo] == ["@ai.main do this, and that", "and this, then forget it"]  # not the other old_name
    # the calling memo once (by its edit, under its name now), then the latest change
    assert [(c["type"], c.get("tag"), c.get("deleted")) for c in told["changes"]] == [("memo_written", "newest", None), ("memo_deleted", None, True)]


def test_every_change_to_a_tag_says_where_that_tag_is_now(empty):
    """Changes to the tag itself too, after renames and a name taken by another tag."""
    reference_song(empty)
    store = empty["store"]
    store.append("human", "tag_created", {"tag": "bare", "location": None})
    store.append("human", "tag_created", {"tag": "noted", "location": None, "text": "first"})
    store.append("human", "memo_written", {"tag": "noted", "text": "second"})
    store.append("human", "memo_deleted", {"tag": "noted", "memo": 2})
    store.append("human", "memo_restored", {"tag": "noted", "memo": 2})
    store.append("human", "tag_deleted", {"tag": "bare"})
    store.append("human", "tag_restored", {"tag": "bare"})
    store.append("human", "tag_updated", {"tag": "bare", "new_name": "bare2"})
    store.append("human", "tag_updated", {"tag": "noted", "new_name": "noted2"})
    store.append("human", "tag_created", {"tag": "bare", "location": None})
    store.append("human", "tag_created", {"tag": "noted", "location": None, "text": "someone else"})
    rows = payload(tool(empty, "get_history", {"limit": 11}))["changes"][2:]  # all but the two new tags
    tags = {t["tag"]: t["created_at_revision"] for t in payload(tool(empty, "get_tags", {"deleted": True}))["tags"]}
    assert {c["type"] for c in rows} == {"tag_created", "memo_written", "memo_deleted", "memo_restored", "tag_deleted", "tag_restored", "tag_updated"}
    for change in rows:  # each reads the tag it changed, under its name now
        assert tags[change.get("tag", change["target"])] == (rows[-1] if change["target"] == "bare" else rows[-2])["revision"]
        assert "deleted" not in change  # all restored


def test_a_memo_written_more_than_once_is_one_change_told_by_its_latest_writing(empty):
    reference_song(empty)
    store = empty["store"]
    payload(tool(empty, "get_state"))
    store.append("human", "tag_created", {"tag": "first", "location": None, "text": "@ai.main one"})
    store.append("human", "tag_updated", {"tag": "first", "new_name": "renamed"})  # the same memo, under another name
    store.append("human", "memo_written", {"tag": "renamed", "memo": 1, "text": "@ai.main one, again"})
    told = payload(tool(empty, "get_state"))["changes_by_others"]
    assert [(c["type"], c.get("mentions_you")) for c in told["changes"]] == [("tag_updated", None), ("memo_written", True)]
    assert "not_shown" not in told  # nothing left to read
    store.append("human", "track_updated", {"track": "Bass", "mix": {"volume": 40}})
    payload(tool(empty, "get_state"))
    store.append("human", "tag_created", {"tag": "second", "location": None, "text": "@ai.main two"})
    store.append("human", "memo_written", {"tag": "second", "memo": 1, "text": "@ai.main two, again"})
    store.append("human", "memo_written", {"tag": "second", "memo": 1, "text": "never mind"})  # calls no one now
    store.append("human", "tag_created", {"tag": "third", "location": None, "text": "@ai.main three"})
    store.append("human", "track_updated", {"track": "Bass", "mix": {"volume": 41}})
    told = payload(tool(empty, "get_state"))["changes_by_others"]
    assert [(c["target"], c.get("mentions_you")) for c in told["changes"]] == [("third", True), ("Bass", None)]
    assert told["not_shown"] == 1 and "not_shown_mentions_you" not in told  # "second", by its latest writing
    store.append("human", "memo_deleted", {"tag": "third", "memo": 1})
    told = payload(tool(empty, "get_state"))["changes_by_others"]  # a memo deleted is read where its text is
    assert [(c["type"], c["deleted"]) for c in told["changes"]] == [("memo_deleted", True)] and told["read_more"] == MEMO_TEXT


def test_a_memo_calling_the_agent_is_told_before_later_changes(empty):
    reference_song(empty)
    store = empty["store"]
    store.append("human", "tag_created", {"tag": "Lead_air", "location": {"tracks": ["Lead"], "from_bar": 13, "to_bar": 20}, "text": "@ai.main rewrite the chorus melody"})
    for volume in (40, 41, 42):
        store.append("human", "track_updated", {"track": "Bass", "mix": {"volume": volume}})
    told = payload(tool(empty, "get_state"))["changes_by_others"]
    assert [(c["type"], c.get("mentions_you")) for c in told["changes"]] == [("tag_created", True), ("track_updated", None)]
    assert told["not_shown"] == 2 and "not_shown_mentions_you" not in told
    seen = store.latest_revision()
    for n in range(4):
        store.append("human", "tag_created", {"tag": f"call_{n}", "location": None, "text": f"@ai.main question {n}"})
        store.append("human", "memo_written", {"tag": f"call_{n}", "text": "and a thought for no one"})
    told = payload(tool(empty, "get_state"))["changes_by_others"]
    assert [(c["target"], c["type"]) for c in told["changes"]] == [("call_2", "tag_created"), ("call_3", "tag_created")]
    assert (told["not_shown"], told["not_shown_mentions_you"]) == (6, 2)
    # The ones only counted are found where read_more says, marked the same way, and read whole with get_tags.
    before = int(told["read_more"].split("before=")[1].split(",")[0])
    back_to = int(told["read_more"].split("back to revision ")[1].split(" ")[0])
    rows = payload(tool(empty, "get_history", {"before": before, "limit": before - back_to}))["changes"]
    shown = {c["revision"] for c in told["changes"]}
    calling = [(row["target"], row["type"]) for row in rows if row.get("mentions_you") and row["revision"] > seen and row["revision"] not in shown]
    assert calling == [("call_1", "tag_created"), ("call_0", "tag_created")]  # newest first; the memos calling no one are not marked
    assert payload(tool(empty, "get_history", {"before": seen + 2, "limit": 1}))["changes"][0]["mentions_you"]  # also as a page's last row
    assert payload(tool(empty, "get_tags", {"tag": "call_0"}))["tags"][0]["memos"][0]["text"] == "@ai.main question 0"
    store.append("ai.main", "memo_written", {"tag": "call_0", "text": "@ai.main a note to myself"})
    assert not payload(tool(empty, "get_history", {"limit": 1}))["changes"][0].get("mentions_you")  # only others call you


def test_the_rest_of_what_others_changed_is_read_from_where_it_says(empty):
    reference_song(empty)
    store = empty["store"]
    seen = store.latest_revision()
    set_track(store, "human", "Pad", owner=MAIN_AGENT_ID)  # the person hands it to the main agent
    edits_in_the_studio(store)
    told = payload(tool(empty, "set_track", {"track": "Pad", "style": "slow swells"}))["changes_by_others"]  # its own change is in the history too
    store.append("human", "track_updated", {"track": "Bass", "mix": {"volume": 99}})  # the song goes on before the agent reads on
    before = int(told["read_more"].split("before=")[1].split(",")[0])
    assert f"back to revision {seen + 1} " in told["read_more"]
    rows = []
    for _ in range(5):  # page by page, as each page's read_more says
        page = payload(tool(empty, "get_history", {"before": before}))
        assert all(row["revision"] < before for row in page["changes"])
        rows += page["changes"]
        if rows[-1]["revision"] <= seen + 1:
            break
        before = int(page["read_more"].split("before=")[1].split(",")[0])
    shown = {c["revision"] for c in told["changes"]}
    hidden = [r["revision"] for r in rows if r["revision"] > seen and r["author"] == "human" and r["revision"] not in shown]
    assert seen + 1 in hidden and len(hidden) == told["not_shown"] == len(set(hidden))  # every one that was only counted, each once


def test_the_summary_says_a_track_owner_only_when_not_the_main_agent(empty):
    reference_song(empty)
    set_track(empty["store"], "human", "Bass", owner=MAIN_AGENT_ID)
    owners = {t["track"]: t.get("owner") for t in payload(tool(empty, "get_state"))["tracks"]}
    assert owners == {track: None if track == "Bass" else REFERENCE_OWNERS.get(track, SECOND_AGENT) for track, _, _ in REFERENCE_TRACKS}


def test_what_the_summary_leaves_out_is_read_one_level_down(empty):
    reference_song(empty)
    payload(tool(empty, "set_song_info", {"markers": [{"bar": 5, "text": "first verse"}]}))
    payload(tool(empty, "set_effects", {"reverb": {"type": "plate"}}))
    summary = payload(tool(empty, "get_state"))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert (song["copyright"], song["markers"], song["effects"]["reverb"]["type"]) == ("(c) 2026 The Band", [{"bar": 5, "text": "first verse"}], "plate")
    assert song["library"]["instrument"] == sorted(t["instrument"] for t in summary["tracks"])
    for row in summary["tracks"]:
        whole = payload(tool(empty, "get_state", {"detail": "track", "track": row["track"]}))
        assert {**whole, **row} == whole  # everything the summary says of a track, and more
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert lead["style"].startswith("singing melody") and lead["mix"]["pan"] == 20 and lead["bend_range"] == 2
    needs = error(tool(empty, "get_state", {"detail": "track"}))
    assert (needs["code"], needs["where"], needs["message"]) == ("BAD_ARGUMENT", "track", "detail='track' needs track")
    takes_no = error(tool(empty, "get_state", {"detail": "track", "track": "Lead", "section": "Verse"}))
    assert (takes_no["where"], takes_no["message"]) == ("section", "detail='track' takes no section")
    assert takes_no["hint"].endswith("detail='section', detail='notes', detail='clip'.")
    assert error(tool(empty, "get_state", {"detail": "track", "track": "Tuba"}))["code"] == "TRACK_MISSING"


def test_names_and_texts_of_any_length_are_kept_and_shown_whole(empty):
    long_title = "A Title Brought In From Another Program " * 40
    long_name = "Solo_" + "Cello" * 60
    payload(tool(empty, "set_song_info", {"title": long_title, "copyright": "(c) " + "x" * 5000}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "Introduction_" + "A" * 300, "bars": 2}], "occurrences": new_occurrences("Introduction_" + "A" * 300)}))
    payload(tool(empty, "create_track", {"track": long_name, "instrument": "Cello", "style": "slow " * 2000}))
    summary = payload(tool(empty, "get_state"))
    assert summary["title"] == long_title and summary["tracks"][0]["track"] == long_name
    assert summary["occurrences"][0]["section"] == "Introduction_" + "A" * 300
    assert len(payload(tool(empty, "get_state", {"detail": "song"}))["copyright"]) == 5004
    assert payload(tool(empty, "get_state", {"detail": "track", "track": long_name}))["style"] == "slow " * 2000

