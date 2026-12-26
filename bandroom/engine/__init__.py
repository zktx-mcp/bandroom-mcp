"""The studio performance, and what the synthesizer holds over it.

A studio performance is the song as the studio plays it: the file's bytes with their schedule (``export_bytes``: every
message in the order it is sent, timed on the song's time map) and the soundfonts they are played with. It is decided
here, once, from one look at the project's soundfonts in ``Resources/``: each instrument use plays from the soundfont
its instrument keeps in the work (its path and content, SHA-256, as it was chosen), each loaded once with its role (the
default, or an alternate). Every instrument use's bank select and program change carries its binding (``Scheduled.use``).
The numbers sent are the instrument's own, as in the file. The studio's page loads exactly these soundfonts in this
order and plays this schedule; the server's engine run does the same. A performance is known by all of these together
(``Performance.id``).

A use that keeps no soundfont (its sound was chosen while none could be read), or whose soundfont is not there, cannot
be read, or is another file at that path now, binds none and is told with its track (``Performance.lacking``): nothing
is played in its place, so that track's channel messages are not sent to the synthesizer at all (``Performance.rows``).
The studio's Play and the common audio output are refused while such a track is not switched off, and go on without it once
it is (``Performance.withheld``); what the synthesizer holds is read of the tracks that can be played, and says which
cannot; the RMIDI file embeds every track's soundfont, so it waits for all of them. Editing and the MIDI file are not
affected.

What the synthesizer holds is decided by one engine file, the vendored ``spessasynth_core`` the studio plays with.
The host runs that same file in a Node child (``held.mjs`` and its RMIDI observer, started by ``host.run`` and
``host.Exchange``) through the studio's dispatcher on one performance, advancing the clock without making samples, and
hands on what it read in its engine-neutral terms: each selection with the schedule message that made it, and what the
engine holds before the first group and after each one. Completed runs are kept by performance. Which instrument use
each schedule message makes is the performance's (``Held.uses``), read with the run. When there is no run of it (the
engine failed) the answer says so and carries no held state.

The common audio output (``common_audio``) is the one sound the server makes, for an AI that listens and for the
finished song's WAV file (``bandroom.listening``): not another renderer, but the studio's own song processor
(``worklet.js``) run in Node on the same performance, from the song's beginning, as the page runs it at Play.

The host also reads the project's ``Resources/`` folder for the voicebanks and vocoders vocal tracks name
(``observe_resources``: ``resources.mjs``), because their configurations are YAML and its YAML reader is a Node one.
It finds and parses only. What they declare is judged in ``core.resources``. By the same rules it reads the files one
line of lyrics is sung with, and the bytes of each model, for the studio's page, which sings the line in the browser
(``singing_inputs``, ``singing_model``: ``singing.mjs``); what is sung with them is decided in ``core.singing``. The
server sings nothing. Each read is of the project the caller reads: the folder must hold it before the read and after
(``_project_read``).

The work kept beside the events, as it is now and with no history of it (the render each vocal track keeps, what each
was rendered with, each mute setting, and agents' sing requests with their steps while they are of use), is in
the work file, read and written by
the work's own store (``work.mjs``) on the connection the event log opens (``EventStore.work_job``), and only there:
``work_look``, ``work_read``, ``render_samples``, ``render_evidence``, ``keep_render``, ``keep_mutes``, ``ask_sing``,
``sing_step`` and ``sing_steps``. A read gives the events revision it was made at and the work it is of, so its rows
are paired with the state of that revision of that work (``EventStore.state_of``); a write is kept only while the
events are still at the revision it was decided on (None otherwise, to decide again). What the rows mean is decided in
``core.vocals``. The common audio output mixes the lines and applies the mutes in the song processor, as Play does.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from time import monotonic
from typing import TYPE_CHECKING, Any

from bandroom import host
from bandroom.core.events import utc_now
from bandroom.core.exports import CALL_SECONDS
from bandroom.core.held import ALTERNATE, DEFAULT, Bank, Held, Selection
from bandroom.core.state import library_body, state_hash, track_names_by_id
from bandroom.core.vocals import Work
from bandroom.errors import BandroomError
from bandroom.export.automation import holds_mix_level
from bandroom.export.smf import ExportResult, InstrumentUse, Scheduled, export_bytes
from bandroom.host import DbError, HostError, WorkExit
from bandroom.jsonutil import base64_text, canonical_json, json_text
from bandroom.soundfont import Folder, chosen_soundfont, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_name, soundfont_row
from bandroom.workspace import Workspace

if TYPE_CHECKING:
    from bandroom.core.events import EventStore

RATE = 48_000  # the run advances the clock only; the rate sets the frames the schedule maps to, not what is read
TIMEOUT_S = 300
KEPT = 8  # runs kept, by performance
CONTROL_CHANGE = 0xB0  # a controller change's status, its channel in the low four bits


def holds_mix(message: Scheduled) -> bool:
    """Whether a schedule message is a controller change whose value is its track's mix level for that controller
    (``export.automation.holds_mix_level``, from where the build laid it)."""
    return message.data[0] & 0xF0 == CONTROL_CHANGE and holds_mix_level(message.data[1], message.source)


def _engine_file(name: str) -> str:
    """An engine file of the package (``bandroom/engine/<name>``), on this computer's disk."""
    return f"{host.root()}/bandroom/engine/{name}"


