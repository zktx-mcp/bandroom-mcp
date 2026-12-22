"""The studio performance, and what the synthesizer holds over it.

A studio performance is the song as the studio plays it: the file's bytes with their schedule (``export_bytes``: every
message in the order it is sent, timed on the song's time map) and the soundfonts they are played with. It is decided
here, once, from one look at ``soundfonts/``: the default soundfont, then each other soundfont an instrument use names,
in the folder's order, each known by its path and content (SHA-256) and loaded with its role (the default, or an
alternate a use binds). Every instrument use's bank select and program change carries its binding: the soundfont the
use names (``Scheduled.use``), the default one when it names none. The numbers sent are the instrument's own, as in the
file. The studio's page
loads exactly these soundfonts in this order and plays this schedule; the server's engine run does the same. A
performance is known by all of these together (``Performance.id``).

A soundfont the song needs that is not there or cannot be read refuses the performance (SOUNDFONT_MISSING,
BAD_SOUNDFONT), as does one that changes while it is read (SOUNDFONT_CHANGED): nothing is played in its place, and
the reads give what is written and its time with no held values. Editing and the MIDI file are not affected.

What the synthesizer holds is decided by one engine file, the vendored ``spessasynth_core`` the studio plays with.
The server runs that same file in Node (``held.mjs`` and its RMIDI observer) through the studio's
dispatcher on one performance, advancing the clock without making samples, and hands on what it read in its
engine-neutral terms: each selection with the schedule message that made it, and what the engine holds before the
first group and after each one. Completed runs are kept by performance. Which instrument use each
schedule message makes is the performance's (``Held.uses``), read with the run. When there is no performance or no run
of it (no Node, the engine failed) the answer says so and carries no held state.

The common audio output (``common_audio``) is the one sound the server makes, for an AI the person lets listen
(``bandroom.listening``): not another renderer, but the studio's own song processor (``worklet.js``) run in Node on the
same performance, from the song's beginning, as the page runs it at Play.

The server's Node also reads the project's ``Resources/`` folder for the voicebanks and vocoders lyrics name
(``observe_resources``: ``resources.mjs``), because their configurations are YAML and its YAML reader is a Node one.
It finds and parses only. What they declare is judged in ``core.resources``. By the same rules it reads the files one
line of lyrics is sung with, and the bytes of each model, for the studio's page, which sings the line in the browser
(``singing_inputs``, ``singing_model``: ``singing.mjs``); what is sung with them is decided in ``core.singing``. The
server sings nothing.

The work kept beside the events (the sung lines the person accepted and the mutes they set) is read and written by
Node too, with its own SQLite (``work.mjs``), and only there: ``work_look``, ``work_read``, ``render_samples``,
``keep_render`` and ``keep_mutes``. A read gives the events revision it was made at, so its rows are paired with the
state of that revision (``EventStore.state_of``); a write is kept only while the events are still at the revision it
was decided on (None otherwise, to decide again). What the rows mean is decided in ``core.vocals``. The common audio
output mixes the lines and applies the mutes in the song processor, as Play does.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import traceback
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from threading import Timer
from time import monotonic
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bandroom.core.held import ALTERNATE, DEFAULT, Bank, Held, Selection
from bandroom.core.vocals import Work
from bandroom.errors import BandroomError
from bandroom.export.smf import ExportResult, InstrumentUse, Scheduled, export_bytes
from bandroom.jsonutil import base64_text, canonical_json, json_text
from bandroom.soundfont import chosen_soundfont, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_name, soundfont_path, soundfont_row
from bandroom.workspace import Workspace

if TYPE_CHECKING:
    from bandroom.core.events import EventStore

HELPER = Path(__file__).with_name("held.mjs")
RATE = 48_000  # the run advances the clock only; the rate sets the frames the schedule maps to, not what is read
TIMEOUT_S = 300
KEPT = 8  # runs kept, by performance


@dataclass(frozen=True)
class Performance:
    """The song as the studio performs it: the file's bytes and schedule, and the soundfonts they are played with, in
    the order the synthesizer loads them (the default first)."""

    revision: int  # the song's revision the bytes were built from
    midi: bytes
    schedule: tuple[Scheduled, ...]
    banks: tuple[Bank, ...]

    def binding(self, message: Scheduled) -> str | None:
        """The bank an instrument use's bank select and program change bind (the soundfont the use names, the default
        one when it names none), by its id; None for any other message."""
        if message.use is None:
            return None
        named = message.use.soundfont
        return next(bank.id for bank in self.banks if (bank.soundfont == named if named else bank.role == DEFAULT))

    @property
    def uses(self) -> tuple[InstrumentUse | None, ...]:
        """The instrument use each schedule message makes, by its place in the schedule (None for a message that makes
        none)."""
        return tuple(m.use for m in self.schedule)

    def rows(self, *, standalone: list[Scheduled] | tuple[Scheduled, ...] | None = None) -> list[dict[str, Any]]:
        """The schedule as the dispatcher takes it: each message's tick, seconds, bytes, origin and, for a use's bank
        select and program change, its binding. A standalone schedule has no bindings."""
        return [
            {"tick": m.tick, "seconds": m.seconds, "data": list(m.data), "origin": m.origin,
             **({"binding": binding} if standalone is None and (binding := self.binding(m)) is not None else {})}
            for m in (self.schedule if standalone is None else standalone)
        ]

    @property
    def id(self) -> str:
        digest = hashlib.sha256(self.midi)
        digest.update(canonical_json([[m.tick, m.origin, self.binding(m)] for m in self.schedule]).encode("utf-8"))
        for bank in self.banks:
            digest.update(b"\n" + canonical_json([bank.id, bank.role]).encode("utf-8"))
        return digest.hexdigest()

    def to_dict(self) -> dict[str, Any]:
        """As the studio's page reads it: one answer, so the schedule, the file it is of (base64) and the banks are of
        one read."""
        return {
            "revision": self.revision,
            "performance": self.id,
            "banks": [bank.describe() for bank in self.banks],
            "schedule": self.rows(),
            "midi": base64_text(self.midi),
        }


def performance(ws: Workspace, state: dict[str, Any]) -> Performance:
    """The song as the studio performs it now. Refused when there is none: the build refused, or a soundfont it needs
    (the default one, or one an instrument use in the schedule names) is not there, cannot be read or changed while it
    was read. Only those soundfonts are read: another file in the folder, readable or not, plays no part in it."""
    folder = soundfont_folder(ws)  # one look at soundfonts/: the default, the order and the banks are of the same files
    built = _file_bytes(ws, state)
    default = soundfont_name(ws, chosen_soundfont(ws, None, folder))
    named = {m.use.soundfont for m in built.schedule if m.use and m.use.soundfont}
    for name in sorted(named):
        soundfont_path(ws, name, folder)  # SOUNDFONT_MISSING when the folder has none by that path
    needed = [default, *(name for name in folder.paths if name in named and name != default)]  # the folder's order
    rows = {name: soundfont_row(ws, folder, name) for name in needed}
    for name in needed:
        if "error" in rows[name]:
            raise BandroomError(
                "BAD_SOUNDFONT", f"Soundfont {name} cannot be played: {rows[name]['error']}", where="soundfont",
                hint="get_sounds says why. Put a readable .sf2 or .sf3 soundfont there, or choose another sound for the tracks that name it.",
            )
    banks = tuple(Bank(name, soundfont_digest(ws, folder, name), DEFAULT if name == default else ALTERNATE, str(rows[name].get("name", "")))
                  for name in needed)
    return Performance(built.revision, built.data, tuple(built.schedule), banks)


_BUILT: dict[tuple[str, int], ExportResult] = {}  # the last build, by what it is of


def _file_bytes(ws: Workspace, state: dict[str, Any]) -> ExportResult:
    """The file's bytes and schedule. A project's log only grows, so its state at a revision gives the same bytes: the
    last build is kept, and a performance decided again on every poll costs no build."""
    key = (str(ws.root), state["revision"])
    if key not in _BUILT:
        built = export_bytes(state)
        _BUILT.clear()
        _BUILT[key] = built
    return _BUILT[key]


_RUNS: dict[str, Held] = {}


def held(ws: Workspace, state: dict[str, Any], decided: Performance | BandroomError | None = None, *, deadline: float | None = None) -> Held:
    """What the engine holds over the song as the studio performs it now: over ``decided``, the caller's decision
    from this state (a performance, or why there is none), or else over the performance decided here, once. It runs
    that performance and no other: a soundfont whose content is no longer the one the performance names makes no
    other performance; it is said to be unavailable, and the next decision is made afresh for every reader at once.
    A run not kept is made within ``deadline`` (a tool call's: ``exports.call_deadline``), or ``TIMEOUT_S`` without
    one (the studio's)."""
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
        # the same bytes and bindings: the same run, with the uses the performance names now (``Held.uses``)
        return replace(kept, revision=played.revision, uses=played.uses)
    try:
        loaded = _load(ws, played)
    except BandroomError as exc:
        return _failed(played, exc, refuses=True)
    result = _run(played, loaded, deadline)
    if result.unavailable is not None:
        # A failure describes this attempt. It supplies no observations to reuse on a later read.
        return result
    _RUNS[played.id] = result
    while len(_RUNS) > KEPT:
        del _RUNS[next(iter(_RUNS))]
    return result


def _failed(ran: Performance, why: BandroomError, *, refuses: bool = False) -> Held:
    """A performance the engine holds nothing of, and why. ``refuses``: a soundfont it needs was found missing,
    unreadable or changed, so the performance itself cannot be played (``Held.refused``); otherwise only the run was
    not made."""
    return Held(ran.revision, ran.id, ran.banks, unavailable=why.to_dict(), refused=why.to_dict() if refuses else None)


def _load(ws: Workspace, played: Performance) -> list[tuple[Bank, bytes]]:
    loaded = []
    for bank in played.banks:
        _, data, digest = soundfont_bytes(ws, bank.soundfont)
        if digest != bank.sha256:
            raise BandroomError(
                "SOUNDFONT_CHANGED", f"Soundfont {bank.soundfont} changed while the studio read it",
                hint="Read the song again: it is played with the soundfont as it is now.")
        loaded.append((bank, data))
    return loaded


def _node(needed_for: str = "to read what the synthesizer holds") -> str:
    """The Node.js the server runs its engine files with; NO_ENGINE, saying what it is ``needed_for``, without one."""
    node = shutil.which("node")
    if node is None:
        raise BandroomError("NO_ENGINE", f"Node.js is needed {needed_for}, and it was not found",
                            hint="Install Node.js 22.14.0 or later and start Bandroom again.")
    return node


def _reported(what: str, status: int | None, stderr: bytes | None) -> None:
    """All a Node child wrote about how it ended (its first failure, and any cleanup that failed after it), whole, to
    this process's own log only, never into an answer, which can reach an AI app and can hold this computer's paths."""
    logging.getLogger(__name__).error("%s (exit status %s): %s", what, status, (stderr or b"").decode("utf-8", "replace").strip())


def _engine_failed(message: str, done: subprocess.CompletedProcess[bytes]) -> BandroomError:
    """ENGINE_FAILED for an engine run that ended with an error, what it reported logged (``_reported``)."""
    _reported(message, done.returncode, done.stderr)
    return _failure(message)


def _failure(message: str) -> BandroomError:
    return BandroomError("ENGINE_FAILED", message, hint="What the engine reported is in Bandroom's log on this computer. Editing and the MIDI file do not need the engine.")


def _header(ran: Performance, loaded: list[tuple[Bank, bytes]]) -> dict[str, Any]:
    return {"rate": RATE, "schedule": ran.rows(), "banks": [{"id": bank.id, "role": bank.role, "sha256": bank.sha256, "size": len(data)} for bank, data in loaded]}


def _time_left(deadline: float, what: str = "the synthesizer engine") -> float:
    """The seconds a Node child launched now has before a tool call's ``deadline`` (``exports.call_deadline``), the
    one decision every child of a call is launched by: ENGINE_FAILED, naming ``what`` was to run, when none are left,
    so none is launched."""
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise BandroomError("ENGINE_FAILED", f"No time was left in this call to run {what}")
    return seconds


def _run(ran: Performance, loaded: list[tuple[Bank, bytes]], deadline: float | None) -> Held:
    """The engine run over ``ran``, given the time left before ``deadline`` as it is launched (``_time_left``;
    ``TIMEOUT_S`` without one)."""

    def without(why: BandroomError) -> Held:
        return _failed(ran, why)

    try:
        node = _node()
        stdin = b"".join([json_text(_header(ran, loaded)).encode("utf-8"), b"\n", *(data for _, data in loaded)])
        seconds = TIMEOUT_S if deadline is None else _time_left(deadline)
    except BandroomError as exc:
        return without(exc)
    try:
        done = subprocess.run([node, str(HELPER)], input=stdin, capture_output=True, timeout=seconds, check=False)
    except subprocess.TimeoutExpired:
        return without(BandroomError("ENGINE_FAILED", f"The synthesizer engine did not finish the song in the {seconds:.0f} seconds it had"))
    if done.returncode != 0:
        return without(_engine_failed("The synthesizer engine failed on this song", done))
    run = json.loads(done.stdout)
    start = (run["start"]["song"], dict(enumerate(run["start"]["parts"])))
    selections = tuple(Selection(row["index"], row["tick"], row["part"], row["cause"], row["sound"], row["request"], row["system"],
                                 row["binding"], row["test"], row["term"], row["ground"]) for row in run["selections"])
    return Held(ran.revision, ran.id, ran.banks, start, _states(start, run["groups"]), selections, ran.uses)


def _states(start: tuple[dict[str, Any], dict[int, dict[str, Any]]], rows: list[list[Any]]) -> list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]]:
    """Each row's whole state, from what the engine starts with and rows that carry only what changed since the row
    before."""
    out: list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]] = []
    song, parts = start
    for tick, changed in rows:
        song = changed.get("song", song)
        if "parts" in changed:
            parts = {**parts, **{int(index): state for index, state in changed["parts"].items()}}
        out.append((tick, song, parts))
    return out


