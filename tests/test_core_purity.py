"""The music computation imports nothing that touches files, databases, the network or processes.

These modules take what the caller hands in and return values. Input and
output live in the modules that call them.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parent.parent / "bandroom"
COMPUTATION = sorted(
    [
        *(PACKAGE / "core" / f"{name}.py" for name in ("state", "layout", "fold", "rules", "views", "gm", "placed", "tool_input", "tags", "inputs", "keys", "signature")),
        *(PACKAGE / "dsl").glob("*.py"),
        *(PACKAGE / "export").glob("*.py"),
        *(PACKAGE / "midi").glob("*.py"),
        PACKAGE / "errors.py",
        PACKAGE / "jsonutil.py",
    ]
)
ALLOWED_STDLIB = {"__future__", "typing", "dataclasses", "collections", "copy", "re", "difflib", "hashlib", "json", "io", "math", "itertools", "functools", "enum", "bisect", "fractions", "unicodedata"}
ALLOWED_THIRD_PARTY = {"mido"}
ALLOWED_OWN = {
    "bandroom.core.state", "bandroom.core.layout", "bandroom.core.fold", "bandroom.core.rules", "bandroom.core.views", "bandroom.core.gm", "bandroom.core.placed", "bandroom.core.tool_input", "bandroom.core.tags", "bandroom.core.inputs",
    "bandroom.core.keys", "bandroom.core.signature", "bandroom.errors", "bandroom.jsonutil",
}  # fmt: skip


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


def allowed(module: str) -> bool:
    top = module.split(".")[0]
    if top == "bandroom":
        return module in ALLOWED_OWN or module.startswith(("bandroom.dsl", "bandroom.export", "bandroom.midi"))
    return top in ALLOWED_STDLIB or top in ALLOWED_THIRD_PARTY


@pytest.mark.parametrize("path", [p for p in COMPUTATION if p.name != "__init__.py"], ids=lambda p: str(p.relative_to(PACKAGE)))
def test_computation_imports_no_input_or_output(path: Path) -> None:
    wrong = sorted(m for m in imports(path) if not allowed(m))
    assert not wrong, f"{path.relative_to(PACKAGE)} imports {wrong}"
    source = path.read_text(encoding="utf-8")
    for call in (r"\bopen\(", r"\bos\.", r"\bsys\.", r"\bprint\("):
        assert not re.search(call, source), f"{path.relative_to(PACKAGE)} uses {call}"
