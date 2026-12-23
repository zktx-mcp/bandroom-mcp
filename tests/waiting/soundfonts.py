"""The default soundfont as its server gives it, downloaded for real: it reaches the internet, so it runs only when
asked for (BANDROOM_NETWORK_TESTS=1 in the environment the Node tests run in), and is reported skipped otherwise. How a
download is kept or refused is checked with the stand-in server by the pytest tests of ``tests/test_workspace.py``, and
how the host refuses one the server cuts short by ``test/boundaries.test.mjs``."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from bandroom import host, soundfont
from bandroom.workspace import Workspace

from ..support import REAL_DOWNLOADS, resources
from . import harness


@harness.skipped(None if host.env("BANDROOM_NETWORK_TESTS") == "1" else "it reaches the internet: set BANDROOM_NETWORK_TESTS=1 to run it")
async def check_the_default_downloads_and_matches():
    folder = Path(tempfile.mkdtemp(prefix="bandroom-network-"))
    stand_in = (soundfont.DEFAULT, host.download)
    soundfont.DEFAULT, host.download = REAL_DOWNLOADS
    try:
        ws = Workspace(folder)
        installed = await soundfont.install_default(ws)
        assert installed.failed is None and [p.name for p in installed.written] == ["MuseScore_General.sf3", "MuseScore_General_License.md"]
        assert "MIT license" in (resources(ws) / "MuseScore_General_License.md").read_text(encoding="utf-8")
    finally:
        soundfont.DEFAULT, host.download = stand_in
        shutil.rmtree(folder, ignore_errors=True)