def common_audio(ws: Workspace, played: Performance, start: float, end: float, deadline: float, *,
                 sung: Iterable[tuple[dict[str, Any], bytes]] = (), mute: dict[str, list[Any]] | None = None) -> tuple[int, bytes, list[str]]:
    """The common audio output of ``played`` from ``start`` to ``end`` seconds on the song's time map: the stereo output
    of the studio's own song processor (``held.mjs audio``), playing the song from its beginning as the page does at
    Play, at ``RATE``, rendered in whole render quanta and cut to those seconds, which its dispatcher turns into frames;
    it ends where the song's last group is delivered, whatever is asked after it. ``sung``: the sung lines it mixes,
    each {id, sha256, lyrics, seconds, rate, samples, volume, pan} with its samples (little-endian float32); ``mute``:
    the track ids ({origins}) and lyrics names ({lyrics}) switched off. Its frame count, its samples, interleaved 32-bit
    floats, and the lyrics parts whose line the processor's mix added something to in those frames (``audio.mjs``).
    Refused when a bank is no longer the one the performance names (SOUNDFONT_CHANGED), without Node
    (NO_ENGINE), or when the engine fails or does not finish before ``deadline``, or no time is left to launch it
    (``_time_left``) (ENGINE_FAILED)."""
    loaded = _load(ws, played)
    node = _node()
    lines = list(sung)
    header = {**_header(played, loaded), "performance": played.id, "start": start, "end": end,
              "vocals": [{**line, "size": len(data)} for line, data in lines], "mute": mute or {"origins": [], "lyrics": []}}
    stdin = b"".join([json_text(header).encode("utf-8"), b"\n", *(data for _, data in loaded), *(data for _, data in lines)])
    seconds = _time_left(deadline)
    try:
        done = subprocess.run([node, str(HELPER), "audio"], input=stdin, capture_output=True, timeout=seconds, check=False)
    except subprocess.TimeoutExpired as exc:
        raise BandroomError("ENGINE_FAILED", "The synthesizer engine did not finish the requested bars in time",
                            hint="Ask for fewer bars, or bars nearer the song's start.") from exc
    if done.returncode != 0:
        raise _engine_failed("The synthesizer engine could not play the requested bars", done)
    end_of_header = done.stdout.index(b"\n")
    made = json.loads(done.stdout[:end_of_header])
    samples = done.stdout[end_of_header + 1:]
    if len(samples) != made["frames"] * 2 * 4:
        raise BandroomError("ENGINE_FAILED", "The synthesizer engine's audio was cut short")
    return made["frames"], samples, made["sung"]


