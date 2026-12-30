"""The guide must cover what the tools can do: when a feature is added, its words must reach the guide.

An AI client only knows what the tool descriptions and the guide tell it.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

import bandroom

from bandroom.core.expression import CLEAR, CONTROLS, EACH, EXPRESSION_FIELDS, GLIDE_SHAPES, NAMING, SOURCE, TIMING, VIBRATO, WITH_WORD
from bandroom.core.guide_expression import SOURCES
from bandroom.core.lyrics import CURRENT, FIT_FIELDS, LYRICS_FIELDS, MARK_FIELDS, STALE, UNFITTED
from bandroom.core.rules import MIX_KEYS, MODE_MESSAGES, SONG_INFO_FIELDS, TUNING_SETTINGS
from bandroom.core.tracks import PATCH_FIELDS
from bandroom.core.state import EVENT_TYPES
from bandroom.core.structure import MARK_FIELDS as SECTION_MARK_FIELDS, STRUCTURE_FIELDS
from bandroom.dsl.automation import CONTROLLER_NAMES, SHAPES
from bandroom.dsl.compile_notes import CLIP_FIELDS, NOTE_FIELDS
from bandroom.export.effects import EFFECTS, SETTINGS, block_fields
from bandroom.export.exclusive_entries import DRUM_KEY, MASTER, SONG_ENTRIES, TRACK_ENTRIES, USER_DRUM_KEY
from bandroom.export.synthesizer import PART_SYNTHESIZER, SONG_SYNTHESIZER
from bandroom.export.system_exclusive import CONTROL_DESTINATIONS, CONTROL_SOURCES, DRUM_PART_SETTINGS, PART_SETTINGS, RESET_MESSAGES, XG_PART_SETTINGS
from bandroom.export.tempo import METRONOME
from bandroom.mcp_tools import guide, guide_topics

from .conftest import payload, registered_tools, tool, use_soundfonts


# Errors that no tool call can return: the studio, the command line, setup, and what only the person or Bandroom
# itself does. Every other code Bandroom raises must be named in the guide with what to do about it.
NOT_MET_BY_TOOLS = {
    "BAD_JSON", "BAD_REQUEST", "FORBIDDEN_ORIGIN", "NOT_FOUND", "PORT_IN_USE",
    "FORBIDDEN", "MAIN_EXISTS", "MAIN_REQUIRED", "NO_MAIN", "UNKNOWN_AGENT",
    "EXPORTS_NOT_A_FOLDER", "GUIDE_MARKERS", "GUIDE_NOT_A_FILE", "PROJECT_EXISTS",
    "SOUNDFONT_DOWNLOAD", "SOUNDFONT_MISMATCH", "SOUNDFONT_NOT_SAVED", "BAD_MIDI",
    "BAD_ITEM_ID", "BAD_KIND", "LIBRARY_KIND", "NO_PROJECT", "UNKNOWN_EVENT",
    # the studio's side of rendering and mutes: claiming or finishing an agent's sing request, and setting mutes. The
    # tool sing withdraws its request only while no page claimed it. (listen reads
    # a render's samples after the song, so a render replaced between the two is its NO_SUCH_RENDER, in the guide; a
    # request deleted with its track while sing waits for it is its NO_SUCH_REQUEST, in the guide too.)
    "SING_REQUEST_LATE", "SING_REQUEST_TAKEN", "SONG_PARTS_CHANGED",
}  # fmt: skip

CODE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z]{4,}")


def raised_codes() -> set[str]:
    """Every error code written in Bandroom's source where an error is made: BandroomError(code, ...),
    require(cond, code, ...), require_whole(value, low, high, code, name) and code=... arguments. require_whole's
    code is its next-to-last positional argument, whether its bounds are given one by one or unpacked."""
    codes = set()
    for path in Path(bandroom.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            places = node.args[:1] if name == "BandroomError" else node.args[1:2] if name == "require" else node.args[-2:-1] if name == "require_whole" else []
            places += [k.value for k in node.keywords if k.arg == "code"]
            for place in places:
                codes |= {n.value for n in ast.walk(place) if isinstance(n, ast.Constant) and isinstance(n.value, str) and CODE.fullmatch(n.value)}
    return codes


def whole_guide() -> str:
    return "\n".join(guide(topic)["text"] for topic in ["index", *guide_topics()])


FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```$", re.MULTILINE | re.DOTALL)


def guide_code() -> str:
    """Only what the guide writes as code: `inline` spans and fenced examples.

    Field and setting names are ordinary words too ("position", "section", "time"),
    so finding them anywhere in the prose would prove nothing.
    """
    text = whole_guide()
    fenced = [match.group(2) for match in FENCE.finditer(text)]
    inline = re.findall(r"`[^`\n]+`", re.sub(r"```.*?```", "", text, flags=re.DOTALL))
    return "\n".join([*fenced, *inline])


def named(term: str, text: str) -> bool:
    return bool(re.search(r"(?<![A-Za-z_])" + re.escape(term) + r"(?![A-Za-z_])", text))


def test_every_tool_parameter_is_explained(song) -> None:
    text = guide_code()
    for tool in registered_tools(song):
        for parameter in tool["inputSchema"].get("properties") or {}:
            assert named(parameter, tool.get("description") or ""), f"{tool['name']}: its description does not mention '{parameter}'"
            if tool["name"] != "get_guide":
                assert named(parameter, text), f"the guide never mentions {tool['name']}'s '{parameter}'"


@pytest.mark.parametrize(
    ("what", "terms"),
    [
        ("note and clip fields", [*NOTE_FIELDS, *sorted(CLIP_FIELDS), "nrpn", "points", "shape", "controller"]),
        ("curve shapes", list(SHAPES)),
        ("controller names", list(CONTROLLER_NAMES)),
        *((f"{effect} types and settings", [effect, *(settings["type"].choices if "type" in settings else ()), *settings]) for effect, settings in SETTINGS.items()),
        # An effect whose settings depend on its type: get_guide(block, type) lists the types and their own settings.
        *((f"{effect} settings", [effect, *block_fields(effect)]) for effect in EFFECTS if effect not in SETTINGS),
        ("track settings", [*MIX_KEYS, "bend_range", "own_mix", *TUNING_SETTINGS, "gs", "xg", "synthesizer", "mode_messages", "channel_messages",
                             "track_end", "channels", "bank_lsb", "port", "channel", "setup_channels", "instrument_at_start", "channel_prefixes"]),
        # The controller settings are named by the rule <source>_to_<destination>, from its sources and destinations.
        ("GS and XG part settings", [*(name for name in (*PART_SETTINGS, *XG_PART_SETTINGS) if "_to_" not in name), *CONTROL_SOURCES, *CONTROL_DESTINATIONS,
                                     *(name for settings in DRUM_PART_SETTINGS.values() for name in settings)]),
        ("synthesizer settings", [*SONG_SYNTHESIZER, *PART_SYNTHESIZER, "synthesizer_settings", "not_in_file"]),
        ("system exclusive", [*RESET_MESSAGES, *SONG_ENTRIES, *TRACK_ENTRIES, *MASTER, *USER_DRUM_KEY, *DRUM_KEY, *(name for keys in DRUM_KEY.values() for name in keys),
                              "of_type", "cents", "shared_addresses", "system_exclusive", "sequencer_specific"]),
        ("mode messages", list(MODE_MESSAGES)),
        ("an instrument by its numbers", list(PATCH_FIELDS)),
        ("song info fields", list(SONG_INFO_FIELDS)),
        ("section fields", [*STRUCTURE_FIELDS["sections"][0], *SECTION_MARK_FIELDS["tempo_map"], *METRONOME]),
        ("tempo fields", ["bar", "beat", "tick", "bpm", "ramp", "tempo_map", "seconds"]),
        ("get_state views", ["summary", "section", "notes", "clip", "lyrics", "melody", "performed", "sent"]),
        ("tag fields", ["tag", "location", "memos", "memo", "text", "author", "status", "deleted", "mentions", "missing", "missing_tracks", "labels", "mentions_you", "not_shown", "not_shown_mentions_you", "tag_count", "created_at_revision"]),
        ("selection fields", ["tracks", "bars", "labels", "sections", "bars_in_section", "whole_section", "song_changed_since", "written_into"]),
        ("write responses", ["written", "range", "note_lyrics", "automation", "changes_by_others", "lyrics_stale"]),
        ("lyrics fields", [*LYRICS_FIELDS, *FIT_FIELDS, *MARK_FIELDS, CURRENT, STALE, UNFITTED, "input", "pieces", "sung", "kind", "guide",
                           "line", "needs", "request", "given", "given_unavailable", "work_unavailable"]),
        ("expression controls", [*EXPRESSION_FIELDS, *NAMING, CLEAR, EACH, SOURCE, *CONTROLS, *TIMING, *VIBRATO, *GLIDE_SHAPES, *SOURCES, "source", "map", "index", "sound",
                                 WITH_WORD, "taken", "not_taken", "not_known"]),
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


# --- the guide's examples run ---------------------------------------------------------------------------------------

def guide_examples() -> list[tuple[str, str, str]]:
    """Every fenced block of the guide, as (where, label, text): each one is a JSON example labelled with its tool."""
    out = []
    for topic in ["index", *guide_topics()]:
        text = guide(topic)["text"]
        found = [(f"{topic}-{n}", match.group(1), match.group(2)) for n, match in enumerate(FENCE.finditer(text), start=1)]
        marks = re.findall(r"^\s*(?:```|~~~)", text, flags=re.MULTILINE)
        assert len(marks) == 2 * len(found), f"the guide's {topic}: a fence other than ```<label> ... ``` at the start of a line"
        out += found
    return out


EXAMPLES = guide_examples()
NOTE = {"position": "1:1:0", "pitch": "C4", "duration": "4n"}


def example_call(label: str, value: Any, tools: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The tool an example's label names and the arguments that send it: `json <tool>` for all of its arguments,
    `json <tool> <argument>` for one argument, `clip` for one entry of write_clips' clips, `clip.<field>` for one
    field of a clip. The parts left out are the test song's own track and section."""
    kind, tool_name, *part = label.split(" ")
    assert kind == "json" and tool_name in tools and len(part) <= 1, f"label {label!r}: write `json <tool>` or `json <tool> <argument>`"
    if not part:
        return tool_name, value
    (part,) = part
    if tool_name == "write_clips" and part == "clip":
        return tool_name, {"track": "Keys", "clips": [value]}
    if tool_name == "write_clips" and part.startswith("clip.") and part.removeprefix("clip.") in CLIP_FIELDS:
        return tool_name, {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE], part.removeprefix("clip."): value}]}
    arguments = tools[tool_name]["inputSchema"].get("properties") or {}
    assert part in arguments, f"label {label!r}: {tool_name} has no argument {part!r}"
    return tool_name, {**({"track": "Keys"} if "track" in arguments else {}), part: value}


