"""The guide must cover what the tools can do: when a feature is added, its words must reach the guide.

An AI client only knows what the tool descriptions and the guide tell it.
"""

from __future__ import annotations

import asyncio
import re

import pytest
from mcp import Client

from bandroom.core.rules import MIX_KEYS, MODE_MESSAGES, TUNING_SETTINGS
from bandroom.dsl.automation import CONTROLLER_NAMES, SHAPES
from bandroom.export.effects import CHORUS_SETTINGS, CHORUS_TYPES, REVERB_SETTINGS, REVERB_TYPES
from bandroom.mcp_tools import guide, guide_topics
from bandroom.server import create_server

from .test_server import song  # noqa: F401

# Errors an AI meets while composing. Each must be named in the guide with what to do about it.
COMPOSING_ERRORS = (
    "NOT_MAIN", "NOT_OWNER", "NO_STRUCTURE", "TRACK_MISSING", "TRACK_EXISTS", "SECTION_MISSING", "STRUCTURE_CONFLICT",
    "COMPILE_ERROR", "BAD_POSITION", "BAD_DURATION", "BAD_PITCH", "BAD_INSTRUMENT", "BAD_MIX", "BAD_BEND_RANGE",
    "BEND_TOO_WIDE", "BAD_TUNING", "BAD_MODE_MESSAGE", "BAD_EFFECT", "BAD_TEMPO", "NO_CHANGE", "TOO_MANY_TRACKS",
    "BAD_CHORDS", "TIME_SIG_CONFLICT", "BAD_TIME_SIG", "BAD_KEY", "BAD_TRACK", "BAD_PAYLOAD", "BAD_ARGUMENT", "BAD_REVISION", "NOTHING_TO_UNDO", "UNKNOWN_TOPIC", "UNSUPPORTED_CLIP_KIND",
    "NESTED_NOTES", "BAD_SECTION", "EXPORT_FAILED", "UNKNOWN_ARGUMENT", "INTERNAL_ERROR",
    "TAG_MISSING", "TAG_EXISTS", "TAG_DELETED", "BAD_TAG", "MEMO_MISSING", "MEMO_DELETED", "BAD_MEMO", "NOT_AUTHOR", "BAD_LOCATION",
)  # fmt: skip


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
        ("tag fields", ["tag", "location", "memos", "memo", "text", "author", "status", "deleted", "mentions", "missing", "missing_tracks", "labels", "first_line", "mentions_you"]),
        ("selection fields", ["tracks", "bars", "labels", "sections", "occurrence", "bars_in_section", "whole_section", "song_changed_since", "warning"]),
        ("write responses", ["written", "range", "lyrics", "automation", "export_warning", "changes_by_others"]),
        ("errors met while composing", list(COMPOSING_ERRORS)),
    ],
)
def test_the_guide_names(what: str, terms: list[str]) -> None:
    text = guide_code()
    missing = [term for term in terms if not named(term, text)]
    assert not missing, f"the guide never mentions these {what}: {missing}"