RESOURCES_READER = Path(__file__).with_name("resources.mjs")
SINGING_READER = Path(__file__).with_name("singing.mjs")
REPLACED = 3  # a reader's exit status when the log path named another file than this server opened, or none (resources.mjs)
CHANGED = 4  # the singing reader's exit status when a model is not there as it was read (singing.mjs)


@dataclass(frozen=True)
class _Child:
    """A Node child the server runs for one project (``_project_child``): its file, what it is (``name``), what Node is
    needed for, what a replaced project means for what it did, and, for a write, what may have been kept (``keeps``)."""

    script: Path
    name: str
    needed_for: str
    replaced: tuple[str, str]  # the PROJECT_REPLACED message and hint
    keeps: str | None = None


def _unconfirmed(keeps: str, cause: str) -> BandroomError:
    """A write whose outcome is not known: it may have been kept. Not a refusal."""
    return BandroomError("WORK_UNCONFIRMED", f"It is not known whether {keeps} was kept: {cause}", where="work",
                         hint="Read the song again to see what is kept before doing it again. What went wrong is in Bandroom's log on this computer.")


def _project_child(ws: Workspace, store: EventStore, deadline: float, child: _Child, job: dict[str, Any], failed: str, *, stdin: bytes = b"",
                   told: tuple[int, ...] = ()) -> subprocess.CompletedProcess[bytes]:
    """``child`` run on ``job`` for the project ``store`` reads (``EventStore.project``, given to the child exactly, as
    decimal text): the child looks at the log path as ``EventStore.log_at`` does before it reads anything, and again
    before it tells what it read or commits what it writes; this is the only look made here, so a failure to look is
    the child's. A log path that names another file or none is PROJECT_REPLACED: nothing the child found is used, and
    nothing is written. Refused without Node (NO_ENGINE), when no time is left to launch it (``_time_left``) or it
    cannot be launched (ENGINE_FAILED). A child that does not finish before ``deadline`` or fails (``failed`` says
    what) with an exit status not in ``told`` is ENGINE_FAILED, but for a write (``child.keeps``), which may have been
    kept by then: WORK_UNCONFIRMED. All a child reported goes to this process's log only (``_reported``), also beside
    an outcome it tells (REPLACED, or a status in ``told``), where it stays that outcome."""
    node = _node(child.needed_for)
    seconds = _time_left(deadline, child.name)
    opened = [str(number) for number in store.project or ()]  # none known: no file is it (log_at)
    text = json_text({"root": str(ws.root), "log": {"path": str(ws.db_path), "file": opened}, **job})
    try:
        done = subprocess.run([node, str(child.script), text], input=stdin, capture_output=True, timeout=seconds, check=False)
    except subprocess.TimeoutExpired as exc:
        _reported(f"{child.name} did not finish in {seconds:.0f} seconds", None, exc.stderr)
        if child.keeps:
            raise _unconfirmed(child.keeps, f"{failed}: it did not finish in time") from exc
        raise BandroomError("ENGINE_FAILED", f"{failed}: it did not finish in the {seconds:.0f} seconds it had", hint="Try again.") from exc
    except OSError as exc:
        logging.getLogger(__name__).error("%s could not be launched", child.name, exc_info=exc)
        raise BandroomError("ENGINE_FAILED", f"{failed}: {child.name} could not be launched",
                            hint="What went wrong is in Bandroom's log on this computer. Check that Node.js runs.") from exc
    if done.returncode != 0 and (done.returncode == REPLACED or done.returncode in told):
        if done.stderr.strip():  # a known outcome, and what the child also reported (a rollback or close that failed)
            _reported(f"{child.name}: {failed}", done.returncode, done.stderr)
    elif done.returncode != 0:
        failure = _engine_failed(failed, done)  # logged with what the child reported
        if child.keeps:
            raise _unconfirmed(child.keeps, failed) from failure
        raise failure
    if done.returncode == REPLACED:
        message, hint = child.replaced
        raise BandroomError("PROJECT_REPLACED", message, where="project", hint=hint)
    return done