@dataclass(frozen=True)
class Performance:
    """The song as the studio performs it: the file's bytes and schedule, the soundfonts they are played with, in the
    order the synthesizer loads them (the default first), the bank each instrument use binds (``bound``), and each use
    whose soundfont cannot be played (``lacking``: its track, the soundfont and why), which binds none."""

    revision: int  # the song's revision the bytes were built from
    midi: bytes
    schedule: tuple[Scheduled, ...]
    banks: tuple[Bank, ...]
    bound: dict[InstrumentUse, str] = field(default_factory=dict, compare=False)
    lacking: tuple[dict[str, Any], ...] = field(default=(), compare=False)

    def binding(self, message: Scheduled) -> str | None:
        """The bank an instrument use's bank select and program change bind (the soundfont the use plays from), by its
        id; None for any other message, and for a use whose soundfont cannot be played."""
        return None if message.use is None else self.bound.get(message.use)

    @property
    def lacking_tracks(self) -> frozenset[int]:
        """The tracks (by id) with a use whose soundfont cannot be played (``lacking``)."""
        return frozenset(entry["track_id"] for entry in self.lacking)

    def withheld(self, muted: Iterable[int] | None = None) -> BandroomError | None:
        """Why this performance cannot be played with the tracks ``muted`` (by id) switched off: a track that is not
        switched off plays a sound whose soundfont cannot be played (``lacking``), named with each such track. None when
        it can: a switched-off track needs nothing, and the rest plays. With ``muted`` None, why an output that embeds
        every track's soundfont (the RMIDI file) cannot be made, which no mute changes."""
        off = set(muted or ())
        affected = [entry for entry in self.lacking if entry["track_id"] not in off]
        if not affected:
            return None
        told = "; ".join(f"{entry['track']}: {entry['message']}" for entry in affected)
        remedy = "the soundfont put back as it was, or the track's sound chosen again (from a soundfont there now)"
        return BandroomError(
            affected[0]["code"], f"Tracks play sounds whose soundfont cannot be played now. {told}", where="tracks",
            hint=(f"Nothing was played or exported. With those tracks switched off (the person's mute in the studio) the rest plays; with {remedy}, they play."
                  if muted is not None else f"Nothing was exported: the file embeds every track's soundfont. With {remedy}, it can be made.")
                 + " Choosing another sound changes the track: that is the person's choice unless they left it to the AI. get_sounds lists the soundfonts there are.",
            affected=affected,
        )

    @property
    def uses(self) -> tuple[InstrumentUse | None, ...]:
        """The instrument use each schedule message makes, by its place in the schedule (None for a message that makes
        none)."""
        return tuple(m.use for m in self.schedule)

    def rows(self, *, standalone: list[Scheduled] | tuple[Scheduled, ...] | None = None) -> list[dict[str, Any]]:
        """The schedule as the dispatcher takes it: each message's tick, seconds, bytes, origin and, for a use's bank
        select and program change, its binding; a channel message of a track whose sound cannot be played
        (``lacking_tracks``) is marked ``lacking``, and the dispatcher does not send it, so nothing is synthesized in
        its place, switched off or not; a controller value that is its track's mix level (``holds_mix``) is marked
        ``mix``, which the studio's song processor reads to play a mix change where the song holds it. A standalone
        schedule has no bindings."""
        off = self.lacking_tracks if standalone is None else frozenset()
        return [
            {"tick": m.tick, "seconds": m.seconds, "data": list(m.data), "origin": m.origin,
             **({"binding": binding} if standalone is None and (binding := self.binding(m)) is not None else {}),
             **({"lacking": True} if m.origin in off and m.data[0] < 0xF0 else {}),
             **({"mix": True} if holds_mix(m) else {})}
            for m in (self.schedule if standalone is None else standalone)
        ]

    @property
    def id(self) -> str:
        digest = hashlib.sha256(self.midi)
        # which values are mix levels is part of what is played: a curve point written where the mix level was, with the
        # same value, sends the same bytes and is the curve's from then on
        digest.update(canonical_json([[m.tick, m.origin, self.binding(m), holds_mix(m)] for m in self.schedule]).encode("utf-8"))
        for bank in self.banks:
            digest.update(b"\n" + canonical_json([bank.id, bank.role]).encode("utf-8"))
        # which tracks cannot be played and why: what the page plays and shows changes with it
        digest.update(b"\n" + canonical_json(list(self.lacking)).encode("utf-8"))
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
    """The song as the studio performs it now; refused when the build refuses. Each instrument use plays from the
    soundfont its instrument keeps (``resource``: the path and content it was chosen from, ``core.tracks``) and from no
    other, whatever the folder holds besides: one that keeps none (chosen while no soundfont could be read) has none to
    play from until its sound is chosen again. Such a use, or one whose soundfont is not there, cannot be read, or is
    another content at that path now (put in its place, or changed while it was read), binds none and is told with its
    track (``lacking``): nothing is played in its place, and the tracks that do not need it stay playable
    (``Performance.withheld``). Only the soundfonts the uses play from are read: another file in the folder, readable
    or not, plays no part in it. The bank the first use chosen without naming a soundfont plays from is the default one
    (the first use's, when none was); the others follow by path."""
    folder = soundfont_folder(ws)  # one look at the soundfonts: every bank is of the same files
    built = _file_bytes(state)
    names = track_names_by_id(state)
    decided: dict[tuple[str, str], Bank | BandroomError] = {}
    bound: dict[InstrumentUse, str] = {}
    lacking: list[dict[str, Any]] = []
    banks: dict[str, Bank] = {}
    first: str | None = None  # the bank of the first use that names no soundfont
    for use in dict.fromkeys(m.use for m in built.schedule if m.use is not None):
        kept = library_body(state, use.instrument).get("resource")
        found: Bank | BandroomError
        if kept is None:
            found = _UNCHOSEN
        else:
            wanted = (kept["soundfont"], kept["sha256"])
            if wanted not in decided:
                try:
                    decided[wanted] = _bank(ws, folder, *wanted)
                except BandroomError as exc:
                    decided[wanted] = exc
            found = decided[wanted]
        if isinstance(found, BandroomError):
            lacking.append({"track": names.get(use.track), "track_id": use.track, "soundfont": kept and kept["soundfont"],
                            "code": found.code, "message": found.message})
            continue
        bound[use] = found.id
        banks.setdefault(found.id, found)
        if first is None and not use.soundfont:
            first = found.id
    default = first if first is not None else next(iter(banks), None)
    ordered = sorted(banks.values(), key=lambda bank: (bank.id != default, bank.soundfont.lower(), bank.sha256))
    return Performance(built.revision, built.data, tuple(built.schedule),
                       tuple(replace(bank, role=DEFAULT if bank.id == default else ALTERNATE) for bank in ordered), bound, tuple(lacking))


