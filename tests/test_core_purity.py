"""The music computation imports nothing that touches files, databases, the network or processes.

These modules take what the caller hands in and return values. Input and
output live in the modules that call them. Importing a module runs the
initializer of every package above it, so those are held to the same rule.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parent.parent / "bandroom"
COMPUTATION = sorted(
    [
        *(PACKAGE / "core" / f"{name}.py" for name in ("state", "layout", "fold", "rules", "views", "gm", "placed", "tool_input", "tags", "inputs", "keys", "signature", "held", "matching", "sounds", "lyrics", "expression", "guide_expression", "phrases", "resources", "singing", "vocals", "sound_settings", "lookup", "fields", "structure", "copies", "destinations")),
        *(PACKAGE / "dsl").glob("*.py"),
        *(PACKAGE / "export").glob("*.py"),
        *(PACKAGE / "midi").glob("*.py"),
        PACKAGE / "errors.py",
        PACKAGE / "jsonutil.py",
        PACKAGE / "spans.py",
    ]
)
ALLOWED_STDLIB = {"__future__", "typing", "dataclasses", "collections", "copy", "re", "difflib", "hashlib", "json", "io", "math", "itertools", "functools", "enum", "bisect", "fractions", "unicodedata", "struct", "base64"}
ALLOWED_THIRD_PARTY = {"mido"}
ALLOWED_OWN = {
    "bandroom.core.state", "bandroom.core.layout", "bandroom.core.fold", "bandroom.core.rules", "bandroom.core.views", "bandroom.core.gm", "bandroom.core.placed", "bandroom.core.tool_input", "bandroom.core.tags", "bandroom.core.inputs",
    "bandroom.core.keys", "bandroom.core.signature", "bandroom.core.held", "bandroom.core.matching", "bandroom.core.sounds", "bandroom.core.lyrics", "bandroom.core.expression", "bandroom.core.guide_expression", "bandroom.core.phrases", "bandroom.core.resources", "bandroom.core.singing", "bandroom.core.vocals", "bandroom.core.sound_settings", "bandroom.core.lookup",
    "bandroom.core.fields", "bandroom.core.structure", "bandroom.core.copies", "bandroom.core.destinations", "bandroom.errors", "bandroom.jsonutil", "bandroom.spans",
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
        own = module in ALLOWED_OWN or module.startswith(("bandroom.dsl", "bandroom.export", "bandroom.midi"))
        return own and all(_pure_package(".".join(module.split(".")[:n])) for n in range(1, module.count(".") + 1))
    return top in ALLOWED_STDLIB or top in ALLOWED_THIRD_PARTY


def _pure_package(package: str) -> bool:
    """Whether a package's initializer, which runs on importing anything inside it, imports only what is allowed."""
    init = PACKAGE.parent.joinpath(*package.split("."), "__init__.py")
    return not init.exists() or all(allowed(m) for m in imports(init))


@pytest.mark.parametrize("path", [p for p in COMPUTATION if p.name != "__init__.py"], ids=lambda p: str(p.relative_to(PACKAGE)))
def test_computation_imports_no_input_or_output(path: Path) -> None:
    wrong = sorted(m for m in imports(path) if not allowed(m))
    assert not wrong, f"{path.relative_to(PACKAGE)} imports {wrong}"
    source = path.read_text(encoding="utf-8")
    for call in (r"\bopen\(", r"\bos\.", r"\bsys\.", r"\bprint\("):
        assert not re.search(call, source), f"{path.relative_to(PACKAGE)} uses {call}"