def _told(done: subprocess.CompletedProcess[bytes], child: _Child) -> dict[str, Any]:
    """The JSON object ``child`` told: ENGINE_FAILED when it cannot be read, WORK_UNCONFIRMED for a write, which
    finished and so was kept, though what it kept is not known."""
    try:
        return json.loads(done.stdout)
    except ValueError as exc:
        logging.getLogger(__name__).error("%s told something that is not JSON: %r", child.name, done.stdout[:200], exc_info=exc)
        if child.keeps:
            raise _unconfirmed(child.keeps, "what was kept could not be read") from exc
        raise BandroomError("ENGINE_FAILED", f"What {child.name} told could not be read",
                            hint="What went wrong is in Bandroom's log on this computer.") from exc


_RESOURCES_REPLACED = (
    "When Resources/ was read, the log of the project opened here was not at its path (missing, or another file)",
    "Nothing found in Resources/ was used. Tell the person; they can check which folder holds this project before restarting "
    "Bandroom (the AI app's server, or the studio) there.",
)
RESOURCES_CHILD = _Child(RESOURCES_READER, "the reader of Resources/", "to read the voicebanks and vocoders in Resources/", _RESOURCES_REPLACED)
SINGING_CHILD = replace(RESOURCES_CHILD, script=SINGING_READER)


