"""Every text file Bandroom or its tests read or write names its encoding, so the result does not depend on the computer's locale.

What Bandroom's Python reads and writes goes through the Node host (``bandroom.host``): a call on it is not a text
stream of this computer's (``host.Db.open`` opens a database; ``host.read_text`` is the host's one text reader), so the
host's reader is checked to decode UTF-8 itself."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SOURCES = sorted([*(ROOT / "bandroom").rglob("*.py"), *(ROOT / "tests").rglob("*.py")])
TEXT_CALLS = {"open", "read_text", "write_text", "TextIOWrapper"}
HOST = ROOT / "bandroom" / "host.py"


def mode_of(call: ast.Call, name: str) -> str:
    """The mode a call opens with, when it is written out; text ("r") when it is left out."""
    for keyword in call.keywords:
        if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    position = 1 if isinstance(call.func, ast.Name) else 0  # open(path, mode) or path.open(mode)
    if name == "open" and len(call.args) > position and isinstance(call.args[position], ast.Constant):
        return str(call.args[position].value)
    return "r"


def on_the_host(func: ast.expr) -> bool:
    """Whether a call is made on the Node host's module (``host.read_text``, ``host.Db.open``)."""
    base = func
    while isinstance(base, ast.Attribute):
        base = base.value
    return base is not func and isinstance(base, ast.Name) and base.id == "host"


def unnamed_encodings(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        if on_the_host(node.func):
            continue  # the host's primitives: its text reader decodes UTF-8 (test_the_host_reads_text_as_utf8)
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


def test_the_host_reads_text_as_utf8() -> None:
    module = ast.parse(HOST.read_text(encoding="utf-8"))
    reader = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "read_text")
    decoded = [call for call in ast.walk(reader) if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "decode"]
    assert [[argument.value for argument in call.args] for call in decoded] == [["utf-8"]]
