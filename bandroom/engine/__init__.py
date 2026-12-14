"""The studio performance, and what the synthesizer holds over it.

A studio performance is the song as the studio plays it: the studio route's bytes (``export_bytes``) and the banks
they are played with. It is decided here, once: the studio's page loads exactly these banks, in this order, and plays
these bytes; the server's engine run does the same. A performance is known by its inputs, each bank by its content.

What the synthesizer holds is decided by one engine file, the vendored ``spessasynth_core`` the studio plays with.
The server runs that same file in Node (``held.mjs``) on one performance and hands on what it read; nothing here
interprets it. Runs are kept by performance, so a performance runs once. When there is no performance (the build
refused, there is no default soundfont) or no run of it (no Node, the engine failed, nothing was dispatched) the answer
says so and carries no held state.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from bandroom.core.held import Bank, Held
from bandroom.jsonutil import base64_text, json_text
from bandroom.errors import BandroomError
from bandroom.export.smf import ExportResult, export_bytes
from bandroom.soundfont import chosen_soundfont, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_list, soundfont_name, studio_bank_lsb
from bandroom.workspace import Workspace

HELPER = Path(__file__).with_name("held.mjs")
RATE = 48_000  # the run advances the clock only; the rate sets its steps, not what is read after each tick
TIMEOUT_S = 300
KEPT = 8  # runs kept, by performance


@dataclass(frozen=True)
class Performance:
    """The song as the studio performs it: the studio route's bytes and the banks they are played with, in the order
    the synthesizer loads them: the default soundfont at bank LSB 0, then each soundfont the bytes select at its own
    bank LSB, in bank LSB order."""

    revision: int  # the song's revision the bytes were built from
    midi: bytes
    banks: tuple[Bank, ...]
    # Soundfonts the song names that this performance holds no bank for: those not in soundfonts/ or that cannot be
    # read (``missing``), and readable ones the studio gives no bank LSB of their own (``unassigned``:
    # ``soundfont.studio_bank_lsb``). The performance is known by its bytes and banks (``id``); these say what was
    # found when it was decided.
    missing: tuple[str, ...] = ()
    unassigned: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        digest = hashlib.sha256(self.midi)
        for bank in self.banks:
            digest.update(b"\n" + bank.id.encode("utf-8"))
        return digest.hexdigest()

    def to_dict(self) -> dict[str, Any]:
        """As the studio's page reads it: one answer, so the bytes and the banks are of one read."""
        return {
            "revision": self.revision,
            "performance": self.id,
            "midi": base64_text(self.midi),
            "banks": [bank.describe() for bank in self.banks],
            "missing": list(self.missing),
            "unassigned": list(self.unassigned),
        }


def performance(ws: Workspace, state: dict[str, Any]) -> Performance:
    """The song as the studio performs it now. Refused when there is none: the build refused, or no default
    soundfont can be played. Each readable soundfont the song names is held at the bank LSB the studio gives it, the
    default one being held already; one that is not there or cannot be read is reported as missing, and a readable one
    given no bank LSB as unassigned. The bytes select what the assignment gives (``soundfont_patch``): a soundfont's
    own bank LSB when it has one, one that cannot be read included, and 0, the default soundfont's position, when it
    has none (one not in soundfonts/, or past the assigned ones). Which preset the synthesizer then assigns is its own
    choice (``held``)."""
    folder = soundfont_folder(ws)  # one look at soundfonts/: the bank LSBs, the default and the banks are of the same files
    assigned = studio_bank_lsb(ws, folder)
    built = _studio_bytes(ws, state, assigned)
    default = soundfont_name(ws, chosen_soundfont(ws, None, folder))
    readable = {str(row["soundfont"]): row for row in soundfont_list(ws, folder) if "error" not in row}
    if default not in readable:
        raise BandroomError(
            "BAD_SOUNDFONT", f"The default soundfont {default} cannot be played", where="soundfont",
            hint="get_sounds says why. Put a readable .sf2 or .sf3 soundfont directly in soundfonts/.",
        )
    selected = built.selected or ()
    held_here = [name for name in selected if name in readable and name in assigned]

    def bank(name: str) -> Bank:
        return Bank(name, soundfont_digest(ws, folder, name), assigned[name], str(readable[name].get("name", "")))  # of the row's read

    banks = (bank(default), *sorted((bank(name) for name in held_here if name != default), key=lambda b: b.bank_lsb))
    missing = tuple(name for name in selected if name not in readable)
    unassigned = tuple(name for name in selected if name in readable and name not in assigned)
    return Performance(built.revision, built.data, banks, missing, unassigned)