# Why a use that keeps no soundfont plays nothing: its sound was chosen while no soundfont could be read, and no file
# found later is taken for it.
_UNCHOSEN = BandroomError(
    "NO_SOUNDFONT", "its sound was chosen while no soundfont could be read, so it has none to play from", where="soundfont",
    hint="Choose the track's sound again once Resources/ holds a soundfont: it is then kept with that soundfont.",
)


def _bank(ws: Workspace, folder: Folder, soundfont: str, sha256: str) -> Bank:
    """The bank of the soundfont at ``soundfont`` as ``folder``'s look found it, checked to be the content ``sha256``:
    SOUNDFONT_MISSING or BAD_SOUNDFONT when it cannot be played, SOUNDFONT_CHANGED when another content is there now.
    Its role is decided by ``performance``."""
    name = soundfont_name(ws, chosen_soundfont(ws, soundfont, folder))
    row = soundfont_row(ws, folder, name)
    if "error" in row:
        raise BandroomError(
            "BAD_SOUNDFONT", f"Soundfont {name} cannot be played: {row['error']}", where="soundfont",
            hint="get_sounds says why. Put a readable .sf2 or .sf3 soundfont there, or choose another sound for the tracks that play from it.",
        )
    digest = soundfont_digest(ws, folder, name)
    if digest != sha256:
        raise BandroomError(
            "SOUNDFONT_CHANGED", f"Resources/{name} is not the file the sound was chosen from: another file was put at that path", where="soundfont",
            hint="The track keeps its sound as chosen; nothing is played in its place. Put the file it was chosen from back, or choose the sound again.",
        )
    return Bank(name, digest, ALTERNATE, str(row.get("name", "")))


_BUILT: dict[str, ExportResult] = {}  # the last build, by the state it is of (``state_hash``)


def _file_bytes(state: dict[str, Any]) -> ExportResult:
    """The file's bytes and schedule. The same state gives the same bytes, so the last build is kept by the state it
    is of, and a performance decided again on every poll costs no build: a state of another work at the same revision
    (a backup restored, a new draft) is another state."""
    key = state_hash(state)
    if key not in _BUILT:
        built = export_bytes(state)
        _BUILT.clear()
        _BUILT[key] = built
    return _BUILT[key]


_RUNS: dict[str, Held] = {}