def observe_resources(ws: Workspace, store: EventStore, deadline: float, requested: Iterable[str] = ()) -> dict[str, Any]:
    """What the project's ``Resources/`` folder holds for singing, as the Node reader observed it (``resources.mjs``):
    every voicebank and vocoder configuration, with the files each names, and how each ``requested`` folder (a
    lyrics' voice or vocoder) stands, for ``core.resources`` to judge. Only what is inside the folder is read, and no
    link is followed. Of the project ``store`` reads, refused as ``_project_child`` says."""
    done = _project_child(ws, store, deadline, RESOURCES_CHILD, {"requested": list(requested)}, "Reading the voicebanks and vocoders in Resources/ failed")
    return _told(done, RESOURCES_CHILD)


def singing_inputs(ws: Workspace, store: EventStore, deadline: float, configs: dict[str, list[str]]) -> dict[str, Any]:
    """The files one line of lyrics is sung with, as the Node reader read them (``singing.mjs``): each configuration of
    ``configs`` (by role, [folder inside Resources/, file name], as ``core.singing.configs`` gives them for the lyrics),
    with the models it names by SHA-256 and size, its phoneme and language tables and its speakers' vectors, or why
    each could not be read, for ``core.singing`` to judge. Refused as ``_project_child`` says."""
    done = _project_child(ws, store, deadline, SINGING_CHILD, {"configs": configs}, "Reading the voicebank and vocoder files of these lyrics failed")
    return _told(done, SINGING_CHILD)


