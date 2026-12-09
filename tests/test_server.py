"""The MCP server: the tools in-process, and the stdio process configured in .mcp.json."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from bandroom.errors import BandroomError
from bandroom.server import resolve_workspace
from bandroom.workspace import MAIN_AGENT_ID, read_json

from .conftest import call, error, payload, registered_tools, tool


def mcp_json_params(ws, *, cwd) -> StdioServerParameters:
    """Read the command, arguments and environment from the project's .mcp.json."""
    entry = read_json(ws.mcp_json)["mcpServers"]["bandroom"]
    assert entry["type"] == "stdio"
    return StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"], cwd=cwd)


# --- tools ---------------------------------------------------------------


def test_join(song):
    data = payload(tool(song, "join"))
    assert data["agent_id"] == MAIN_AGENT_ID and data["role"] == "main"
    assert data["song"]["form"] == "A2 B1 A2"


def test_get_state_views(song):
    summary = payload(tool(song, "get_state"))
    assert [t["track"] for t in summary["tracks"]] == ["Piano", "Drums"]
    assert summary["library"]["instrument"] == sorted(t["instrument"] for t in song["store"].state["tracks"].values())
    assert len(json.dumps(summary)) < 2048

    section = payload(tool(song, "get_state", {"detail": "section", "section": "A"}))
    assert section["start_bars"] == [1, 4] and "Piano" in section["clips"]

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
        ("get_state", {"detail": "bogus"}, "detail", "one of: summary, section, notes, clip"),
        ("get_state", {"detail": "section", "section": 5}, "section", "text, or leave it out"),
        ("create_track", {"track": "Lead"}, "instrument", "is required and takes a whole number or text or an object"),
        ("set_track", {"track": "Piano", "mix": "loud"}, "mix", "an object, or leave it out"),
        # a value is taken as it is, as the studio and the write rules take it
        ("create_track", {"track": "Lead", "instrument": True}, "instrument", "a whole number or text or an object"),
        ("create_track", {"track": "Lead", "instrument": 73.0}, "instrument", "a whole number"),
        ("create_track", {"track": "Lead", "instrument": ["Flute"]}, "instrument", "a whole number or text or an object"),
        ("set_track", {"track": "Piano", "bend_range": "12"}, "bend_range", "a whole number, or leave it out"),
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
    from bandroom.core import views

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(views, "summary", broken)
    refused = error(tool(song, "get_state"))
    assert refused["code"] == "INTERNAL_ERROR" and "doctor" in refused["hint"] and "boom" not in refused["message"]


def test_export_midi_says_when_the_file_cannot_be_written(song):
    song["ws"].common_mid.unlink()
    song["ws"].common_mid.mkdir()
    refused = error(tool(song, "export_midi"))
    assert refused["code"] == "EXPORT_FAILED" and refused["where"] == str(song["ws"].common_mid)


def test_an_sdk_that_reads_arguments_some_other_way_stops_the_server_at_start(empty, monkeypatch):
    """The strict check of argument values leans on how the MCP SDK reads them; if that changes, the server must not
    start and then answer every call with a raw error."""
    from bandroom.server import create_server

    how = type(create_server(empty["store"], empty["ws"], empty["token"])._tool_manager.get_tool("join").fn_metadata)
    monkeypatch.delattr(how, "pre_parse_json")
    with pytest.raises(AttributeError, match="pre_parse_json"):
        create_server(empty["store"], empty["ws"], empty["token"])
