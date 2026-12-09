"""The guide must cover what the tools can do: when a feature is added, its words must reach the guide.

An AI client only knows what the tool descriptions and the guide tell it.
"""

from __future__ import annotations

import ast
import asyncio
import re
from pathlib import Path

import pytest
from mcp import Client

import bandroom

from bandroom.core.rules import MIX_KEYS, MODE_MESSAGES, TUNING_SETTINGS
from bandroom.core.state import EVENT_TYPES
from bandroom.dsl.automation import CONTROLLER_NAMES, SHAPES
from bandroom.export.effects import CHORUS_SETTINGS, CHORUS_TYPES, REVERB_SETTINGS, REVERB_TYPES
from bandroom.mcp_tools import guide, guide_topics
from bandroom.server import create_server

from .test_server import song  # noqa: F401

# Errors that no tool call can return: the studio, the command line, setup, and what only the person or Bandroom
# itself does. Every other code Bandroom raises must be named in the guide with what to do about it.
NOT_MET_BY_TOOLS = {
    "BAD_JSON", "BAD_REQUEST", "BAD_SELECTION", "FORBIDDEN_ORIGIN", "NOT_AVAILABLE", "NOT_FOUND", "PORT_IN_USE", "TOO_LARGE",
    "TOO_MANY_SOUNDS", "NOTHING_TO_REDO", "FORBIDDEN", "MAIN_EXISTS", "MAIN_REQUIRED", "NO_MAIN", "UNKNOWN_AGENT",
    "BAD_MCP_JSON", "NON_ASCII_PATH", "NOT_A_PROJECT", "NO_PYTHON", "OUTSIDE_PROJECT", "PROJECT_EXISTS",
    "SOUNDFONT_DOWNLOAD", "SOUNDFONT_MISMATCH", "BAD_MIDI",
    "BAD_ITEM_ID", "BAD_KIND", "LIBRARY_KIND", "LIBRARY_MISSING", "NO_HISTORY", "NO_PROJECT", "UNKNOWN_EVENT",
}  # fmt: skip

CODE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z]{4,}")


def raised_codes() -> set[str]:
    """Every error code written in Bandroom's source where an error is made: BandroomError(code, ...),
    _require(cond, code, ...) and code=... arguments."""
    codes = set()
    for path in Path(bandroom.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            places = node.args[:1] if name == "BandroomError" else node.args[1:2] if name == "_require" else []
            places += [k.value for k in node.keywords if k.arg == "code"]
            for place in places:
                codes |= {n.value for n in ast.walk(place) if isinstance(n, ast.Constant) and isinstance(n.value, str) and CODE.fullmatch(n.value)}
    return codes


def whole_guide() -> str:
    return "\n".join(guide(topic)["text"] for topic in ["index", *guide_topics()])


def guide_code() -> str:
    """Only what the guide writes as code: `inline` spans and fenced examples.

    Field and setting names are ordinary words too ("position", "section", "time"),
    so finding them anywhere in the prose would prove nothing.
    """
    text = whole_guide()
    fenced = re.findall(r"```.*?```", text, flags=re.DOTALL)
    inline = re.findall(r"`[^`\n]+`", re.sub(r"```.*?```", "", text, flags=re.DOTALL))
    return "\n".join([*fenced, *inline])


def named(term: str, text: str) -> bool:
    return bool(re.search(r"(?<![A-Za-z_])" + re.escape(term) + r"(?![A-Za-z_])", text))


def registered_tools(song):  # noqa: F811
    async def run():
        async with Client(create_server(song["store"], song["ws"], song["token"])) as client:
            return (await client.list_tools()).tools

    return asyncio.run(run())


def test_every_tool_parameter_is_explained(song) -> None:  # noqa: F811
    text = guide_code()
    for tool in registered_tools(song):
        for parameter in tool.input_schema.get("properties") or {}:
            assert named(parameter, tool.description or ""), f"{tool.name}: its description does not mention '{parameter}'"
            if tool.name != "get_guide":
                assert named(parameter, text), f"the guide never mentions {tool.name}'s '{parameter}'"


@pytest.mark.parametrize(
    ("what", "terms"),
    [
        ("note and clip fields", ["position", "pitch", "duration", "velocity", "release_velocity", "lyric", "section", "kind", "notes", "controllers", "bend", "pressure", "key_pressure", "parameters", "nrpn", "points", "shape", "controller"]),
        ("curve shapes", list(SHAPES)),
        ("controller names", list(CONTROLLER_NAMES)),
        ("reverb types and settings", [*REVERB_TYPES, *REVERB_SETTINGS]),
        ("chorus types and settings", [*CHORUS_TYPES, *CHORUS_SETTINGS]),
        ("track settings", [*MIX_KEYS, "bend_range", "own_mix", *TUNING_SETTINGS, "mode_messages", "channels", "bank_lsb"]),
        ("mode messages", list(MODE_MESSAGES)),
        ("an instrument by its numbers", ["program", "bank", "bank_lsb", "drums"]),
        ("tempo fields", ["bar", "beat", "bpm", "ramp", "tempo_map", "seconds"]),
        ("get_state views", ["summary", "section", "notes", "clip"]),
        ("tag fields", ["tag", "location", "memos", "memo", "text", "author", "status", "deleted", "mentions", "missing", "missing_tracks", "labels", "first_line", "mentions_you", "created_at_revision"]),
        ("selection fields", ["tracks", "bars", "labels", "sections", "occurrence", "bars_in_section", "whole_section", "song_changed_since", "warning"]),
        ("write responses", ["written", "range", "lyrics", "automation", "export_warning", "changes_by_others"]),
        ("errors a tool can return", sorted(raised_codes() - NOT_MET_BY_TOOLS)),
        ("change types", list(EVENT_TYPES)),
    ],
)
def test_the_guide_names(what: str, terms: list[str]) -> None:
    text = guide_code()
    missing = [term for term in terms if not named(term, text)]
    assert not missing, f"the guide never mentions these {what}: {missing}"


def test_every_error_code_is_either_in_the_guide_or_not_met_by_tools() -> None:
    """A new error code must be explained in the guide or listed as one no tool returns; neither list may name a code Bandroom no longer raises."""
    raised = raised_codes()
    assert NOT_MET_BY_TOOLS <= raised, f"not raised any more: {sorted(NOT_MET_BY_TOOLS - raised)}"
    in_guide = {code for code in re.findall(r"`([A-Z][A-Z0-9_]+)`", whole_guide()) if "_" in code or len(code) >= 4}
    assert in_guide <= raised, f"the guide names codes Bandroom does not raise: {sorted(in_guide - raised)}"
