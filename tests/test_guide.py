"""The composing guide is read through the MCP tool `get_guide`."""

from __future__ import annotations

import asyncio
import re

from mcp import Client

from bandroom.export import mix
from bandroom.mcp_tools import guide, guide_topics
from bandroom.server import INSTRUCTIONS, create_server

from .test_server import error, payload, song, tool  # noqa: F401


def test_overview_lists_every_topic(song):  # noqa: F811
    overview = payload(tool(song, "get_guide"))
    assert overview["topic"] == "index"
    assert overview["topics"] == guide_topics() == ["automation", "channel", "directions", "errors", "history", "instruments", "mix", "performance", "song_info", "tags", "tempo", "tools", "words"]
    for topic in overview["topics"]:
        assert f"`{topic}`" in overview["text"]


def test_each_topic_reads(song):  # noqa: F811
    for topic in guide_topics():
        page = payload(tool(song, "get_guide", {"topic": topic}))
        assert page["topic"] == topic and page["text"].startswith("# ")


def test_unknown_topic_lists_the_topics(song):  # noqa: F811
    err = error(tool(song, "get_guide", {"topic": "orchestration"}))
    assert err["code"] == "UNKNOWN_TOPIC" and "performance" in err["hint"]


def test_guide_needs_a_valid_token(song):  # noqa: F811
    assert error(tool(song, "get_guide", token=None))["code"] == "NO_TOKEN"


def test_server_instructions_name_only_real_tools_and_point_to_the_guide(song):  # noqa: F811
    async def names():
        async with Client(create_server(song["store"], song["ws"], song["token"])) as client:
            return {t.name for t in (await client.list_tools()).tools}

    mentioned = set(re.findall(r"`(\w+)`", INSTRUCTIONS)) - {"hint"}
    assert "get_guide" in mentioned and mentioned <= asyncio.run(names())


def test_the_guide_names_what_the_export_adds():
    text = guide("mix")["text"]
    for number in (mix.VOLUME, mix.PAN, mix.REVERB, mix.SUSTAIN):
        assert f"CC{number}" in text


def test_tools_page_lists_exactly_the_registered_tools(song):  # noqa: F811
    table = guide("tools")["text"].split("## The tools", 1)[1].split("\n## ", 1)[0]
    first_cells = re.findall(r"^\| ([^|]+) \|", table, flags=re.MULTILINE)
    listed = {name for cell in first_cells for name in re.findall(r"`(\w+)`", cell)}

    async def names():
        async with Client(create_server(song["store"], song["ws"], song["token"])) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert listed == asyncio.run(names())


def test_guide_pages_stay_readable_in_one_call():
    for topic in ["index", *guide_topics()]:
        assert len(guide(topic)["text"].encode("utf-8")) < 12_000