def singing_model(ws: Workspace, store: EventStore, deadline: float, configs: dict[str, list[str]], name: str, model: tuple[str, str], sha256: str) -> bytes:
    """The bytes of one model a line is sung with (``name``): the file the configuration of role ``model[0]`` in
    ``configs`` names under the key ``model[1]``, read by ``singing.mjs`` and given only when its SHA-256 is ``sha256``,
    the content the line's inputs were made with (``singing_inputs``). VOICE_CHANGED when it is not there as it was, or
    its content is another; otherwise refused as ``_project_child`` says."""
    config, key = model
    job = {"configs": configs, "model": {"config": config, "key": key}, "sha256": sha256}
    done = _project_child(ws, store, deadline, SINGING_CHILD, job, "Reading a model of these lyrics' voicebank or vocoder failed", told=(CHANGED,))
    if done.returncode == CHANGED:
        why = _told(done, SINGING_CHILD)["problem"]
        raise BandroomError(
            "VOICE_CHANGED", f"The {name} model is not the one this line was read with ({why})", where="model",
            hint="Its file changed, or a file on its way, since the line was read. Sing again: it is read as it is now.",
        )
    return done.stdout


WORK = Path(__file__).with_name("work.mjs")
WORK_CONFLICT = 5  # the work's exit status when the events moved on since a write was decided (work.mjs)
WORK_MISSING = 6  # a sung line asked for is not kept
WORK_NOT_WRITTEN = 7  # a write failed before its commit was asked for: nothing was kept


