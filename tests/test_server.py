"""The MCP server: the tools in-process, and the server the AI app starts in the folder the person opened."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from bandroom import host, server as mcp_server
from bandroom.core.events import EventStore
from bandroom.core.history import CHANGES_SHOWN, HISTORY_PAGE, MEMO_TEXT
from bandroom.core.project import create_project
from bandroom.core.tracks import set_track
from bandroom.errors import BandroomError
from bandroom.mcp_tools import _answer
from bandroom.server import create_server
from bandroom.workspace import MAIN_AGENT_ID, command

from .conftest import REFERENCE_OWNERS, REFERENCE_TRACKS, SECOND_AGENT, call, error, finished, multibyte, payload, reference_name, reference_song, registered_tools, tool


# --- tools ---------------------------------------------------------------


def test_join(song):
    data = payload(tool(song, "join"))
    assert (set(data), data["agent_id"], data["role"]) == ({"agent_id", "role", "song", "work", "project", "work_locked"}, MAIN_AGENT_ID, "main")
    assert data["work"]["id"] == song["store"].work.id and data["work"]["origin"] == {"kind": "new"}  # the work the song is of
    assert [(s["section"], s["bars"]) for s in data["song"]["sections"]] == [("A", 2), ("B", 1), ("A2", 2)]


def test_get_state_views(song):
    summary = payload(tool(song, "get_state"))
    assert [t["track"] for t in summary["tracks"]] == ["Piano", "Drums"]
    whole = payload(tool(song, "get_state", {"detail": "song"}))
    assert whole["library"]["instrument"] == sorted(t["instrument"] for t in song["store"].state["tracks"].values())

    section = payload(tool(song, "get_state", {"detail": "section", "section": "A2"}))
    assert (section["start_bar"], section["bars"]) == (4, 2) and "Piano" in section["clips"]

    notes = payload(tool(song, "get_state", {"detail": "notes", "section": "A", "track": "Piano"}))
    assert notes["notes"] == [["1:1:0", "C4", 960, 90]]

    err = error(tool(song, "get_state", {"detail": "notes", "section": "A"}))
    assert err["code"] == "BAD_ARGUMENT"


def test_export_midi(song):
    latest = payload(tool(song, "export_midi"))
    assert latest["path"] == str(song["ws"].exports_dir / "song.mid") and latest["notes"] == 3
    past = payload(tool(song, "export_midi", {"at_revision": 2}))
    assert past["path"].endswith("exports/at-000002/song.mid") and past["notes"] == 0
    assert error(tool(song, "export_midi", {"at_revision": 999}))["code"] == "BAD_REVISION"


def test_a_server_started_where_there_is_no_project_says_how_to_make_one_then_serves_the_one_made_there(tmp_path, monkeypatch):
    """The AI app starts Bandroom in the folder the person opened. Until a project is made there, every call says so,
    with the command that makes one with this installation; the first call after one is made there is made in it, by
    the same server, as the main agent."""
    folder = tmp_path / "song"
    folder.mkdir()
    monkeypatch.setattr(host, "cwd", lambda: str(folder))
    monkeypatch.setattr(host, "serve", lambda kind, settings: None)
    monkeypatch.setattr(mcp_server, "_served", None)
    mcp_server.start()
    served = lambda name: json.loads(finished(mcp_server.call(name, "{}"))[0])  # noqa: E731
    for name in ("join", "get_guide"):
        refused = error(served(name))
        assert (refused["code"], refused["where"]) == ("NOT_A_PROJECT", str(folder.resolve())) and command("init") in refused["hint"]
    assert list(folder.iterdir()) == []  # nothing made there by the server
    finished(create_project(folder))
    joined = payload(served("join"))
    assert (joined["agent_id"], joined["role"]) == (MAIN_AGENT_ID, "main")


def test_a_server_waiting_in_a_folder_never_serves_a_project_another_folder_put_at_its_path(tmp_path, monkeypatch):
    """The folder the server was started in is moved aside and a song's folder put at its path: that song is not read,
    listed or told anything, not even once a project is made in the folder the server was started in."""
    folder = tmp_path / "song"
    folder.mkdir()
    monkeypatch.setattr(host, "cwd", lambda: str(folder))
    monkeypatch.setattr(host, "serve", lambda kind, settings: None)
    monkeypatch.setattr(mcp_server, "_served", None)
    mcp_server.start()
    served = lambda name: json.loads(finished(mcp_server.call(name, "{}"))[0])  # noqa: E731
    folder.rename(tmp_path / "moved")
    other = finished(create_project(folder)).workspace  # another song's project, at the path the server was started at
    mcp_server.tools()
    for name in ("join", "get_state"):
        assert error(served(name))["code"] == "PROJECT_REPLACED"
    assert list(Path(str(other.cache_dir)).iterdir()) == []  # nothing of what it was told is kept there
    finished(create_project(tmp_path / "moved"))  # the folder it was started in, now at another path
    assert error(served("join"))["code"] == "PROJECT_REPLACED"


# The stdio process, and which folder it serves from its working directory, are the Node host's:
# test/boundaries.test.mjs.


def test_connections_and_named_reads_keep_independent_targets_and_news(song):
    ws = song["ws"]
    one = create_server(song["store"], ws)
    other = create_server(EventStore.open(ws), ws)
    first = payload(call(one, "get_state"))
    assert first["file"] == "song.bandroom" and first["project"] == ws.root.name and not first["work_locked"]
    second = {"file": "Next.bandroom"}
    assert payload(call(one, "copy_work", second))["target"] == first["file"]
    assert payload(call(other, "join", second))["work"]["file"] == second["file"]
    assert error(call(other, "get_state"))["code"] == "WORK_AMBIGUOUS"
    payload(call(other, "open_work", second))
    payload(call(other, "join"))
    payload(call(other, "set_song_info", {"title": "A reference"}))
    a = EventStore.open(ws, file=first["file"])
    b = EventStore.open(ws, file=second["file"])
    a.append("human", "track_updated", {"track": "Piano", "style": "dry"})
    b.append("human", "track_updated", {"track": "Piano", "style": "light"})
    assert error(call(one, "get_tags", {"file": "absent.bandroom"}))["code"] == "NO_WORK"
    assert payload(call(one, "get_state", second))["changes_by_others"]["file"] == second["file"]
    for name, args in (("join", {}), ("get_tags", {}), ("get_selection", {}), ("get_history", {}), ("get_save_points", {}),
                       ("get_state", {"detail": "clip", "track": "Piano", "section": "A"})):
        assert payload(call(one, name, {**second, **args}))["file"] == second["file"]
    news = payload(call(one, "set_song_info", {"title": "Edited"}))["changes_by_others"]
    assert news["file"] == first["file"] and news["changes"][0]["type"] == "track_updated"
    assert a.state["song"]["title"] == "Edited" and b.state["song"]["title"] == "A reference"
    assert payload(call(other, "get_state"))["title"] == "A reference"


def test_first_queued_edits_stay_on_the_sole_work(song):
    ws = song["ws"]
    for first in ("join", "set_song_info"):
        client = create_server(EventStore.open(ws), ws)
        queued = client.calls.context()
        edit = {"title": first}
        payload(finished(client.call_tool(first, {} if first == "join" else {"bpm": 91}, queued)))
        payload(finished(client.call_tool("set_song_info", edit, queued)))
        assert song["store"].state["song"]["title"] == first
    # The initial queue may follow the first binding only while the same physical work is there.
    root = Path(str(ws.works_dir))
    source = root / "song.bandroom"
    before = source.rename(root / "aside").read_bytes()
    source.write_bytes(before)
    assert error(finished(client.call_tool("set_song_info", {"title": "Lost"}, queued)))["code"] == "WORK_REPLACED"
    assert source.read_bytes() == before


def test_only_a_fresh_target_read_allows_edits_after_switch_and_replacement(song):
    ws = song["ws"]
    client = create_server(song["store"], ws)
    first = payload(call(client, "join"))["work"]
    second = {"file": "Next.bandroom"}
    payload(call(client, "copy_work", second))
    opened = payload(call(client, "open_work", second))
    assert "without" in opened["hint"] and "file" in opened["hint"]
    selected = opened["work"]
    target = EventStore.open(ws, file=second["file"])
    before = target.state
    edit = {"title": "Decided before"}
    for name, args in (("join", second), ("get_state", second), ("join", {"file": first["file"]}), ("get_state", {"file": first["file"]}), ("get_tags", {}),
                       ("get_selection", {}), ("get_history", {}), ("get_works", {}), ("get_save_points", {})):
        payload(call(client, name, args))
        blocked = error(call(client, "set_song_info", edit))
        assert blocked["code"] == "WORK_REPLACED" and blocked["hint"] == opened["hint"], name
    pending = client.calls.context()
    assert payload(call(client, "get_state"))["work"] == selected["id"]
    for queued in ("", pending, first["id"]):
        assert error(finished(client.call_tool("set_song_info", edit, queued)))["code"] == "WORK_REPLACED"
    assert target.state == before
    root = Path(str(ws.works_dir))
    (root / second["file"]).rename(root / "aside")
    (root / second["file"]).write_bytes((root / "aside").read_bytes())
    for name, args in (("set_song_info", edit), ("save_point", {"name": "Lost"}), ("copy_work", {"file": "lost.bandroom"})):
        assert error(call(client, name, args))["code"] == "WORK_REPLACED"
    assert payload(call(client, "get_works"))["target_changed"] and target.state == before
    payload(call(client, "open_work", second))
    assert payload(call(client, "join"))["work"]["id"] != selected["id"]
    payload(call(client, "set_song_info", edit))
    assert target.state["song"]["title"] == edit["title"]


@pytest.mark.parametrize(
    ("tool_name", "args", "where", "takes"),
    [
        ("get_state", {"detail": "bogus"}, "detail", "one of: summary, song, track, section, notes, clip"),
        ("get_state", {"detail": "section", "section": 5}, "section", "text, or leave it out"),
        # left out under the default kind: an instrument track needs one (a vocal track takes none: kind='vocal')
        ("create_track", {"track": "Lead"}, "instrument", "An instrument track needs its instrument"),
        ("set_track", {"track": "Piano", "mix": "loud"}, "mix", "an object, or leave it out"),
        # a value is taken as it is, as the studio and the write rules take it
        ("create_track", {"track": "Lead", "instrument": True}, "instrument", "a whole number or text or an object"),
        ("create_track", {"track": "Lead", "instrument": 73.0}, "instrument", "a whole number"),
        ("create_track", {"track": "Lead", "instrument": ["Flute"]}, "instrument", "a whole number or text or an object"),
        ("set_track", {"track": "Piano", "bend_range": "12"}, "bend_range", "a number, or leave it out"),
        ("create_tag", {"text": "x", "from_bar": True}, "from_bar", "a whole number, or leave it out"),
        ("set_structure", {"order": "A"}, "order", "a list of text, or leave it out"),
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
    server = create_server(song["store"], song["ws"])
    server.admission = mcp_tools.Admission(clock=lambda: now[0])
    monkeypatch.setattr(listening, "common_audio", lambda *args: pytest.fail("made for a refused call"))
    store, seen = song["store"], Path(str(song["ws"].cache_dir / "seen.json"))
    taken = [call(server, "join")]
    for volume in range(1, (mcp_tools.ADMITTED - 1) // 2 + 1):
        taken.append(call(server, "set_track", {"track": "Piano", "mix": {"volume": volume}}))
        taken.append(call(server, "get_state", {"detail": "track", "track": "Piano"}))
    taken.append(call(server, "get_history", {"limit": 1}))
    assert len(taken) == mcp_tools.ADMITTED and not [answer for answer in taken if answer["isError"]]
    store.append("human", "track_updated", {"track": "Drums", "mix": {"volume": 30}})  # the person, meanwhile
    revision, told = store.latest_revision(), seen.read_bytes()
    refused = [call(server, "set_track", {"track": "Piano", "mix": {"volume": 100}}), call(server, "listen", {"bars": "1"})]
    assert store.latest_revision() == revision and seen.read_bytes() == told
    now[0] += 1 / mcp_tools.REFILL  # the time one call takes back
    news = call(server, "get_state")
    unknown = call(server, "no_such_tool")
    again = call(server, "join")
    for answer in refused:
        assert [c["type"] for c in answer["content"]] == ["text"]  # no audio, and the usual error and nothing else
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
    taken = Path(str(song["ws"].exports_dir / "song.mid"))
    taken.mkdir()
    refused = error(tool(song, "export_midi"))
    assert refused["code"] == "EXPORT_FAILED" and refused["where"] == str(song["ws"].exports_dir / "song.mid")
    assert taken.is_dir()


def test_an_argument_means_what_its_declared_type_takes(song):
    """A value is read by one reading, as the tool's declared type takes it, for the check and the call alike (the same
    reader for both, not one shared read): text is text where
    an argument takes text, the text "null" is not a null, and text holding a list is a list only where the argument
    takes a list and no text."""
    refused = error(tool(song, "get_history", {"before": "null"}))  # not a page without a bound
    assert (refused["code"], refused["where"]) == ("BAD_ARGUMENT", "before")
    payload(tool(song, "set_song_info", {"title": "[1]"}))
    assert payload(tool(song, "get_state"))["title"] == "[1]"
    payload(tool(song, "create_tag", {"tag": "word", "text": "null", "from_bar": 1}))
    made, = payload(tool(song, "get_tags"))["tags"]
    assert made["memos"][0]["text"] == "null" and made["location"]["bars"] == "1"
    ordered = payload(tool(song, "set_structure", {"order": '["B", "A"]'}))
    assert [row["section"] for row in ordered["sections"]] == ["B", "A"]
    latest = payload(tool(song, "get_history", {"before": None}))  # a JSON null keeps its meaning: the latest changes
    assert latest["changes"][0]["revision"] == song["store"].latest_revision()


def own_bytes(answer) -> int:
    """The size of an answer without what others changed, which rides on every answer and is bounded instead by how
    many changes it shows (``CHANGES_SHOWN``): the text an agent would read, less that part."""
    body = payload(answer)
    body.pop("changes_by_others", None)
    return len(_answer(body)["content"][0]["text"].encode())


def test_the_summary_and_the_history_fit_in_2_kb_on_the_reference_song(empty):
    """Sizes are of the text an agent reads, the only form these reads take, on the reference song with its names in
    multibyte letters. The summary leaves out what is one level down and says where; the history gives one page and says how to
    read the rest."""
    reference_song(empty, in_multibyte=True)
    summary = tool(empty, "get_state")
    assert [c["type"] for c in summary["content"]] == ["text"] and set(summary) == {"content", "isError"}  # given once, as text
    assert len(summary["content"][0]["text"].encode()) <= 2048
    assert all(f"'{level}'" in payload(summary)["read_more"] for level in ("song", "track", "section"))
    assert all("outputSchema" not in t for t in registered_tools(empty))
    history = tool(empty, "get_history")
    assert len(history["content"][0]["text"].encode()) <= 2048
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
    assert len(told["content"][0]["text"].encode()) <= 2048 and len(payload(told)["changes_by_others"]["changes"]) == CHANGES_SHOWN
    for volume in (70, 71, 72):  # and again before the history is read
        empty["store"].append("human", "track_updated", {"track": reference_name("Bass", True), "mix": {"volume": volume}})
    empty["store"].append("human", "tag_created", {"tag": f"{MULTIBYTE_TAG}_2", "location": None, "text": f"@ai.main {LONG_MEMO}"})
    told = tool(empty, "get_history")
    assert len(told["content"][0]["text"].encode()) <= 2048 and len(payload(told)["changes_by_others"]["changes"]) == CHANGES_SHOWN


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
        store.append("human", "tag_created", {"tag": f"{tag}_{n}", "location": {"from_bar": 13, "to_bar": 20}, "text": f"@ai.main {LONG_MEMO}"})


def the_largest_summary(empty):
    """A large default answer as the person and agents would make it: the summary of the reference song in
    multibyte letters (its track and section names too, every track saying its owner), with memos in multibyte letters on tag names in
    multibyte letters, most of them not shown, each renamed and deleted since, after a thousand changes. Names have no byte bound
    (a title has no length limit at all), so this is measured on names as long as a person gives them."""
    reference_song(empty, in_multibyte=True)
    store = empty["store"]
    last = payload(tool(empty, "get_state"))["sections"][-1]["section"]
    payload(tool(empty, "set_structure", {"sections": [{"name": last,
        "tempo_map": [{"bar": 1, "bpm": 96}, {"bar": 3, "bpm": 70, "ramp": True}], "key_changes": [{"bar": 1, "key": "Bb"}]}]}))
    for i in range(1000):  # a long session, so revisions take four digits
        store.append("human", "track_updated", {"track": reference_name("Bass", True), "mix": {"volume": i % 100}})
    for part in ("verse1", "verse2", "harmony", "tenor", "bass", "bridge"):  # vocal tracks with their words and voices, each a track of the summary
        vocal = f"{multibyte('**')}_{part}"
        store.append("ai.main", "track_created", {"track": vocal, "kind": "vocal", "voice": f"choir/{part}"})
        store.append("ai.main", "lyrics_written", {"track": vocal, "text": LONG_MEMO})
        set_track(store, "human", vocal, owner=SECOND_AGENT)  # handed over as every other track is
    payload(tool(empty, "get_state"))
    edits_in_the_studio(store, memos=12, tag=MULTIBYTE_TAG, in_multibyte=True)
    for n in range(12):  # each memo row at its largest: renamed since (in multibyte letters) and deleted since
        store.append("human", "tag_updated", {"tag": f"{MULTIBYTE_TAG}_{n}", "new_name": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
        store.append("human", "tag_deleted", {"tag": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
    return tool(empty, "get_state")


def test_the_largest_summary_fits_in_2_kb_and_tells_a_few_changes_by_where_they_are(empty):
    """The summary keeps within 2 KB; what others changed rides on it, a few changes, each memo told by its tag, never
    its text."""
    answer = the_largest_summary(empty)
    assert own_bytes(answer) <= 2048
    summary = payload(answer)
    assert [set(a) for a in summary["agents"]] == [{"agent_id", "role"}] * 2 and all("owner" in t for t in summary["tracks"])
    assert [t.get("kind") for t in summary["tracks"]].count("vocal") == 6 and "'lyrics'" in summary["read_more"]
    told = summary["changes_by_others"]
    assert len(told["changes"]) == CHANGES_SHOWN
    assert all(c["tag"].endswith(RENAMED) and c["deleted"] for c in told["changes"])  # the news says where they are now
    assert all(set(c) == {"revision", "author", "type", "target", "tag", "deleted", "mentions_you"} for c in told["changes"])  # no text
    assert (told["not_shown"], told["not_shown_mentions_you"]) == (16 + 1 + 12 + 24 - CHANGES_SHOWN, 12 - CHANGES_SHOWN)
    assert MEMO_TEXT in told["read_more"]


def test_a_page_of_history_stays_within_2_kb(empty):
    """Its largest rows: memos in multibyte letters by a second agent calling this one, on tag names in multibyte letters, each renamed and
    deleted since, after a thousand changes; read first, so the news of those changes rides on it. Measured on names as
    long as a person gives them, as the news is."""
    reference_song(empty, in_multibyte=True)
    store = empty["store"]
    for i in range(1000):
        store.append("human", "track_updated", {"track": reference_name("Bass", True), "mix": {"volume": i % 100}})
    first = store.latest_revision() + 1
    for n in range(HISTORY_PAGE):
        store.append("ai.second", "tag_created", {"tag": f"{MULTIBYTE_TAG}_{n}", "location": None, "text": f"@ai.main {LONG_MEMO}"})
    for n in range(HISTORY_PAGE):
        store.append("ai.second", "tag_updated", {"tag": f"{MULTIBYTE_TAG}_{n}", "new_name": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
        store.append("ai.second", "tag_deleted", {"tag": f"{MULTIBYTE_TAG}_{n}{RENAMED}"})
    page = tool(empty, "get_history", {"before": first + HISTORY_PAGE})  # the page of those memos
    assert own_bytes(page) <= 2048 and len(payload(page)["changes_by_others"]["changes"]) == CHANGES_SHOWN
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
    store.append("human", "tag_created", {"tag": "Lead_air", "location": {"from_bar": 13, "to_bar": 20}, "text": "@ai.main rewrite the chorus melody"})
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
    payload(tool(empty, "set_song_info", {"markers": [{"section": "Verse", "bar": 3, "text": "first verse"}]}))
    payload(tool(empty, "set_effects", {"reverb": {"type": "plate"}}))
    summary = payload(tool(empty, "get_state"))
    song = payload(tool(empty, "get_state", {"detail": "song"}))
    assert (song["copyright"], song["markers"], song["effects"]["reverb"]["type"]) == ("(c) 2026 The Band", [{"section": "Verse", "bar": 3, "text": "first verse"}], "plate")
    assert song["library"]["instrument"] == sorted(t["instrument"] for t in summary["tracks"])
    for row in summary["tracks"]:
        whole = payload(tool(empty, "get_state", {"detail": "track", "track": row["track"]}))
        assert {**whole, **row} == whole  # everything the summary says of a track, and more
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert lead["style"].startswith("singing melody") and lead["mix"]["pan"] == 20 and "bend_range" not in lead  # it sets none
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
    payload(tool(empty, "set_structure", {"sections": [{"name": "Introduction_" + "A" * 300, "bars": 2}], "order": ["Introduction_" + "A" * 300]}))
    payload(tool(empty, "create_track", {"track": long_name, "instrument": "Cello", "style": "slow " * 2000}))
    summary = payload(tool(empty, "get_state"))
    assert summary["title"] == long_title and summary["tracks"][0]["track"] == long_name
    assert summary["sections"][0]["section"] == "Introduction_" + "A" * 300
    assert len(payload(tool(empty, "get_state", {"detail": "song"}))["copyright"]) == 5004
    assert payload(tool(empty, "get_state", {"detail": "track", "track": long_name}))["style"] == "slow " * 2000