async def held(ws: Workspace, state: dict[str, Any], decided: Performance | BandroomError | None = None, *, deadline: float | None = None) -> Held:
    """What the engine holds over the song as the studio performs it now: over ``decided``, the caller's decision
    from this state (a performance, or why there is none), or else over the performance decided here, once. It runs
    that performance and no other: a soundfont whose content is no longer the one the performance names makes no
    other performance; it is said to be unavailable, and the next decision is made afresh for every reader at once.
    A run not kept is made within ``deadline`` (a tool call's: ``exports.call_deadline``), or ``TIMEOUT_S`` without
    one (the studio's). A track whose sound cannot be played sends the synthesizer nothing (``Performance.rows``), so
    nothing is held of it: the held state says which tracks those are and why (``Held.lacking``), and holds the rest."""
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
        # the same bytes and bindings: the same run, with the uses and tracks the performance names now
        return replace(kept, revision=played.revision, uses=played.uses, lacking=played.lacking)
    try:
        loaded = _load(ws, played)
    except BandroomError as exc:
        return _failed(played, exc, refuses=True)
    result = await _run(played, loaded, deadline)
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
    not made. The tracks the performance cannot play are its own, run or not: they are still told (``Held.lacking``)."""
    return Held(ran.revision, ran.id, ran.banks, unavailable=why.to_dict(), refused=why.to_dict() if refuses else None, lacking=ran.lacking)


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


def _reported(what: str, status: int | None, stderr: str | None) -> None:
    """All a Node child wrote about how it ended (its first failure, and any cleanup that failed after it), whole, to
    this process's own log only, never into an answer, which can reach an AI app and can hold this computer's paths."""
    logging.getLogger(__name__).error("%s (exit status %s): %s", what, status, (stderr or "").strip())


def _engine_failed(message: str, done: host.Ran) -> BandroomError:
    """ENGINE_FAILED for an engine run that ended with an error, what it reported logged (``_reported``)."""
    _reported(message, done.status, done.stderr)
    return _failure(message)


def _failure(message: str) -> BandroomError:
    return BandroomError("ENGINE_FAILED", message, hint="What the engine reported is in Bandroom's log on this computer. Editing and the MIDI file do not need the engine.")


def _launch_failed(what: str, exc: BaseException) -> BandroomError:
    """ENGINE_FAILED for an engine child that could not be started: why goes to the log only."""
    logging.getLogger(__name__).error("%s could not be started", what, exc_info=exc)
    return BandroomError("ENGINE_FAILED", f"{what} could not be started", hint="What went wrong is in Bandroom's log on this computer.")


def _header(ran: Performance, loaded: list[tuple[Bank, bytes]]) -> dict[str, Any]:
    return {"rate": RATE, "schedule": ran.rows(), "banks": [{"id": bank.id, "role": bank.role, "sha256": bank.sha256, "size": len(data)} for bank, data in loaded]}


def _time_left(deadline: float, what: str = "the synthesizer engine") -> float:
    """The seconds an engine run started now has before a tool call's ``deadline`` (``exports.call_deadline``), the
    one decision every engine run of a call is started by: ENGINE_FAILED, naming ``what`` was to run, when none are
    left, so none is started."""
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise BandroomError("ENGINE_FAILED", f"No time was left in this call to run {what}")
    return seconds


async def _run(ran: Performance, loaded: list[tuple[Bank, bytes]], deadline: float | None) -> Held:
    """The engine run over ``ran``, given the time left before ``deadline`` as it is started (``_time_left``;
    ``TIMEOUT_S`` without one)."""

    def without(why: BandroomError) -> Held:
        return _failed(ran, why)

    try:
        stdin = b"".join([json_text(_header(ran, loaded)).encode("utf-8"), b"\n", *(data for _, data in loaded)])
        seconds = TIMEOUT_S if deadline is None else _time_left(deadline)
    except BandroomError as exc:
        return without(exc)
    try:
        done = await host.run([host.node(), _engine_file("held.mjs")], input=stdin, timeout=seconds)
    except OSError as exc:
        return without(_launch_failed("The synthesizer engine", exc))
    if done.timed_out:
        return without(BandroomError("ENGINE_FAILED", f"The synthesizer engine did not finish the song in the {seconds:.0f} seconds it had"))
    if done.status != 0:
        return without(_engine_failed("The synthesizer engine failed on this song", done))
    run = json.loads(done.stdout)
    start = (run["start"]["song"], dict(enumerate(run["start"]["parts"])))
    selections = tuple(Selection(row["index"], row["tick"], row["part"], row["cause"], row["sound"], row["request"], row["system"],
                                 row["binding"], row["test"], row["term"], row["ground"]) for row in run["selections"])
    return Held(ran.revision, ran.id, ran.banks, start, _states(start, run["groups"]), selections, ran.uses, lacking=ran.lacking)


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


async def common_audio(ws: Workspace, played: Performance, start: float, end: float, *,
                 sung: Iterable[tuple[dict[str, Any], bytes]] = (), mute: dict[str, list[Any]] | None = None) -> tuple[int, bytes, list[int]]:
    """The common audio output of ``played`` from ``start`` to ``end`` seconds on the song's time map: the stereo output
    of the studio's own song processor (``held.mjs audio``), playing the song from its beginning as the page does at
    Play, at ``RATE``, rendered in whole render quanta and cut to those seconds, which its dispatcher turns into frames;
    it ends where the song's last group is delivered, whatever is asked after it. ``sung``: the sung lines it mixes,
    each {id, sha256, track, seconds, rate, samples, volume, pan} with its samples (little-endian float32); ``mute``:
    the ids of the tracks switched off ({origins}), instrument and vocal. Its frame count, its samples, interleaved 32-bit
    floats, and the vocal tracks (by id) whose line the processor's mix added something to in those frames (``audio.mjs``).
    Refused when a bank is no longer the one the performance names (SOUNDFONT_CHANGED), or when the engine cannot be
    started, fails or has not ended within its bound (ENGINE_FAILED). The bound is ``TIMEOUT_S`` for starting the run
    and loading its banks, plus the seconds it renders, which start at the song's beginning whatever ``start`` is: it
    grows with what is asked, so no song is refused for its length, and only keeps a run that does not end from holding
    its caller for ever. Reaching it says that the run had not ended by then, not why."""
    loaded = _load(ws, played)
    lines = list(sung)
    header = {**_header(played, loaded), "performance": played.id, "start": start, "end": end,
              "vocals": [{**line, "size": len(data)} for line, data in lines], "mute": mute or {"origins": []}}
    stdin = b"".join([json_text(header).encode("utf-8"), b"\n", *(data for _, data in loaded), *(data for _, data in lines)])
    seconds = TIMEOUT_S + end
    try:
        done = await host.run([host.node(), _engine_file("held.mjs"), "audio"], input=stdin, timeout=seconds)
    except OSError as exc:
        raise _launch_failed("The synthesizer engine", exc) from exc
    if done.timed_out:
        raise BandroomError("ENGINE_FAILED", f"The synthesizer engine had not ended the song processor's output in the {seconds:.0f} seconds it had",
                            hint="Nothing was made of it. Ask again; if it happens again, tell the person.")
    if done.status != 0:
        raise _engine_failed("The synthesizer engine could not play the requested bars", done)
    end_of_header = done.stdout.index(b"\n")
    made = json.loads(done.stdout[:end_of_header])
    samples = done.stdout[end_of_header + 1:]
    if len(samples) != made["frames"] * 2 * 4:
        raise BandroomError("ENGINE_FAILED", "The synthesizer engine's audio was cut short")
    return made["frames"], samples, made["sung"]


# --- the readers of Resources/ (resources.mjs, singing.mjs) -----------------------------------------------------------


def _project_read(ws: Workspace, store: EventStore, deadline: float, reader: str, job: dict[str, Any], what: str, failed: str) -> Any:
    """One job of the reader ``reader`` (``host.engine_read``) on the project ``store`` reads: the folder must hold it
    before the read and again before what was read is used (``EventStore.project_here``: PROJECT_REPLACED otherwise,
    and nothing read is used). ENGINE_FAILED when no time is left in the call (``_time_left``, ``what`` names it) or the
    read fails (``failed`` says what; why goes to the log only)."""
    _time_left(deadline, what)
    store.project_here()
    try:
        told = host.engine_read(reader, {"root": str(ws.root), **job})
    except (OSError, HostError) as exc:
        logging.getLogger(__name__).error("%s", failed, exc_info=exc)
        raise BandroomError("ENGINE_FAILED", failed, hint="What went wrong is in Bandroom's log on this computer.") from exc
    store.project_here()
    return told


def observe_resources(ws: Workspace, store: EventStore, deadline: float, requested: Iterable[str] = ()) -> dict[str, Any]:
    """What the project's ``Resources/`` folder holds for singing, as the Node reader observed it (``resources.mjs``):
    every voicebank and vocoder configuration, with the files each names, and how each ``requested`` folder (a
    lyrics' voice or vocoder) stands, for ``core.resources`` to judge. Only what is inside the folder is read, and no
    link is followed. Of the project ``store`` reads, refused as ``_project_read`` says."""
    return _project_read(ws, store, deadline, "resources", {"requested": list(requested)}, "the reader of Resources/",
                         "Reading the voicebanks and vocoders in Resources/ failed")


def singing_inputs(ws: Workspace, store: EventStore, deadline: float, configs: dict[str, list[str]], *,
                   dictionaries: dict[str, list[str]] | None = None, lexicons: dict[str, str] | None = None,
                   words: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """The files one line of lyrics is sung with, as the Node reader read them (``singing.mjs``): each configuration of
    ``configs`` (by role, [folder inside Resources/, file name], as ``core.singing.configs`` gives them for the lyrics),
    with the models it names by SHA-256 and size, its phoneme and language tables and its speakers' vectors; each
    phoneme dictionary of ``dictionaries`` (by language, [folder, file]) with its entries and symbols; and each lexicon
    of ``lexicons`` (by language, its path inside Resources/) with the pronunciations it gives of that language's
    ``words``; or why each could not be read, for ``core.singing`` to judge (``core.singing.inputs`` gives all three).
    Refused as ``_project_read`` says."""
    job = {"configs": configs, "dictionaries": dictionaries or {}, "lexicons": lexicons or {}, "words": words or {}}
    return _project_read(ws, store, deadline, "singing", job, "the reader of Resources/", "Reading the voicebank and vocoder files of these lyrics failed")


def singing_model(ws: Workspace, store: EventStore, deadline: float, configs: dict[str, list[str]], name: str, model: tuple[str, str], sha256: str) -> bytes:
    """The bytes of one model a line is sung with (``name``): the file the configuration of role ``model[0]`` in
    ``configs`` names under the key ``model[1]``, read by ``singing.mjs`` and given only when its SHA-256 is ``sha256``,
    the content the line's inputs were made with (``singing_inputs``). VOICE_CHANGED when it is not there as it was, or
    its content is another; otherwise refused as ``_project_read`` says."""
    config, key = model
    job = {"configs": configs, "model": {"config": config, "key": key}, "sha256": sha256}
    told = _project_read(ws, store, deadline, "singing", job, "the reader of Resources/", "Reading a model of these lyrics' voicebank or vocoder failed")
    if isinstance(told, dict):
        raise BandroomError(
            "VOICE_CHANGED", f"The {name} model is not the one this line was read with ({told['problem']})", where="model",
            hint="Its file changed, or a file on its way, since the line was read. Sing again: it is read as it is now.",
        )
    return told


# --- the work kept with the song (work.mjs) ----------------------------------------------------------------------------

WORK_CONFLICT = 5  # the work's store's outcome when the events moved on since a write was decided (work.mjs)
WORK_MISSING = 6  # a sung phrase or sing request asked for is not kept
WORK_NOT_WRITTEN = 7  # a write failed before its commit was asked for: nothing was kept
WORK_TAKEN = 8  # a sing request's step is not open: one it needs is missing, or one it excludes was kept


def _unconfirmed(keeps: str, cause: str) -> BandroomError:
    """A write whose outcome is not known: it may have been kept. Not a refusal."""
    return BandroomError("WORK_UNCONFIRMED", f"It is not known whether {keeps} was kept: {cause}", where="work",
                         hint="Read the song again to see what is kept before doing it again. What went wrong is in Bandroom's log on this computer.")


def _work(store: EventStore, deadline: float, job: dict[str, Any], failed: str, *, keeps: str | None = None, data: bytes | None = None,
          told: tuple[int, ...] = ()) -> tuple[Any, int | None]:
    """One action of the work's own store on the work ``store`` reads (``EventStore.work_job``): (what it told, None),
    or (None, the outcome) for an outcome in ``told``. ENGINE_FAILED when no time is left in the call (``_time_left``)
    or it fails otherwise (``failed`` says what; the store logs why), but for a write (``keeps``), which may have been
    kept by then unless it says nothing was: WORK_UNCONFIRMED."""
    _time_left(deadline, "the work's store")
    try:
        return store.work_job(job, data), None
    except WorkExit as exc:
        if exc.status in told:
            return None, exc.status
        if keeps and exc.status != WORK_NOT_WRITTEN:
            raise _unconfirmed(keeps, failed) from exc
        raise _failure(f"{failed}: nothing was kept" if keeps else failed) from exc
    except (DbError, HostError) as exc:
        logging.getLogger(__name__).error("%s", failed, exc_info=exc)
        if keeps:
            raise _unconfirmed(keeps, failed) from exc
        raise _failure(failed) from exc


def _write(store: EventStore, deadline: float, keeps: str, job: dict[str, Any], *, data: bytes | None = None) -> dict[str, Any] | None:
    """A write of the work (``work.mjs`` store, mute, ask or step) of ``keeps``, decided at the events revision it names
    (in ``job``, or for a store in the header in ``data``): what it told, or None when the events moved on and nothing
    was kept (to decide again). Certain refusals, where nothing was kept (PROJECT_REPLACED, WORK_REPLACED, NOT_WRITTEN:
    ENGINE_FAILED; a request's step not open: SING_REQUEST_TAKEN; a request not kept: NO_SUCH_REQUEST), stay apart
    from a write whose outcome is unknown (WORK_UNCONFIRMED, ``_work``)."""
    failed = f"Keeping {keeps} failed"
    told, outcome = _work(store, deadline, job, failed, keeps=keeps, data=data, told=(WORK_CONFLICT, WORK_TAKEN, WORK_MISSING))
    if outcome == WORK_TAKEN:
        raise BandroomError("SING_REQUEST_TAKEN", f"{failed}: that sing request was already claimed, withdrawn or finished, or not yet claimed",
                            where="request", hint="Nothing was kept. Read the song again: it gives the newest sing request of each vocal track.")
    if outcome == WORK_MISSING:
        raise BandroomError("NO_SUCH_REQUEST", f"{failed}: no such sing request is kept with this song", where="request",
                            hint="Nothing was kept. Read the song again.")
    return None if outcome == WORK_CONFLICT else told


def work_look(ws: Workspace, store: EventStore, deadline: float) -> dict[str, Any]:
    """The newest events revision and the newest row id of the renders, the mutes and the sing requests and their
    steps (a row put in place of another has a new id): what a poll compares."""
    # failing as a read does, so a page comparing the two sees the same failure (``work_read``)
    return _work(store, deadline, {"action": "look"}, "Reading the work kept with the song failed")[0]


def _steps(steps: dict[str, Any]) -> dict[str, Any]:
    return {step: {"detail": json.loads(kept["detail"]), "made": kept["made"]} for step, kept in steps.items()}


def work_read(ws: Workspace, store: EventStore, deadline: float) -> Work:
    """The work as one read transaction gives it, with the events revision it was read at and the work it is of
    (``core.vocals.Work``): the render of each vocal track (its row, without what it was made with), what each was
    rendered with, each mute setting, and the newest sing request of each vocal track with its steps, each by track id."""
    told = _work(store, deadline, {"action": "read"}, "Reading the work kept with the song failed")[0]
    known: dict[int, dict[str, str]] = {}
    for row in told["known"]:
        known.setdefault(row["track"], {})[row["fact"]] = row["value"]
    return Work(
        told["revision"], tuple(told["renders"]),
        {row["track"]: bool(row["muted"]) for row in told["mutes"]}, told["changes"],
        tuple({**row, "steps": _steps(row["steps"])} for row in told["requests"]), store.work.id if store.work else None, known,
    )


def render_evidence(ws: Workspace, store: EventStore, deadline: float, render: int) -> dict[str, Any]:
    """What the kept render ``render`` was made with, phrase by phrase (its evidence, ``core.singing.kept``);
    NO_SUCH_RENDER when it is not kept (``_not_kept``)."""
    told, outcome = _work(store, deadline, {"action": "evidence", "renders": [render]}, "Reading a vocal render kept with the song failed", told=(WORK_MISSING,))
    if outcome == WORK_MISSING:
        raise _not_kept()
    return json.loads(told["renders"][0]["evidence"])


def _not_kept() -> BandroomError:
    """A render read by its id that is not kept: read by an id a read of the work gave, another render of its track
    took its place since, or the track was deleted (the work is read again, never taken as another render)."""
    return BandroomError("NO_SUCH_RENDER", "A vocal render asked for is not kept with this song: another render of its track took its place since "
                         "the song was read, its track was deleted, or none has that id", where="render",
                         hint="Nothing of it was given. Ask again: the render each vocal track keeps then is read.")


def render_samples(ws: Workspace, store: EventStore, deadline: float, ids: list[int]) -> dict[int, tuple[str, bytes]]:
    """The kept renders ``ids``, by id: the SHA-256 each row names, with its samples (little-endian float32), checked
    to be the ones it names; NO_SUCH_RENDER when one is not kept (``_not_kept``), ENGINE_FAILED when its bytes are not
    the ones it names."""
    if not ids:
        return {}
    told, outcome = _work(store, deadline, {"action": "samples", "renders": ids}, "Reading a sung line kept with the song failed", told=(WORK_MISSING,))
    if outcome == WORK_MISSING:
        raise _not_kept()
    rows, data = told
    out, at = {}, 0
    for row in rows["renders"]:
        samples = data[at:at + row["size"]]
        at += row["size"]
        if len(samples) != row["size"] or hashlib.sha256(samples).hexdigest() != row["sha256"]:
            raise BandroomError("ENGINE_FAILED", f"The sung line {row['id']} kept with the song is not the one its record names", where="render")
        out[row["id"]] = (row["sha256"], samples)
    return out


def keep_render(ws: Workspace, store: EventStore, deadline: float, revision: int, row: dict[str, Any], samples: bytes,
                finished: dict[str, Any] | None = None) -> int | None:
    """Keep a vocal render (``core.singing.kept``: its row and its waveform's samples) decided at events ``revision``,
    in place of the one its vocal track kept, with what it was rendered with (the row's ``known``) in place of the
    track's facts of the same names, and with it, in the same write, when ``finished`` ({request, detail, made}) is
    given, that claimed sing request's finished step: its id, or None when the events moved on meanwhile (a track
    deleted since included) and nothing was kept; otherwise as ``_write`` says. Its row, of any size, goes with the samples as the store's input (one line
    of JSON, then the samples)."""
    header: dict[str, Any] = {"revision": revision, "render": {**row, "provenance": canonical_json(row["provenance"]), "evidence": canonical_json(row["evidence"])}}
    if finished is not None:
        header["finished"] = {**finished, "detail": canonical_json(finished["detail"])}
    told = _write(store, deadline, "the vocal render", {"action": "store"}, data=json_text(header, compact=True).encode("utf-8") + b"\n" + samples)
    return None if told is None else told["render"]


def ask_sing(ws: Workspace, store: EventStore, deadline: float, revision: int, request: dict[str, Any]) -> int | None:
    """Keep an agent's sing request ({track: the vocal track's id, input, agent, made}) decided at events
    ``revision``: its id, or None when the events moved on meanwhile and nothing was kept; otherwise as ``_write``
    says. With it, the other requests of its track are let go but those a call may still wait for (made less than
    ``CALL_SECONDS`` ago) and the track's newest claimed one while it is not finished (``work.mjs`` ask)."""
    job = {"action": "ask", "revision": revision, "before": utc_now(before=CALL_SECONDS), "request": request}
    told = _write(store, deadline, "the sing request", job)
    return None if told is None else told["request"]