WORK_READ = _Child(
    WORK, "the work's store", "to read and keep the sung lines and mutes kept with the work",
    ("This folder no longer holds the project that was opened here",
     "Nothing was read from or kept in the folder's project now. Tell the person: restarting Bandroom (the AI app's server, or the studio) in that "
     "folder opens it."),
)


def _write(ws: Workspace, store: EventStore, deadline: float, keeps: str, job: dict[str, Any], *, stdin: bytes = b"") -> dict[str, Any] | None:
    """A write of the work (``work.mjs`` store or mute) of ``keeps``, decided at ``job["revision"]``: what it told, or
    None when the events moved on and nothing was kept (to decide again). Certain refusals, where nothing was kept
    (PROJECT_REPLACED, launch failures, NOT_WRITTEN: ENGINE_FAILED), stay apart from a write whose outcome is unknown
    (WORK_UNCONFIRMED, ``_project_child``)."""
    child = replace(WORK_READ, keeps=keeps)
    failed = f"Keeping {keeps} failed"
    done = _project_child(ws, store, deadline, child, job, failed, stdin=stdin, told=(WORK_CONFLICT, WORK_NOT_WRITTEN))
    if done.returncode == WORK_NOT_WRITTEN:
        raise _failure(f"{failed}: nothing was kept")  # what it reported is logged (``_project_child``)
    return None if done.returncode == WORK_CONFLICT else _told(done, child)


def work_look(ws: Workspace, store: EventStore, deadline: float) -> dict[str, Any]:
    """The newest events revision and the newest row id of the sung lines and of the mutes: what a poll compares."""
    # failing as a read does, so a page comparing the two sees the same failure (``work_read``)
    return _told(_project_child(ws, store, deadline, WORK_READ, {"action": "look"}, "Reading the work kept with the song failed"), WORK_READ)


def work_read(ws: Workspace, store: EventStore, deadline: float) -> Work:
    """The work as one read transaction gives it, with the events revision it was read at (``core.vocals.Work``); each
    line's provenance as kept."""
    told = _told(_project_child(ws, store, deadline, WORK_READ, {"action": "read"}, "Reading the work kept with the song failed"), WORK_READ)
    return Work(
        told["revision"], tuple({**row, "provenance": json.loads(row["provenance"])} for row in told["renders"]),
        {(row["kind"], row["key"]): row["muted"] for row in told["mutes"]}, told["changes"],
    )


def render_samples(ws: Workspace, store: EventStore, deadline: float, ids: list[int]) -> dict[int, bytes]:
    """The samples of the kept sung lines ``ids`` (little-endian float32), by id, each checked against the SHA-256 its
    row names; NO_SUCH_RENDER when one is not kept, ENGINE_FAILED when its bytes are not the ones it names."""
    if not ids:
        return {}
    done = _project_child(ws, store, deadline, WORK_READ, {"action": "samples", "renders": ids}, "Reading a sung line kept with the song failed",
                          told=(WORK_MISSING,))
    if done.returncode == WORK_MISSING:
        raise BandroomError("NO_SUCH_RENDER", "A sung line asked for is not kept with this song", where="render", hint="Read the song again.")
    end_of_header = done.stdout.index(b"\n")
    rows = json.loads(done.stdout[:end_of_header])["renders"]
    out, at = {}, end_of_header + 1
    for row in rows:
        data = done.stdout[at:at + row["size"]]
        at += row["size"]
        if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise BandroomError("ENGINE_FAILED", f"The sung line {row['id']} kept with the song is not the one its record names", where="render")
        out[row["id"]] = data
    return out


