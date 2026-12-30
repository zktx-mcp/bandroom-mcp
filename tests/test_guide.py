"""The composing guide is read through the MCP tool `get_guide`."""

from __future__ import annotations

import ast
import json
import re
import unicodedata
from pathlib import Path

import bandroom
from bandroom import mcp_tools
from bandroom.dsl.automation import MIX_CONTROLLERS
from bandroom.midi import numbers
from bandroom.core.lookup import BLOCKS, block_guide
from bandroom.export.effect_types import TYPES
from bandroom.export.effects import EFFECTS
from bandroom.export.system_exclusive import PART_SETTINGS, XG_PART_MODES, XG_PART_SETTINGS
from bandroom.mcp_tools import guide, guide_topics
from bandroom.server import INSTRUCTIONS

from .conftest import error, payload, registered_tools, server_of, tool


def test_overview_lists_every_topic(song):
    overview = payload(tool(song, "get_guide"))
    assert overview["topic"] == "index"
    assert overview["topics"] == guide_topics()
    for topic in overview["topics"]:
        assert f"`{topic}`" in overview["text"]


def test_each_topic_reads_whole_in_one_call(song):
    folder = Path(bandroom.__file__).parent / "guide" / "composing"
    for topic in ["index", *guide_topics()]:
        page = payload(tool(song, "get_guide", {"topic": topic}))
        assert page["topic"] == topic and page["text"].startswith("# ")
        assert page["text"] == (folder / f"{topic}.md").read_text(encoding="utf-8")


def test_unknown_topic_lists_the_topics(song):
    err = error(tool(song, "get_guide", {"topic": "orchestration"}))
    assert err["code"] == "UNKNOWN_TOPIC" and "performance" in err["hint"]


def test_a_block_of_settings_is_read_from_the_tables_that_send_it(song):
    """Every block answers, and a type's parameters come with what each takes, starts with and does."""
    assert set(EFFECTS) <= set(BLOCKS)
    for block in BLOCKS:
        page = payload(tool(song, "get_guide", {"block": block}))
        assert page["block"] == block and page["set_by"] and page["runs_in"], block
        for kind in page.get("types", []):
            read = block_guide(block, kind)
            assert read["type"] == kind and list(read["parameters"]) == list(TYPES[block][kind].parameters)
            assert all(row["takes"] and "default" in row for row in read["parameters"].values())
    overdrive = payload(tool(song, "get_guide", {"block": "gs_insertion", "type": "overdrive"}))
    assert overdrive["parameters"]["amp_type"]["takes"] == "one of small, built_in, two_stack, three_stack" and "meaning" in overdrive["parameters"]["drive"]
    assert overdrive["controls"] == {"control1_source": "drive", "control2_source": "pan"}
    for args, code, where in (
        ({"block": "reverbs"}, "UNKNOWN_TOPIC", "block"),
        ({"block": "reverb", "type": "hall1"}, "UNKNOWN_TOPIC", "type"),  # its types have no settings of their own
        ({"block": "xg_reverb", "type": "overdrive"}, "UNKNOWN_TOPIC", "type"),
        ({"type": "overdrive"}, "BAD_ARGUMENT", "type"),
        ({"topic": "mix", "block": "reverb"}, "BAD_ARGUMENT", "topic"),
    ):
        err = error(tool(song, "get_guide", args))
        assert (err["code"], err["where"]) == (code, where), args


def test_server_instructions_point_to_the_guide():
    assert "`get_guide`" in INSTRUCTIONS


TOOL_LISTS = ("WORK_WRITES", "PROJECT_WRITES")  # the code's own lists of tools by name (``mcp_tools``): references to tools, not words of the code
CS_STRING = re.compile(r'//.*|"((?:[^"\\\n]|\\.)*)"')  # a string C# code writes; a comment is passed over whole, quotes included


def code_words() -> set[str]:
    """Every string Bandroom's code writes, in Python and in its caller of the singing engine (``engine/vocal/*.cs``, which
    opens a voicebank's files by the engine's own names of them): field names, setting values, event types and the rest;
    not what its lists of tools (``TOOL_LISTS``) name."""
    caller = Path(bandroom.__file__).parent.parent / "engine" / "vocal"
    words = {word for path in caller.glob("*.cs") for word in CS_STRING.findall(path.read_text(encoding="utf-8"))}
    for path in Path(bandroom.__file__).parent.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        listed = {id(node) for assign in ast.walk(tree) if isinstance(assign, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id in TOOL_LISTS for target in assign.targets) for node in ast.walk(assign.value)}
        words |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in listed}
    return words | run_words()


