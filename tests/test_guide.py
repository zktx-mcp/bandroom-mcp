"""The composing guide is read through the MCP tool `get_guide`."""

from __future__ import annotations

import ast
import re
import unicodedata
from pathlib import Path

import bandroom
from bandroom.core.project import guide_text
from bandroom.export import mix
from bandroom.export.system_exclusive import PART_SETTINGS
from bandroom.mcp_tools import guide, guide_topics
from bandroom.server import INSTRUCTIONS

from .conftest import error, payload, registered_tools, tool


def test_overview_lists_every_topic(song):
    overview = payload(tool(song, "get_guide"))
    assert overview["topic"] == "index"
    assert overview["topics"] == guide_topics()
    for topic in overview["topics"]:
        assert f"`{topic}`" in overview["text"]


def test_each_topic_reads(song):
    for topic in guide_topics():
        page = payload(tool(song, "get_guide", {"topic": topic}))
        assert page["topic"] == topic and page["text"].startswith("# ")


def test_unknown_topic_lists_the_topics(song):
    err = error(tool(song, "get_guide", {"topic": "orchestration"}))
    assert err["code"] == "UNKNOWN_TOPIC" and "performance" in err["hint"]


def test_guide_needs_a_valid_token(song):
    assert error(tool(song, "get_guide", token=None))["code"] == "NO_TOKEN"


def test_server_instructions_point_to_the_guide():
    assert "`get_guide`" in INSTRUCTIONS


def code_words() -> set[str]:
    """Every string Bandroom's code writes: field names, setting values, event types and the rest."""
    return {
        node.value
        for path in Path(bandroom.__file__).parent.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def test_every_text_an_ai_reads_names_only_what_there_is(song):
    """A name written as code (`set_track`, `set_track(track, ...)`, `export_warning`) is a tool, an argument, a guide
    topic, a JSON literal, or a word Bandroom's code uses. A tool that is renamed or removed leaves its old name unknown
    wherever it is still written, as long as no tool name is also a word of the code: that is checked first, and the
    one exception is mido's message name `set_tempo`."""
    tools = registered_tools(song)
    assert {t.name for t in tools} & code_words() == {"set_tempo"}
    known = {t.name for t in tools} | {a for t in tools for a in t.input_schema.get("properties") or {}}
    known |= {"index", *guide_topics(), "true", "false", "null"} | code_words() | set(PART_SETTINGS)  # GS part settings: some names are composed
    texts = {
        "the server instructions": INSTRUCTIONS,
        "AGENTS.md": guide_text(),
        "README.md": (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8"),
        **{f"the guide's {topic}": guide(topic)["text"] for topic in ["index", *guide_topics()]},
        **{f"{t.name}'s description": t.description or "" for t in tools},
    }
    unknown = sorted(
        (where, name)
        for where, text in texts.items()
        for span in re.findall(r"`([^`\n]+)`", text)
        for name in re.findall(r"^([a-z][a-z0-9_]*)(?:\(.*\))?$", span)
        if name not in known
    )
    assert unknown == []


def test_the_guide_names_what_the_export_adds():
    text = guide("mix")["text"]
    for number in (mix.VOLUME, mix.PAN, mix.REVERB, mix.SUSTAIN):
        assert f"CC{number}" in text


def test_the_readme_lists_every_tool(song):
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    assert [t.name for t in registered_tools(song) if f"`{t.name}`" not in readme] == []


def test_tools_page_lists_exactly_the_registered_tools(song):
    table = guide("tools")["text"].split("## The tools", 1)[1].split("\n## ", 1)[0]
    first_cells = re.findall(r"^\| ([^|]+) \|", table, flags=re.MULTILINE)
    listed = {name for cell in first_cells for name in re.findall(r"`(\w+)`", cell)}

    assert listed == {t.name for t in registered_tools(song)}


def test_guide_pages_stay_readable_in_one_call():
    for topic in ["index", *guide_topics()]:
        assert len(guide(topic)["text"].encode("utf-8")) < 12_000


def test_the_guide_is_written_in_english():
    """The guide is in English, the common language. This checks its letters only, so it cannot tell English from another
    language in the same letters. What a person means by their own words, in any language, is settled in tags, not in
    the guide."""
    folder = Path(bandroom.__file__).parent / "guide"
    other_letters = {
        (page.name, ch)
        for page in folder.rglob("*.md")
        for ch in page.read_text(encoding="utf-8")
        if ch.isalpha() and not unicodedata.name(ch, "").startswith("LATIN")
    }
    assert other_letters == set()
