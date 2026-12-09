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

from bandroom.core.events import EventStore
from bandroom.errors import BandroomError
from bandroom.server import create_server, resolve_workspace
from bandroom.workspace import MAIN_AGENT_ID, load_config, read_json

from .conftest import build_song

MAIN = object()  # "use the project's main token"


@pytest.fixture
def song(project):
    ws = project.workspace
    store = EventStore.open(ws.db_path)
    build_song(store)
    token = load_config(ws)["agents"][MAIN_AGENT_ID]["token"]
    yield {"ws": ws, "store": store, "token": token}
    store.close()


def call(target, tool: str, args: dict | None = None):
    async def run():
        async with Client(target) as client:
            return await client.call_tool(tool, args or {})

    return asyncio.run(run())


def tool(song, name: str, args: dict | None = None, *, token=MAIN):
    server = create_server(song["store"], song["ws"], song["token"] if token is MAIN else token)
    return call(server, name, args)


def payload(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def error(result):
    assert result.is_error
    return json.loads(result.content[0].text)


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
    assert summary["library"]["instrument"] == ["drums.kit@1", "keys.piano@1"]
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
    assert names == sorted([
        "create_tag", "create_track", "delete_memo", "delete_tag", "delete_track", "export_midi", "get_guide", "get_history", "get_selection",
        "get_sounds", "get_state", "get_tags", "join", "restore_memo", "restore_tag", "revert", "set_effects", "set_song_info", "set_structure", "set_tag",
        "set_tempo", "set_track", "write_clips", "write_memo",
    ])  # fmt: skip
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
    ("tool_name", "args", "where"),
    [
        ("get_state", {"detail": "bogus"}, "detail"),
        ("get_state", {"detail": "section", "section": 5}, "section"),
        ("create_track", {"track": "Piano"}, "instrument"),
        ("set_track", {"track": "Piano", "mix": "loud"}, "mix"),
    ],
)
def test_an_argument_of_the_wrong_type_is_an_error_like_any_other(song, tool_name, args, where):
    refused = error(tool(song, tool_name, args))
    assert refused["code"] == "BAD_ARGUMENT" and refused["where"] == where and refused["hint"]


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


def test_every_tool_is_in_the_readme(song):
    from pathlib import Path

    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    names = asyncio.run(create_server(song["store"], song["ws"], song["token"]).list_tools())
    assert [t.name for t in names if f"`{t.name}`" not in readme] == []