def keep_render(ws: Workspace, store: EventStore, deadline: float, revision: int, row: dict[str, Any], samples: bytes) -> int | None:
    """Keep a sung line (``core.singing.kept``) decided at events ``revision``: its row id, or None when the events
    moved on meanwhile and nothing was kept; otherwise as ``_write`` says."""
    render = {**row, "provenance": canonical_json(row["provenance"])}
    told = _write(ws, store, deadline, "the sung line", {"action": "store", "revision": revision, "render": render}, stdin=samples)
    return None if told is None else told["render"]


def keep_mutes(ws: Workspace, store: EventStore, deadline: float, revision: int, rows: list[dict[str, Any]]) -> int | None:
    """Keep mute settings (``core.vocals.mute_rows``) decided at events ``revision``, all or none: the newest row id,
    or None when the events moved on meanwhile and nothing was kept; otherwise as ``_write`` says."""
    told = _write(ws, store, deadline, "the mute setting", {"action": "mute", "revision": revision, "mutes": rows})
    return None if told is None else told["mutes"]


class FileCheck:
    """One source observation and its candidates. The helper keeps the decoded banks for this request alone."""

    def __init__(self, process: subprocess.Popen[bytes], deadline: float):
        assert process.stdin and process.stdout
        self.input, self.output = process.stdin, process.stdout
        self.deadline = deadline

    def send(self, message: dict[str, Any], blobs: Iterator[bytes]) -> dict[str, Any]:
        if monotonic() >= self.deadline:
            raise TimeoutError
        header = json_text(message, compact=True).encode("utf-8")
        self.input.write(len(header).to_bytes(4))
        self.input.write(header)
        for data in blobs:
            self.input.write(data)
        self.input.flush()
        row = self.output.readline()
        if not row:
            raise EOFError
        return json.loads(row)

    def check(self, played: Performance, built: ExportResult | None, copies: list[dict[str, Any]]) -> dict[str, Any]:
        midi, schedule = (built.data, built.schedule) if built else (played.midi, played.schedule)
        answer = self.send({"copies": copies, "size": len(midi), "schedule": played.rows(standalone=schedule)},
                           iter((midi,)))
        if size := answer.pop("size", 0):
            data = self.output.read(size)
            if len(data) != size:
                raise EOFError
            answer["data"] = data
        return answer


@contextmanager
def file_check(ws: Workspace, played: Performance, title: str, deadline: float) -> Iterator[tuple[FileCheck, dict[str, Any]]]:
    """A request owns one clock-only receiver comparison. The deadline covers all candidates together."""
    node = _node()
    loaded = _load(ws, played)
    try:
        with subprocess.Popen([node, str(HELPER), "rmidi"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            check = FileCheck(child, deadline)
            stop = Timer(max(0, deadline - monotonic()), child.kill)
            stop.start()
            try:
                header = {**_header(played, loaded), "title": title}
                evidence = check.send(header, (data for _, data in loaded))
                loaded.clear()
                yield check, evidence
            finally:
                try:
                    check.input.close()
                    if child.wait(timeout=max(0, deadline - monotonic())):
                        raise EOFError
                finally:
                    stop.cancel()
                    if child.poll() is None:
                        child.kill()
    except (EOFError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        # Diagnostics stay in the host log, including an earlier operation error on cleanup failure.
        traceback.print_exc()
        why = "ran out of time" if monotonic() >= deadline else "could not finish checking the file"
        raise BandroomError("ENGINE_FAILED", f"The RMIDI check {why}", hint="Check the studio server log. Regular MIDI is independent.") from exc