@pytest.mark.parametrize(("where", "label", "text"), EXAMPLES, ids=[e[0] for e in EXAMPLES])
def test_every_example_in_the_guide_is_accepted_by_its_tool(empty, where: str, label: str, text: str) -> None:
    tool_name, arguments = example_call(label, json.loads(text), {t["name"]: t for t in registered_tools(empty)})
    use_soundfonts(empty["ws"])  # its sounds include the variation an example names
    sections = [("Intro", 4), ("A", 8), ("B", 8), ("C", 8), ("Outro", 8)]  # 36 bars, each section once: every bar an example names
    payload(tool(empty, "set_structure", {"sections": [{"name": name, "bars": bars} for name, bars in sections], "order": [name for name, _ in sections]}))
    for track, instrument in (("Keys", "Acoustic Grand Piano"), ("Strings", "String Ensemble 1"), ("Pad2", "Pad 2 (warm)")):
        payload(tool(empty, "create_track", {"track": track, "instrument": instrument}))
    if tool_name == "write_expression":  # it is written for a vocal track's notes: eight on the guide, from bar 5 on, each sung
        halves = [{"position": f"{bar}:{beat}:0", "pitch": "C4", "duration": "2n"} for bar in range(1, 5) for beat in (1, 3)]
        payload(tool(empty, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": halves}]}))
        payload(tool(empty, "create_track", {"track": "Lead vocal", "kind": "vocal"}))
        melody = payload(tool(empty, "get_state", {"detail": "melody", "track": "Keys"}))["melody"]
        fit = {"track": "Keys", "melody": melody, "syllables": [[3 * n, [n]] for n in range(1, 9)]}
        payload(tool(empty, "write_lyrics", {"track": "Lead vocal", "text": "la " * 8, "fit": fit}))
        arguments = {**arguments, "track": "Lead vocal", "melody": melody}
    if tool_name == "patch_midi":  # it is written for what is there: two notes and an expression curve on Keys, in A
        notes = [NOTE, {**NOTE, "position": "2:1:0"}]
        swell = [{"controller": "expression", "points": [["1:1:0", 50], ["3:1:0", 90], ["4:1:0", 60]]}]
        payload(tool(empty, "write_clips", {"track": "Keys", "clips": [{"section": "A", "kind": "notes", "notes": notes, "controllers": swell}]}))
    payload(tool(empty, tool_name, arguments))


def test_the_summary_row_names_only_what_the_summary_holds(song) -> None:
    """The guide's row for the default read names fields of the summary and of its tracks, and nothing it has left
    for a level down."""
    row = next(line for line in guide("tools")["text"].splitlines() if line.startswith('| `detail="summary"`'))
    named = set(re.findall(r"`([a-z_]+)`", row))
    song["store"].append("human", "track_updated", {"track": "Piano", "owner": "human"})  # a track says its owner when not the main agent's
    song["store"].append("ai.main", "track_created", {"track": "Lead vocal", "kind": "vocal"})  # a vocal track says its kind
    summary = payload(tool(song, "get_state"))
    held = set(summary) | {field for track in summary["tracks"] for field in track} | {field for section in summary["sections"] for field in section}
    assert "sections" in named and named <= held, named - held  # the row is found and read
