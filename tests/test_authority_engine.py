"""The synthesizer engine is one file, the vendored build, for the page and the server. What it held at each dispatched
tick is what the studio and the AI's reads show: that is checked against the independent player where the engine runs
(``tests/waiting/authority.py``)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

PACKAGE = Path(__file__).parents[1] / "bandroom"
CORE = PACKAGE / "studio/static/vendor/spessasynth_core"


def test_the_audio_processor_does_not_ship_another_engine():
    # This public static method also survives minification in the bundled processor.
    definition = re.compile(rb"static\s+getSampleSoundBankFile\s*\(")
    copies = {p for p in PACKAGE.rglob("*") if p.suffix in {".js", ".cjs", ".mjs"} and definition.search(p.read_bytes())}
    assert copies == {CORE / "index.js"}


def test_engine_is_the_changed_build_its_notice_names():
    # SHA-256 of the two JavaScript modules: index.js as Bandroom changed and built it from spessasynth_core 4.4.16
    # (the release's was b243c2f52da92614142b1e10441c1f6d4ebd83ea85b1c472e382d81fc6446a62), the runtime as released.
    # The vendor notice names the changed file by the same digest.
    notice = (CORE.parent / "README.md").read_text(encoding="utf-8")
    for name, digest in {
        "index.js": "3b0889d0f4ed8eba1aec0fd6912e1c1604385b815e4d0d08b7acd17de902b42b",
        "rolldown-runtime-D8jQpDG7.js": "a83931411698d3bbecc61f7d68f11b1653219778388942ccee581b460e5417ba",
    }.items():
        assert hashlib.sha256((CORE / name).read_bytes()).hexdigest() == digest
    assert "3b0889d0f4ed8eba1aec0fd6912e1c1604385b815e4d0d08b7acd17de902b42b" in notice