def sing_step(ws: Workspace, store: EventStore, deadline: float, request: int, step: str, detail: dict[str, Any], made: str, *,
              needs: tuple[str, ...] = (), unless: tuple[str, ...] = ()) -> int:
    """Keep ``step`` of sing ``request`` with its ``detail``, only when the request has every step of ``needs`` and none
    of ``unless``, decided in the write itself (SING_REQUEST_TAKEN otherwise): its id; otherwise as ``_write`` says."""
    job = {"action": "step", "request": request, "step": step, "detail": canonical_json(detail), "made": made,
           "needs": list(needs), "unless": list(unless)}
    told = _write(store, deadline, f"the sing request's {step} step", job)
    assert told is not None  # a step is not decided against the events revision
    return told["step"]


def sing_steps(ws: Workspace, store: EventStore, deadline: float, request: int) -> dict[str, Any]:
    """Sing ``request`` as kept ({request: {id, track, input, agent, made, revision}, steps: {step: {detail, made}}});
    NO_SUCH_REQUEST when it is not kept."""
    told, outcome = _work(store, deadline, {"action": "steps", "request": request}, "Reading a sing request failed", told=(WORK_MISSING,))
    if outcome == WORK_MISSING:
        raise BandroomError("NO_SUCH_REQUEST", "No such sing request is kept with this song", where="request", hint="Read the song again.")
    return {"request": told["request"], "steps": _steps(told["steps"])}


