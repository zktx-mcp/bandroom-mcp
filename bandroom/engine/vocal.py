"""The singing engine Bandroom brings (``engine/vocal/``: OpenUtau, built for one system at a time), as a process.

One process renders one vocal track (``Singer``) and is talked to in lines of JSON (``engine/vocal/Program.cs``). It is
given a folder of its own in the project's cache, made for it and removed with it, as its home and its temporary folder:
what OpenUtau keeps of its settings and results is never the person's own OpenUtau's, never outside the project, and
never another render's. Only the open studio's server starts one (``studio/rendering.py``); no request waits on it.

``about``: what the engine says of itself, as its build asked it (``engine.json`` beside it): its pronunciation
``methods`` ({name, voice: the type of voice it is for, "utau" (Classic) or "diffsinger", language, author, pack: the
pronunciation data it reads, by OpenUtau's name of the file (``g2p-ko.zip``) or, for the dictionaries of Chinese
characters, by the folder of them in csharp-pinyin's source (``dict/mandarin``), or null, dictionary: the file of a DiffSinger voice's
``dsdur`` folder it reads first, or null}), what it takes a DiffSinger voice's ``dsconfig.yaml`` (``dsconfig``) and a
vocoder's ``vocoder.yaml`` (``vocoder``) to hold where they leave a key out, and which voices take each control of
expression (``expressions``, ``engine/vocal/Expression.cs``: by the control's name in the song, {min, max: its range,
null where it has none; utau, diffsinger: whether the renderer such a voice is sung with takes it; colors: true where it
takes only colors the voice names; needs: {file, key}, the switch of a DiffSinger voice's or its vocoder's config that
says its model has the input for it}).
"""

from __future__ import annotations

import json
import os
from typing import Any

from bandroom import host
from bandroom.core.singing import ENGINE
from bandroom.errors import BandroomError
from bandroom.jsonutil import json_text
from bandroom.workspace import Workspace, own_cache

# How long the engine may write nothing before it is taken to have stopped working. It tells of each step it makes, so a
# long song is not refused for its length.
QUIET_S = 300


def about() -> dict[str, Any] | None:
    """What the engine of this computer says of itself; None when this installation has none for it."""
    try:
        return json.loads(host.read_text(f"{host.vocal_engine()['folder']}/engine.json"))
    except FileNotFoundError:
        return None


class Singer:
    """The engine started for one render; ``child`` is its process (``host.Exchange``). ENGINE_FAILED when this
    installation has no engine for this computer."""

    def __init__(self, ws: Workspace) -> None:
        engine = host.vocal_engine()
        if host.stat(engine["program"]) is None:
            raise BandroomError("ENGINE_FAILED", f"This installation of Bandroom has no singing engine ({ENGINE}) for this computer ({engine['system']})",
                                where="engine", hint="Nothing was sung; everything else works.")
        self.folder = own_cache(ws) / f"singing-{os.urandom(6).hex()}"
        self.resources = str(ws.resources_dir)
        self.output = self.folder / "render.f32"
        host.make_dir(self.folder, parents=True)
        folder = str(self.folder)
        try:
            self.child = host.Exchange([engine["program"]], cwd=folder, quiet=QUIET_S,
                                       env={"HOME": folder, "TMPDIR": folder, "TEMP": folder, "TMP": folder, "DOTNET_EnableDiagnostics": "0"})
        except BaseException:
            host.remove_tree(self.folder)
            raise

    async def sing(self, job: dict[str, Any]) -> None:
        """Give it its job (``core.singing.job``): it answers with the files it will read, and waits (``go``)."""
        await self._send(json_text({**job, "home": str(self.folder), "resources": self.resources, "output": str(self.output)}, compact=True))

    async def go(self) -> None:
        await self._send("go")

    async def _send(self, line: str) -> None:
        await self.child.write(line.encode("utf-8") + b"\n", QUIET_S)

    def waveform(self) -> bytes:
        return host.read_bytes(self.output, nofollow=True)

    def close(self) -> None:
        """Stop it wherever it is, and remove its folder."""
        self.child.kill()
        host.remove_tree(self.folder)
