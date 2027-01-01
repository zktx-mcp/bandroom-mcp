"""The singing engine Bandroom sings with (``engine/vocal/``: OpenUtau, built for one system at a time), as a process.

One process renders one vocal track (``Singer``) and is talked to in lines of JSON (``engine/vocal/Program.cs``). It is
given a folder of its own in the project's cache, made for it and removed with it, as its home and its temporary folder:
what OpenUtau keeps of its settings and results is never the person's own OpenUtau's, never outside the project, and
never another render's. Only the open studio's server starts one (``studio/rendering.py``); no request waits on it.

The engine itself is not in the package. MCP or Studio downloads it on consent when this computer has none
(``src/engine.mts``). Whether it is ready to sing (``unready``, ``readiness``) is a fact of this computer alone, apart from
what a project holds: it changes no mute, no choice and no render kept, and only a new render needs it.

``about``: what the engine says of itself, as its build asked it (``engine.json``), known whether it is ready or not:
which ``build`` it is ("OpenUtau 0.1.576 build 1": part of what a render is made with, ``core.singing``), its pronunciation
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

import logging
import os
from typing import Any

from bandroom import host
from bandroom.errors import BandroomError, require
from bandroom.jsonutil import json_text
from bandroom.workspace import Workspace, own_cache

# How long the engine may write nothing before it is taken to have stopped working. It tells of each step it makes, so a
# long song is not refused for its length.
QUIET_S = 300

# Why the engine is not ready (``host.vocal_engine``), and what to do about it.
_WHY = {
    "downloading": ("it is being downloaded", "Keep the server running. Check again before singing."),
    "not_downloaded": ("it is not downloaded yet", ""),
    "network": ("its download did not come through", "Check the internet connection."),
    "mismatch": ("the download did not match this version of Bandroom and was discarded", "Try again later."),
    "storage": ("its cache could not be read or written", "Check free space and write access to the bandroom-mcp cache, then check status again."),
    "incomplete": ("the one in {folder} has no program to run, or its engine.json is missing or damaged",
                   "Bandroom leaves that folder alone. Restore the missing file or move the folder aside to see the download offer."),
    "inaccessible": ("this user is not allowed to run the program or read engine.json in {folder}",
                     "Bandroom leaves that folder as it is. The person can let this user read the files in it and run the program."),
    "unsupported": ("there is none for this computer ({system})", "Nothing new can be sung on it."),
    "not_built": ("this source checkout has no complete one built for this computer ({system})", "engine/vocal/build.mjs builds it."),
}


def about() -> dict[str, Any] | None:
    """What the engine says of itself, ready or not; None in a source checkout that has none built."""
    return host.vocal_engine()["about"]


def _refusal(engine: dict[str, Any]) -> BandroomError | None:
    if engine["unready"] is None:
        return None
    why, hint = _WHY[engine["unready"]]
    said = why.format(system=engine["system"], folder=engine["folder"])
    if "download_size" in engine:
        # Keep this summary with the engine notices in THIRD_PARTY_NOTICES.txt.
        hint = (f"{hint} Download {engine['about']['build']} for {engine['system']} from Bandroom's GitHub release "
                f"({engine['download_size']:,} bytes including runtime) to render vocals locally. Your projects share it in your user cache. "
                "OpenUtau uses MIT, worldline GPL-2.0-or-later and other components their own licenses including LGPL and MPL. "
                "See the package’s THIRD_PARTY_NOTICES.txt, LICENSES/ and SOURCE-AVAILABILITY.md. Supply voices separately. "
                "To agree to this download, tell your assistant or choose Download OpenUtau in Studio status.").strip()
    return BandroomError("SINGING_ENGINE_NOT_READY", f"The singing engine is not ready: {said}", where="engine",
                         hint=f"{hint} You can compose and play saved vocals. Mutes stay unchanged. Before Play or WAV export, "
                              "render or mute any unmuted vocal without a recording.")


def unready() -> BandroomError | None:
    """Why nothing can be sung on this computer now (SINGING_ENGINE_NOT_READY); None when the engine is ready."""
    return _refusal(host.vocal_engine())


def readiness() -> dict[str, Any]:
    """Whether the engine is ready, and why not and what to do when it is not, as the studio and an AI are told it."""
    return _readiness(host.vocal_engine())


def _readiness(engine: dict[str, Any]) -> dict[str, Any]:
    why = _refusal(engine)
    if why is None:
        return {"engine_ready": True}
    result = {"engine_ready": False, "engine_unavailable": why.to_dict()}
    if engine["unready"] in ("network", "mismatch", "storage", "incomplete", "inaccessible"):
        result["engine_warning"] = True
    if "download_size" in engine:
        result["download_offer"] = engine["archive_sha256"]
    return result


def download_singing_engine(consent: Any) -> dict[str, Any]:
    """A Studio gesture or the main agent reporting the person's consent to this exact archive."""
    engine = host.vocal_engine()
    require(isinstance(consent, str) and consent == engine.get("archive_sha256"), "BAD_ARGUMENT",
            "Consent must match this installation’s singing engine archive", where="consent",
            hint="Nothing started here. Check the current offer before approving a download.")
    if "download_size" not in engine:  # already downloading, ready, or blocked since the person saw the offer
        return _readiness(engine)
    try:
        host.download_singing_engine()
    except (OSError, host.DbError, host.HostError) as exc:
        logging.getLogger(__name__).error("Could not start the singing engine download", exc_info=exc)
        raise BandroomError("SINGING_ENGINE_NOT_READY", "The singing engine download could not start", where="engine",
                            hint="Check cache access, free space and engine status before approving a retry. Saved vocals still play.") from exc
    return readiness()


class Singer:
    """The engine started for one render; ``child`` is its process (``host.Exchange``) and ``build`` which one it is.
    SINGING_ENGINE_NOT_READY when it is not ready on this computer."""

    def __init__(self, ws: Workspace) -> None:
        engine = host.vocal_engine()
        why = _refusal(engine)
        if why is not None:
            raise why
        self.build = engine["about"]["build"]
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