def keep_mutes(ws: Workspace, store: EventStore, deadline: float, revision: int, rows: list[dict[str, Any]]) -> int | None:
    """Keep mute settings (``core.vocals.mute_rows``) decided at events ``revision``, all or none: the newest row id,
    or None when the events moved on meanwhile and nothing was kept; otherwise as ``_write`` says."""
    told = _write(store, deadline, "the mute setting", {"action": "mute", "revision": revision, "mutes": rows})
    return None if told is None else told["mutes"]


# --- the RMIDI check (held.mjs rmidi) -----------------------------------------------------------------------------------


class FileCheck:
    """One source observation and its candidates, exchanged in turns with the engine child (``host.Exchange``), each
    turn within what is left of the request's ``deadline``. The child keeps the decoded banks for this request alone."""

    def __init__(self, child: host.Exchange, deadline: float):
        self.child = child
        self.deadline = deadline

    def _left(self) -> float:
        seconds = self.deadline - monotonic()
        if seconds <= 0:
            raise TimeoutError
        return seconds

    async def send(self, message: dict[str, Any], blobs: Iterator[bytes]) -> dict[str, Any]:
        header = json_text(message, compact=True).encode("utf-8")
        await self.child.write(b"".join([len(header).to_bytes(4), header, *blobs]), self._left())
        row = await self.child.readline(self._left())
        if not row:
            raise EOFError
        return json.loads(row)

    async def check(self, played: Performance, built: ExportResult | None, copies: list[dict[str, Any]]) -> dict[str, Any]:
        midi, schedule = (built.data, built.schedule) if built else (played.midi, played.schedule)
        answer = await self.send({"copies": copies, "size": len(midi), "schedule": played.rows(standalone=schedule)},
                                 iter((midi,)))
        if size := answer.pop("size", 0):
            data = await self.child.read(size, self._left())
            if len(data) != size:
                raise EOFError
            answer["data"] = data
        return answer


@asynccontextmanager
async def file_check(ws: Workspace, played: Performance, title: str, deadline: float) -> AsyncIterator[tuple[FileCheck, dict[str, Any]]]:
    """A request owns one clock-only receiver comparison. The deadline covers all candidates together."""
    loaded = _load(ws, played)
    try:
        child = host.Exchange([host.node(), _engine_file("held.mjs"), "rmidi"])
        try:
            check = FileCheck(child, deadline)
            header = {**_header(played, loaded), "title": title}
            evidence = await check.send(header, (data for _, data in loaded))
            loaded.clear()
            yield check, evidence
            status, stderr = await child.close(max(0.0, deadline - monotonic()))
            if status != 0:
                _reported("The RMIDI check", status, stderr)
                raise EOFError
        finally:
            child.kill()
    except (EOFError, OSError, ValueError, HostError) as exc:
        # Diagnostics stay in the host log, including an earlier operation error on cleanup failure.
        logging.getLogger(__name__).error("The RMIDI check failed", exc_info=exc)
        why = "ran out of time" if monotonic() >= deadline else "could not finish checking the file"
        raise BandroomError("ENGINE_FAILED", f"The RMIDI check {why}", hint="Check the studio server log. Regular MIDI is independent.") from exc
