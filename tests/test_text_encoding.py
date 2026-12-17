"""Every text file Bandroom or its tests read or write names its encoding, so the result does not depend on the computer's locale."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SOURCES = sorted([*(ROOT / "bandroom").rglob("*.py"), *(ROOT / "tests").rglob("*.py")])
TEXT_CALLS = {"open", "read_text", "write_text", "TextIOWrapper"}


def mode_of(call: ast.Call, name: str) -> str:
    """The mode a call opens with, when it is written out; text ("r") when it is left out."""
    for keyword in call.keywords:
        if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    position = 1 if isinstance(call.func, ast.Name) else 0  # open(path, mode) or path.open(mode)
    if name == "open" and len(call.args) > position and isinstance(call.args[position], ast.Constant):
        return str(call.args[position].value)
    return "r"


def unnamed_encodings(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id[:1].isupper() and not node.func.value.id.isupper():
            continue  # a class's own constructor, such as EventStore.open(path); not a constant such as GOLDEN.open()
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and name == "open":
            continue  # os.open(path, flags, mode) returns a file descriptor, not a text stream: its mode is the new file's permissions, and it takes no encoding
        if name in TEXT_CALLS and "b" not in mode_of(node, name) and not any(k.arg == "encoding" for k in node.keywords):
            found.append(f"{path.relative_to(ROOT)}:{node.lineno} {name}(...)")
    return found


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(ROOT)))
def test_text_is_read_and_written_with_its_encoding_named(path: Path) -> None:
    assert not unnamed_encodings(path)