RUN_WORDS = ("WHY", "LAYERS")  # the engine run's own answer words (``engine/held.mjs``): why a note is silent, which layers a cut took


def run_words() -> set[str]:
    """The words the engine run answers with that no Python writes: the values of its two tables of them, and nothing else
    of its text."""
    text = (Path(bandroom.__file__).parent / "engine" / "held.mjs").read_text(encoding="utf-8")
    tables = [re.search(rf"^const {name} = \{{(.*)\}};", text, flags=re.MULTILINE) for name in RUN_WORDS]
    assert all(tables), "held.mjs keeps its answer words in these tables"
    return {word for table in tables for word in re.findall(r'\w+: "(\w+)"', table[1])}


def test_every_text_an_ai_reads_names_only_what_there_is(song):
    """A name written as code (`set_track`, `set_track(track, ...)`, `changes_by_others`) is a tool, an argument, a guide
    topic, a JSON literal, a word Bandroom's code uses, or the command Bandroom's plugin starts it with
    (``plugins/bandroom/.mcp.json``). The code's lists of tools name only tools there are, and are not taken for its
    words: a tool renamed or removed leaves its old name unknown wherever it is still written, the code's lists
    included, unless the code also writes that word for something else (such as a field in an answer)."""
    root = Path(__file__).parent.parent
    tools = registered_tools(song)
    names = {t["name"] for t in tools}
    assert {tool for listing in TOOL_LISTS for tool in getattr(mcp_tools, listing)} <= names
    known = names | {a for t in tools for a in t["inputSchema"].get("properties") or {}}
    known |= {"index", *guide_topics(), "true", "false", "null"} | code_words()
    known |= {*PART_SETTINGS, *XG_PART_SETTINGS, *XG_PART_MODES}  # some of these names are composed
    known |= {name for types in TYPES.values() for kind in types.values() for name in (kind.name, *kind.parameters)}  # written together in one text
    launchers = json.loads((root / "plugins" / "bandroom" / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    known |= {server["command"] for server in launchers.values()}
    texts = {
        "the server instructions": server_of(song).instructions,
        "AGENTS.md": (root / "bandroom/guide/project.md").read_text(encoding="utf-8"),
        **{name: (root / name).read_text(encoding="utf-8") for name in ("README.md", "docs/projects.md", "docs/studio.md")},
        **{f"the guide's {topic}": guide(topic)["text"] for topic in ["index", *guide_topics()]},
        **{f"{t['name']}'s description": t.get("description") or "" for t in tools},
        **{str(path.relative_to(root)): path.read_text(encoding="utf-8")
           for tree in ("plugins/bandroom/skills", "bandroom/guide/skills") for path in (root / tree).glob("*/SKILL.md")},
    }
    topics = {(where, topic) for where, text in texts.items() for topic in re.findall(r"`get_guide\(['\"](\w+)['\"]\)`", text)}
    assert {(where, topic) for where, topic in topics if topic not in guide_topics()} == set()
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
    for number in (*MIX_CONTROLLERS.values(), numbers.BANK_SELECT, numbers.BANK_SELECT_LSB):
        assert f"CC{number})" in text or f"CC{number}," in text
    assert f"CC{numbers.SUSTAIN}" not in text and "no sustain pedal" in text


def test_the_readme_links_to_the_tools_page():
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"(?<!!)\[[^\]\n]+\]\(([^)\s]+)\)", readme)
    assert "https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/tools.md" in links


def test_tools_page_lists_exactly_the_registered_tools(song):
    table = guide("tools")["text"].split("## The tools", 1)[1].split("\n## ", 1)[0]
    first_cells = re.findall(r"^\| ([^|]+) \|", table, flags=re.MULTILINE)
    listed = {name for cell in first_cells for name in re.findall(r"`(\w+)`", cell)}

    assert listed == {t["name"] for t in registered_tools(song)}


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