_BUILT: dict[tuple[str, int, tuple[tuple[str, int], ...]], ExportResult] = {}  # the last studio build, by what it is of


def _studio_bytes(ws: Workspace, state: dict[str, Any], bank_lsb_of: dict[str, int]) -> ExportResult:
    """The studio route's bytes. A project's log only grows, so its state at a revision with the same bank LSBs gives
    the same bytes: the last build is kept, and a performance decided again on every poll costs no build."""
    key = (str(ws.root), state["revision"], tuple(sorted(bank_lsb_of.items())))
    if key not in _BUILT:
        built = export_bytes(state, route="studio", bank_lsb_of=bank_lsb_of)
        _BUILT.clear()
        _BUILT[key] = built
    return _BUILT[key]


_RUNS: dict[str, Held] = {}


def held(ws: Workspace, state: dict[str, Any], decided: Performance | BandroomError | None = None) -> Held:
    """What the engine holds over the song as the studio performs it now: over ``decided``, the caller's decision
    from this state (a performance, or why there is none), or else over the performance decided here, once. It runs
    that performance and no other: a soundfont whose content is no longer the one the performance names makes no
    other performance; it is said to be unavailable, and the next decision is made afresh for every reader at once."""
    if decided is None:
        try:
            decided = performance(ws, state)
        except BandroomError as exc:
            decided = exc
    if isinstance(decided, BandroomError):
        return Held(state["revision"], None, unavailable=decided.to_dict())
    played = decided
    kept = _RUNS.get(played.id)
    if kept is not None:
        return replace(kept, revision=played.revision)
    loaded: list[tuple[Bank, bytes]] = []
    for bank in played.banks:
        try:
            _, data, digest = soundfont_bytes(ws, bank.soundfont, bank.bank_lsb)  # the bytes and their content from one read
        except BandroomError as exc:
            return _failed(played, exc)
        if digest != bank.sha256:
            return _failed(played, BandroomError(
                "SOUNDFONT_CHANGED", f"Soundfont {bank.soundfont} changed while the studio read it",
                hint="Read the song again: it is played with the soundfont as it is now."))
        loaded.append((bank, data))
    result = _run(played, loaded)
    _RUNS[played.id] = result
    while len(_RUNS) > KEPT:
        del _RUNS[next(iter(_RUNS))]
    return result


def _failed(ran: Performance, why: BandroomError) -> Held:
    """A performance the engine holds nothing of, and why."""
    return Held(ran.revision, ran.id, ran.banks, unavailable=why.to_dict())


def _run(ran: Performance, loaded: list[tuple[Bank, bytes]]) -> Held:
    def without(why: BandroomError) -> Held:
        return _failed(ran, why)

    node = shutil.which("node")
    if node is None:
        return without(BandroomError("NO_ENGINE", "Node.js is needed to read what the synthesizer holds, and it was not found",
                                     hint="Install Node.js 22 or later and start Bandroom again."))
    header = {"rate": RATE, "midi": len(ran.midi), "banks": [{"id": bank.id, "size": len(data)} for bank, data in loaded]}
    stdin = b"".join([json_text(header).encode("utf-8"), b"\n", ran.midi, *(data for _, data in loaded)])
    try:
        done = subprocess.run([node, str(HELPER)], input=stdin, capture_output=True, timeout=TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        return without(BandroomError("ENGINE_FAILED", f"The synthesizer engine did not finish the song in {TIMEOUT_S} seconds"))
    if done.returncode != 0:
        failure = done.stderr.decode("utf-8", "replace").strip()[-800:] or None
        return without(BandroomError("ENGINE_FAILED", "The synthesizer engine failed on this song", hint=failure))
    run = json.loads(done.stdout)
    states = _states(run["ticks"])
    if len(states) < 2:
        return without(BandroomError("NOTHING_DISPATCHED", "The song sends nothing to the synthesizer, so it holds nothing from it"))
    (_, *start), *ticks = states  # the first row is the start (tick -1)
    return Held(ran.revision, ran.id, ran.banks, run["duration"], tuple(start), ticks)


def _states(rows: list[list[Any]]) -> list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]]:
    """Each row's whole state, from rows that carry only what changed since the row before."""
    out: list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]] = []
    song: dict[str, Any] = {}
    channels: dict[int, dict[str, Any]] = {}
    for tick, changed in rows:
        song = changed.get("song", song)
        if "channels" in changed:
            channels = {**channels, **{int(index): state for index, state in changed["channels"].items()}}
        out.append((tick, song, channels))
    return out
