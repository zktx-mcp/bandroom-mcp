"""The studio performance, and what the synthesizer holds over it.

A studio performance is the song as the studio plays it: the file's bytes with their schedule (``export_bytes``: every
message in the order it is sent, timed on the song's time map), what the song asks of the synthesizer that no message
carries (the bends of single keys, a reverb only it has and its own settings), and the soundfonts they are played with. It is decided here, once, from one look at the project's soundfonts in ``resources/``: each instrument use plays from the soundfont
its instrument keeps in the work (its path and content, SHA-256, as it was chosen), each loaded once with its role (the
default, or an alternate). Every instrument use's bank select and program change carries its binding (``Scheduled.use``),
and the program change of a drum kit chosen by its program says that it is one: no bank number of GM2 or XG does.
The numbers sent are the instrument's own, as in the file. The studio's page loads exactly these soundfonts in this
order and plays this schedule; the server's engine run does the same. A performance is known by all of these together
(``Performance.id``).

A use that keeps no soundfont (its sound was chosen while none could be read), or whose soundfont is not there, cannot
be read, or is another file at that path now, binds none and is told with its track (``Performance.lacking``). The
synthesizer would put a sound of its own in its place, so the messages that make the use are marked
(``Performance.rows``), and the notes that depend on them are found as the synthesizer decides them, whichever track
plays them (``dispatcher.js`` ``Lacking``): tracks can share a channel, and a use of one can sound the notes of another.
The studio's Play and the common audio output are refused while a track with such notes is not switched off, and go on
without it once it is (``Performance.withheld``); everything else on the channel is sent as it is. Only a run of the
engine tells whose notes those are: without one nothing is taken for them, and both wait for it unless every instrument
track is switched off. The RMIDI file embeds every track's soundfont, so it waits for all of them. Editing and the MIDI
file are not affected.

What the synthesizer holds is decided by one engine file, the vendored ``spessasynth_core`` the studio plays with.
The host runs that same file in a Node child (``held.mjs`` and its RMIDI observer, started by ``host.run`` and
``host.Exchange``) through the studio's dispatcher on one performance, advancing the clock without making samples, and
hands on what it read in its engine-neutral terms: each selection with the schedule message that made it, and what the
engine holds before the first group and after each one. Completed runs are kept by performance. When there is no run of
it (the engine failed) the answer says so and carries no held state.

The common audio output (``common_audio``) is the one sound the server makes, for an AI that listens and for the
finished song's WAV file (``bandroom.listening``): not another renderer, but the studio's own song processor
(``worklet.js``) run in Node on the same performance, from the song's beginning, as the page runs it at Play.

The host also reads the project's ``resources/`` folder for the voicebanks and vocoders vocal tracks name
(``observe_resources``: ``resources.mjs``), because their configurations are YAML and its YAML reader is a Node one.
It finds and parses only. What they declare is judged in ``core.resources``. A vocal track is sung by the singing engine
(``engine.vocal``), which reads the files it sings with itself.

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
from functools import cached_property
from time import monotonic
from typing import TYPE_CHECKING, Any

from bandroom import host
from bandroom.core.events import utc_now
from bandroom.core.exports import CALL_SECONDS
from bandroom.core.held import ALTERNATE, DEFAULT, Bank, Held, KeySource, Selection
from bandroom.core.resources import voice_type
from bandroom.core.sounds import Keys, Sound
from bandroom.core.state import chosen_kit, library_body, track_names_by_id
from bandroom.core.vocals import Work
from bandroom.engine import vocal
from bandroom.errors import BandroomError
from bandroom.export.automation import MIX_SOURCE
from bandroom.export.smf import Beside, ExportResult, InstrumentUse, OwnMessage, Scheduled, Setup, SynthesizerChange, last_build
from bandroom.export.synthesizer import synthesizer_settings
from bandroom.host import DbError, HostError, WorkExit
from bandroom.jsonutil import base64_text, canonical_json, json_text
from bandroom.midi.numbers import CHANNELS
from bandroom.soundfont import Folder, chosen_soundfont, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_name, soundfont_row
from bandroom.workspace import Workspace

if TYPE_CHECKING:
    from bandroom.core.events import EventStore

RATE = 48_000  # the run advances the clock only; the rate sets the frames the schedule maps to, not what is read
TIMEOUT_S = 300
KEPT = 8  # runs kept, by performance
PROGRAM_CHANGE = 0xC0  # a message's status, its channel in the low four bits


def holds_mix(message: Scheduled) -> bool:
    """Whether a schedule message is a controller change whose value is its track's mix level for that controller: the
    value that moves with the track's mix and with nothing else (``export.automation.MIX_SOURCE``)."""
    return message.source == MIX_SOURCE


def _engine_file(name: str) -> str:
    """An engine file of the package (``bandroom/engine/<name>``), on this computer's disk."""
    return f"{host.root()}/bandroom/engine/{name}"


@dataclass(frozen=True)
class Performance:
    """The song as the studio performs it: the file's bytes and schedule, the soundfonts they are played with, in the
    order the synthesizer loads them (the default first), the bank each instrument use binds (``bound``), each use
    whose soundfont cannot be played (``lacking``: its track, the soundfont and why; the uses themselves, in the same
    order, are ``unbound``), which binds none, how many channels the synthesizer has for it and where each track's mix is
    held at its start, and what the synthesizer plays that the file does not have: what goes beside the messages and its
    own settings (``ExportResult``)."""

    revision: int  # the song's revision the bytes were built from
    midi: bytes
    schedule: tuple[Scheduled, ...]
    banks: tuple[Bank, ...]
    bound: dict[InstrumentUse, str] = field(default_factory=dict, compare=False)
    kits: frozenset[InstrumentUse] = field(default_factory=frozenset, compare=False)  # the uses that play a drum kit by its program alone
    lacking: tuple[dict[str, Any], ...] = field(default=(), compare=False)
    beside: tuple[Beside, ...] = ()
    synthesizer: dict[str, dict[str, Any]] = field(default_factory=lambda: synthesizer_settings(None, {}))
    not_in_file: tuple[str, ...] = field(default=(), compare=False)  # those two as a file's reply names them (``ExportResult``)
    end: tuple[int, float] = (0, 0.0)  # where the song ends, in ticks and seconds, whatever its tracks' ends are (``ExportResult``)
    channels: int = CHANNELS  # how many channels the synthesizer has (``ExportResult.channels``)
    setups: tuple[Setup, ...] = ()  # where each track's mix is held at the start (``ExportResult.setups``)
    unbound: tuple[InstrumentUse, ...] = field(default=(), compare=False)
    names: dict[int, str] = field(default_factory=dict, compare=False)  # each track's name, by its id

    def binding(self, message: Scheduled) -> str | None:
        """The bank an instrument use's bank select and program change bind (the soundfont the use plays from), by its
        id; None for any other message, and for a use whose soundfont cannot be played."""
        if message.use is None:
            return None
        binding = self.bound.get(message.use)
        # A binding replaces numeric LSB comparison in Core. An embedded DLS bank uses the file's own LSB.
        if binding and self.banks and self.banks[0].id == binding and self.banks[0].soundfont.lower().endswith(".dls"):
            return None
        return binding

    def soundfont_differences(self, selections: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        """Compare each declared soundfont with the receiver's actual choice at that delivery, even within one tick."""
        by_index = {}
        for row in selections:
            by_index.setdefault(row["index"], []).append(row)
        names = {bank.id: bank.soundfont for bank in self.banks}
        for i, message in enumerate(self.schedule):
            if message.use is None or message.data[0] & 0xf0 != PROGRAM_CHANGE:
                continue
            wanted = self.bound.get(message.use)
            if wanted is None:  # unavailable resources are reported separately, with the affected notes
                continue
            for row in by_index.get(i, [{}]):
                sound = row.get("sound") or {}
                selected = sound.get("bank_id")
                # A source-bound DLS selection can resolve to a different variation of that same bank.
                variation = {}
                if selected == wanted and names[wanted].lower().endswith(".dls") and row["request"]["bank_lsb"] != sound["bank_lsb"]:
                    variation = {"requested_lsb": row["request"]["bank_lsb"], "selected_lsb": sound["bank_lsb"]}
                if selected != wanted or variation:
                    yield {"index": i, "requested": names[wanted], "selected": names.get(selected), **variation,
                           **{key: row[key] for key in ("part", "system") if key in row}}

    def kit(self, message: Scheduled) -> bool:
        """Whether a message is the program change of a use that plays a drum kit by its program alone (``kits``). Its
        bytes cannot say so in GM2 and XG, which ask for drums by a bank number."""
        return message.use in self.kits and message.data[0] & 0xF0 == PROGRAM_CHANGE

    def withheld(self, muted: Iterable[int] | None = None, needs: Iterable[tuple[int, int]] | None = None) -> BandroomError | None:
        """Why this performance cannot be played with the tracks ``muted`` (by id) switched off: a track that is not
        switched off has notes that need a sound whose soundfont cannot be played (``needs``: ``Held.needs``), whichever
        track selects it. None when it can: a switched-off track needs nothing, and the rest plays. With ``needs`` None
        the engine has not told whose notes they are, so any instrument track that is not switched off may have some.
        With ``muted`` None, why an output that embeds every track's soundfont (the RMIDI file) cannot be made, which no
        mute changes."""
        embedded, told_of, off = muted is None, needs is not None, set(muted or ())
        needing = {n: sorted(self.names.get(track, str(track)) for use, track in needs or () if use == n and track not in off) for n in range(len(self.lacking))}
        if embedded:
            affected = list(self.lacking)
        elif told_of:
            affected = [{**entry, "needed_by": needing[n]} for n, entry in enumerate(self.lacking) if needing[n]]
        else:
            on = {message.origin for message in self.schedule} - off - {None}  # every instrument track sends something
            affected = [{**entry, "needed_by": None} for entry in self.lacking] if on else []
        if not affected:
            return None

        def told(entry: dict[str, Any]) -> str:
            by = [name for name in entry.get("needed_by") or [] if name != entry["track"]]
            return f"{entry['track']}: {entry['message']}" + (f" (notes of {', '.join(by)} play with it)" if by else "")

        unread = "" if embedded or told_of else ". The engine's read of the song failed, so whose notes need them is not known"
        remedy = "the soundfont put back as it was, or the track's sound chosen again (from a soundfont there now)"
        if embedded:
            hint = f"Nothing was exported: the file embeds every track's soundfont. With {remedy}, it can be made."
        elif told_of:
            hint = f"Nothing was played or exported. With the tracks whose notes need it (needed_by) switched off (the person's mute in the studio) the rest plays; with {remedy}, they play."
        else:
            hint = (f"Nothing was played or exported. Read the song again (load the studio's page again, or ask again): once the engine has read it, it says whose notes need the sound. With {remedy}, "
                    "or with every instrument track switched off (the person's mute in the studio), that read is not needed.")
        return BandroomError(
            affected[0]["code"], f"Tracks play sounds whose soundfont cannot be played now. {'; '.join(map(told, affected))}{unread}", where="tracks",
            hint=f"{hint} Choosing another sound changes the track: that is the person's choice unless they left it to the AI. get_sounds lists the soundfonts there are.",
            affected=affected,
        )

    def _facts(self, message: Scheduled) -> dict[str, Any]:
        """What the synthesizer is given with a message that its bytes do not say, each only where it is so: where its
        port's channels start (``offset``), the bank its use binds (``binding``), ``kit`` on the program change of a kit
        chosen by its program, the number in ``lacking`` of a use whose soundfont cannot be played, and ``mix`` on a value
        that is its track's mix level (``holds_mix``). What is played (``rows``) and what tells one performance from
        another (``id``) are both made of these."""
        out: dict[str, Any] = {}
        if message.offset:
            out["offset"] = message.offset
        if (binding := self.binding(message)) is not None:
            out["binding"] = binding
        if self.kit(message):
            out["kit"] = True
        if message.use in self._numbered:
            out["lacking"] = self._numbered[message.use]
        if holds_mix(message):
            out["mix"] = True
        return out

    @cached_property
    def _numbered(self) -> dict[InstrumentUse | None, int]:
        """Each use whose soundfont cannot be played, by its number in ``lacking``."""
        return {use: n for n, use in enumerate(self.unbound)}

    def rows(self, *, standalone: list[Scheduled] | tuple[Scheduled, ...] | None = None) -> list[dict[str, Any]]:
        """The schedule as the dispatcher takes it: each message's tick, seconds, bytes and origin, with what its bytes do
        not say (``_facts``; the studio's song processor reads ``mix`` to play a mix change where the song holds it). A
        standalone schedule is a file's, whose player is told no use's soundfont or kit: it has only where its ports are
        and which values are the mix."""
        apart = () if standalone is None else ("binding", "kit", "lacking")
        return [
            {"tick": m.tick, "seconds": m.seconds, "data": list(m.data), "origin": m.origin,
             **({"delivery": list(m.delivery) if m.delivery is not None else None} if m.packet else {}),
             **{name: value for name, value in self._facts(m).items() if name not in apart}}
            for m in (self.schedule if standalone is None else standalone)
        ]

    def played(self) -> dict[str, Any]:
        """All the synthesizer is given to play, as the dispatcher takes it: how many channels it has (``channels``); the
        messages (``rows``); what the file does not have (``beside``: a message only the synthesizer takes as ``data``, a
        change of its own settings as ``settings`` with the ``channel`` they are of, None for the song's, or a key's
        bend), each at its place among them, its channel counted over all of the synthesizer's; where each track's mix is
        held at the start (``setups``); the synthesizer's own settings as the song starts, and where the song ends."""
        return {
            "channels": self.channels,
            "messages": self.rows(),
            "beside": [{"tick": b.tick, "seconds": b.seconds, "before": b.before, "origin": b.origin,
                        **({"data": list(b.data)} if isinstance(b, OwnMessage) else {"channel": b.part, "settings": b.settings} if isinstance(b, SynthesizerChange)
                           else {"channel": b.part, "key": b.key, "bend": b.bend})}
                       for b in self.beside],
            "setups": [{"origin": one.origin, "parts": list(one.parts), "before": one.before} for one in self.setups],
            "synthesizer": self.synthesizer,
            "end": dict(zip(("tick", "seconds"), self.end)),
        }

    @property
    def id(self) -> str:
        digest = hashlib.sha256(self.midi)
        if not self.midi:  # The file cannot represent these times. Playback still uses the full schedule.
            digest.update(canonical_json([[list(m.data), m.seconds] for m in self.schedule]).encode("utf-8"))
        # everything the bytes do not say is part of what is played: a curve point written where the mix level was, with
        # the same value, sends the same bytes and is the curve's from then on; a selection moved from one use whose
        # soundfont is gone to another is another use's
        digest.update(canonical_json([[m.tick, m.origin, self._facts(m)] for m in self.schedule]).encode("utf-8"))
        # what the bytes do not carry
        beside = [[b.tick, b.before, b.origin, *([list(b.data)] if isinstance(b, OwnMessage) else [b.part, b.settings] if isinstance(b, SynthesizerChange)
                                                 else [b.part, b.key, b.bend])] for b in self.beside]
        setups = [[one.origin, one.parts, one.before] for one in self.setups]
        digest.update(b"\n" + canonical_json([self.channels, beside, setups, self.synthesizer, self.end]).encode("utf-8"))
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
            "schedule": self.played(),
            "midi": base64_text(self.midi),
        }


def performance(ws: Workspace, state: dict[str, Any]) -> Performance:
    """The song as the studio performs it now; refused when the build refuses. Each instrument use binds the soundfont
    its instrument keeps (``resource``: the path and content it was chosen from, ``core.tracks``) and no other,
    whatever the folder holds besides: one that keeps none (chosen while no soundfont could be read) has none to
    bind until its sound is chosen again. Such a use, or one whose soundfont is not there, cannot be read, or is
    another content at that path now (put in its place, or changed while it was read), binds none and is told with its
    track (``lacking``): nothing is played in its place, and the notes that do not need it stay playable
    (``Performance.withheld``). What is bound is where the use's sound is looked up. A GS user drum set is no sound of a
    soundfont but a list of keys of other kits, which the synthesizer looks up by their numbers alone, naming no
    soundfont, as each key is struck: which kit each comes from is read of the run (``Held.key_sources``). Only the
    soundfonts the uses play from are read: another file in the folder, readable or not, plays no part in it. The bank
    the first use chosen without naming a soundfont plays from is the default one (the first use's, when none was); the
    others follow by path."""
    folder = soundfont_folder(ws)  # one look at the soundfonts: every bank is of the same files
    built = last_build(state)
    names = track_names_by_id(state)
    decided: dict[tuple[str, str], Bank | BandroomError] = {}
    bound: dict[InstrumentUse, str] = {}
    lacking: list[tuple[InstrumentUse, dict[str, Any]]] = []
    banks: dict[str, Bank] = {}
    first: str | None = None  # the bank of the first use that names no soundfont
    # A raw program change before a full selection also looks up a preset in the starting bank.
    # Load it for the receiver, without binding the message or requiring a missing bank for a silent change.
    uses = {}
    selected = set()
    for message in built.schedule:
        to = (message.port, message.data[0] & 15)
        if message.use is not None:
            uses[message.use] = True
            if message.data[0] & 0xf0 == PROGRAM_CHANGE:
                selected.add(to)
        elif message.data[0] & 0xf0 in (0x90, PROGRAM_CHANGE) and to not in selected and message.origin in names:
            track = state["tracks"][names[message.origin]]
            if "file_track" in track:
                body = library_body(state, track["instrument"])
                startup = InstrumentUse(message.origin, None, track["instrument"], body.get("soundfont", ""))
                uses[startup] = uses.get(startup, False) or message.data[0] & 0xf0 == 0x90
    for use, required in uses.items():
        kept = library_body(state, use.instrument).get("resource")
        found: Bank | BandroomError
        if kept is None:
            found = (BandroomError("NO_SOUNDFONT", f"{use.soundfont} was unavailable when this sound was chosen", where="soundfont")
                     if use.soundfont else _UNCHOSEN)
        else:
            wanted = (kept["soundfont"], kept["sha256"])
            if wanted not in decided:
                try:
                    decided[wanted] = _bank(ws, folder, *wanted)
                except BandroomError as exc:
                    decided[wanted] = exc
            found = decided[wanted]
        if isinstance(found, BandroomError):
            if not required:
                continue
            lacking.append((use, {"track": names.get(use.track), "track_id": use.track, "soundfont": kept["soundfont"] if kept else use.soundfont or None,
                                  "code": found.code, "message": found.message}))
            continue
        if kept and "bank_offset" in kept:
            found = replace(found, bank_offset=kept["bank_offset"])
        bound[use] = found.id
        banks.setdefault(found.id, found)
        if first is None and (not use.soundfont or kept and "bank_offset" in kept):
            first = found.id
    default = first if first is not None else next(iter(banks), None)
    ordered = sorted(banks.values(), key=lambda bank: (bank.id != default, bank.soundfont.lower(), bank.sha256))
    return Performance(built.revision, built.data, tuple(built.schedule),
                       tuple(replace(bank, role=DEFAULT if bank.id == default else ALTERNATE) for bank in ordered), bound,
                       frozenset(use for use in bound if chosen_kit(library_body(state, use.instrument))), tuple(entry for _, entry in lacking),
                       tuple(built.beside), built.synthesizer, tuple(built.not_in_file), built.end, built.channels, tuple(built.setups),
                       tuple(use for use, _ in lacking), names)


# Why a use that keeps no soundfont plays nothing: its sound was chosen while no soundfont could be read, and no file
# found later is taken for it.
_UNCHOSEN = BandroomError(
    "NO_SOUNDFONT", "its sound was chosen while no soundfont could be read, so it has none to play from", where="soundfont",
    hint="Choose the track's sound again once resources/ holds a soundfont: it is then kept with that soundfont.",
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
            hint="get_sounds says why. Put a readable .sf2, .sf3 or .dls soundfont there, or choose another sound for the tracks that play from it.",
        )
    digest = soundfont_digest(ws, folder, name)
    if digest != sha256:
        raise BandroomError(
            "SOUNDFONT_CHANGED", f"resources/{name} is not the file the sound was chosen from: another file was put at that path", where="soundfont",
            hint="The track keeps its sound as chosen; nothing is played in its place. Put the file it was chosen from back, or choose the sound again.",
        )
    return Bank(name, digest, ALTERNATE, str(row.get("name", "")))


_RUNS: dict[str, Held] = {}


async def held(ws: Workspace, state: dict[str, Any], decided: Performance | BandroomError | None = None, *, deadline: float | None = None) -> Held:
    """What the engine holds over the song as the studio performs it now: over ``decided``, the caller's decision
    from this state (a performance, or why there is none), or else over the performance decided here, once. It runs
    that performance and no other: a soundfont whose content is no longer the one the performance names makes no
    other performance; it is said to be unavailable, and the next decision is made afresh for every reader at once.
    A run not kept is made within ``deadline`` (a tool call's: ``exports.call_deadline``), or ``TIMEOUT_S`` without
    one (the studio's). A sound that cannot be played is said to be that where it is selected, not the one the
    synthesizer puts in its place (``HeldSeries.sound``): the held state says which those are and why (``Held.lacking``),
    and whose notes need them (``Held.needs``)."""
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
        return replace(kept, revision=played.revision)  # the same bytes, bindings and sounds that cannot be played
    try:
        loaded = _load(ws, played.banks)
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
    not made. The sounds the performance cannot play are its own, run or not: they are still told (``Held.lacking``).
    Whose notes need them only a run tells, so that is not known (``Held.needs`` None)."""
    return Held(ran.revision, ran.id, ran.banks, unavailable=why.to_dict(), refused=why.to_dict() if refuses else None, lacking=ran.lacking)


def _load(ws: Workspace, banks: Iterable[Bank], *, again: str = "Read the song again: it is played with the soundfont as it is now.") -> list[tuple[Bank, bytes]]:
    """The banks with their bytes; ``again``: what to do when one is not the content it names any more."""
    loaded = []
    for bank in banks:
        _, data, digest = soundfont_bytes(ws, bank.soundfont)
        if digest != bank.sha256:
            raise BandroomError("SOUNDFONT_CHANGED", f"Soundfont {bank.soundfont} changed while it was read", hint=again)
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


def _header(ran: Performance, loaded: list[tuple[Bank, bytes]], schedule: dict[str, Any] | None = None) -> dict[str, Any]:
    """What an engine child is told of a performance: what it plays (``Performance.played``, or ``schedule``) and the
    banks that follow."""
    return {"rate": RATE, "schedule": schedule or ran.played(), "banks": _banks(loaded)}


def _banks(loaded: list[tuple[Bank, bytes]]) -> list[dict[str, Any]]:
    """The banks that follow a header, as it names them."""
    return [{"id": bank.id, "role": bank.role, "sha256": bank.sha256, "bank_offset": bank.bank_offset, "size": len(data)} for bank, data in loaded]


def _time_left(deadline: float, what: str = "the synthesizer engine") -> float:
    """The seconds an engine run started now has before a tool call's ``deadline`` (``exports.call_deadline``), the
    one decision every engine run of a call is started by: ENGINE_FAILED, naming ``what`` was to run, when none are
    left, so none is started."""
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise BandroomError("ENGINE_FAILED", f"No time was left in this call to run {what}")
    return seconds


async def _clocked(header: dict[str, Any], loaded: list[tuple[Bank, bytes]], deadline: float | None, *mode: str, of: str = "this song") -> Any:
    """What a run of the engine without samples (``held.mjs``, in ``mode``) told of ``header`` and the banks after it,
    given the time left before ``deadline`` as it is started (``_time_left``; ``TIMEOUT_S`` without one); ENGINE_FAILED,
    naming what it read (``of``), when it could not be started, failed or did not finish."""
    stdin = b"".join([json_text(header).encode("utf-8"), b"\n", *(data for _, data in loaded)])
    seconds = TIMEOUT_S if deadline is None else _time_left(deadline)
    try:
        done = await host.run([host.node(), _engine_file("held.mjs"), *mode], input=stdin, timeout=seconds)
    except OSError as exc:
        raise _launch_failed("The synthesizer engine", exc) from exc
    if done.timed_out:
        raise BandroomError("ENGINE_FAILED", f"The synthesizer engine did not finish {of} in the {seconds:.0f} seconds it had")
    if done.status != 0:
        raise _engine_failed(f"The synthesizer engine failed on {of}", done)
    return json.loads(done.stdout)


_CHECKED: dict[tuple[str, tuple[int, ...]], dict[str, Any]] = {}  # the last check's run, by the performance and the sections' starts


async def checked(ws: Workspace, played: Performance, boundaries: tuple[int, ...], *, deadline: float) -> dict[str, Any]:
    """What the receiver was observed to do with the notes and controllers of ``played`` (``held.mjs`` readCheck: a row for
    each occurrence, naming schedule messages by their index), with the sections starting at the ticks ``boundaries``. A run of its own,
    so an ordinary read makes none of it; the last one is kept. SOUNDFONT_CHANGED or ENGINE_FAILED when there is none."""
    key = (played.id, boundaries)
    if key not in _CHECKED:
        loaded = _load(ws, played.banks)
        told = await _clocked({**_header(played, loaded), "boundaries": list(boundaries)}, loaded, deadline, "check")
        told["soundfont"] = list(played.soundfont_differences(told.pop("selections")))
        _CHECKED.clear()
        _CHECKED[key] = told
    return _CHECKED[key]


async def sound_keys(ws: Workspace, soundfont: str, sha256: str, sounds: list[Sound], *, deadline: float) -> list[Keys | None]:
    """The keys at which each of ``sounds``, of the soundfont of that path and content, has a zone (``held.mjs`` readKeys),
    in their order, as the synthesizer looks them up: a part's key shift, tuning and velocity sense come before that, and
    whether the zone's sample plays after it. SOUNDFONT_CHANGED or ENGINE_FAILED when not told."""
    loaded = _load(ws, [Bank(soundfont, sha256, DEFAULT)], again="Ask for the sounds again: they are read of the soundfont as it is now.")
    return await _clocked({"sounds": [[s.program, s.bank, s.bank_lsb] for s in sounds], "banks": _banks(loaded)}, loaded, deadline, "keys", of=f"the keys of {soundfont}")


async def _run(ran: Performance, loaded: list[tuple[Bank, bytes]], deadline: float | None) -> Held:
    """The held state of an engine run over ``ran`` (``_clocked``), or why there is none."""

    try:
        run = await _clocked(_header(ran, loaded), loaded, deadline)
    except BandroomError as exc:
        return _failed(ran, exc)
    start = (run["start"]["song"], dict(enumerate(run["start"]["parts"])))
    # The dispatcher delivers one group per distinct score tick, plus a silent end when needed.
    ticks = sorted({m.tick for m in (*ran.schedule, *ran.beside)})
    if not ticks or ran.end[0] > ticks[-1]:
        ticks.append(ran.end[0])
    if len(ticks) != len(run["groups"]):
        return _failed(ran, BandroomError("ENGINE_FAILED", "The receiver could not distinguish every score position."))
    for tick, row in zip(ticks, run["groups"]):
        row[0] = tick
    for row in (*run["selections"], *run["key_sources"]):
        if row["index"] >= 0:
            row["tick"] = ran.schedule[row["index"]].tick
    selections = tuple(Selection(row["index"], row["tick"], row["part"], row["cause"], row["sound"], row["request"], row["system"],
                                 row["binding"], row["test"], row["term"], row["ground"], row["lacking"]) for row in run["selections"])
    sources = tuple(KeySource(row["index"], row["tick"], row["origin"], row["part"], row["program"], row["struck"], row["key"], row["source"],
                              row["source_key"], row["zones"]) for row in run["key_sources"])
    needs = {(use, track) for use, track in run["needs"]}
    messaged = {m.use for m in ran.schedule if m.use}
    needs.update((i, use.track) for i, use in enumerate(ran.unbound) if use not in messaged)
    return Held(ran.revision, ran.id, ran.banks, start, _states(start, run["groups"]), selections, lacking=ran.lacking,
                needs=frozenset(needs), synthesizer=run["synthesizer"], key_sources=sources,
                soundfont_differences=tuple(ran.soundfont_differences(run["selections"])))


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
    each {id, sha256, track, seconds, rate, samples, mix: its track's mix levels} with its samples (little-endian
    float32); ``mute``: the ids of the tracks switched off ({origins}), instrument and vocal. Its frame count, its
    samples, interleaved 32-bit floats, and the vocal tracks (by id) whose line itself played in those frames
    (``audio.mjs``).
    Refused when a bank is no longer the one the performance names (SOUNDFONT_CHANGED), or when the engine cannot be
    started, fails or has not ended within its bound (ENGINE_FAILED). The bound is ``TIMEOUT_S`` for starting the run
    and loading its banks, plus the seconds it renders, which start at the song's beginning whatever ``start`` is: it
    grows with what is asked, so no song is refused for its length, and only keeps a run that does not end from holding
    its caller for ever. Reaching it says that the run had not ended by then, not why."""
    loaded = _load(ws, played.banks)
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


# --- the reader of resources/ (resources.mjs) -------------------------------------------------------------------------


def observe_resources(ws: Workspace, store: EventStore, deadline: float, requested: Iterable[str] = ()) -> dict[str, Any]:
    """What the project's ``resources/`` folder holds for singing, as the Node reader observed it (``resources.mjs``):
    every voicebank and vocoder configuration, with the files each names, and how each ``requested`` folder (a
    lyrics' voice or vocoder) stands, for ``core.resources`` to judge; and, as ``engine``, what the singing engine says of
    itself (``engine.vocal.about``: what it takes a configuration to hold where a key is left out), ready to sing or not,
    None in a source checkout that has none built. Only what is inside the folder is read, and no
    link is followed. It is of the project ``store`` reads: the folder must hold it before the read and again before
    what was read is used (``EventStore.project_here``: PROJECT_REPLACED otherwise, and nothing read is used).
    ENGINE_FAILED when no time is left in the call (``_time_left``) or the read fails (why goes to the log only)."""
    failed = "Reading the voicebanks and vocoders in resources/ failed"
    _time_left(deadline, "the reader of resources/")
    store.project_here()
    try:
        engine = vocal.about()
        defaults = {} if engine is None else {"dsconfig.yaml": engine["dsconfig"], "vocoder.yaml": engine["vocoder"]}
        told = {**host.engine_read("resources", {"root": str(ws.resources_dir), "requested": list(requested), "defaults": defaults}), "engine": engine}
    except (OSError, HostError) as exc:
        logging.getLogger(__name__).error("%s", failed, exc_info=exc)
        raise BandroomError("ENGINE_FAILED", failed, hint="What went wrong is in Bandroom's log on this computer.") from exc
    store.project_here()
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
        lambda voice: _voice_type(ws, store, voice),
    )


def _voice_type(ws: Workspace, store: EventStore, voice: str) -> str | None:
    """The type of the voicebank in the folder ``voice`` of ``resources/`` (``core.resources.voice_type``), read of the
    project ``store`` reads only; None when none is there or it cannot be read now: what else is read stands without it."""
    try:
        store.project_here()
        observed = host.engine_read("voice", {"root": str(ws.resources_dir), "voice": voice})
        store.project_here()
    except (BandroomError, OSError, HostError) as exc:
        logging.getLogger(__name__).warning("The type of the voicebank %s could not be read", voice, exc_info=exc)
        return None
    return voice_type(observed)


def render_evidence(ws: Workspace, store: EventStore, deadline: float, render: int) -> dict[str, Any]:
    """What the kept render ``render`` was made with and what was sung (its ``provenance`` and ``evidence``,
    ``core.singing.kept``); NO_SUCH_RENDER when it is not kept (``_not_kept``)."""
    told, outcome = _work(store, deadline, {"action": "evidence", "renders": [render]}, "Reading a vocal render kept with the song failed", told=(WORK_MISSING,))
    if outcome == WORK_MISSING:
        raise _not_kept()
    return {name: json.loads(told["renders"][0][name]) for name in ("provenance", "evidence")}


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
        answer = await self.send({"copies": copies, "size": len(midi), "schedule": {"channels": played.channels, "messages": played.rows(standalone=schedule)}},
                                 iter((midi,)))
        if size := answer.pop("size", 0):
            data = await self.child.read(size, self._left())
            if len(data) != size:
                raise EOFError
            answer["data"] = data
        return answer


@asynccontextmanager
async def file_check(ws: Workspace, played: Performance, title: str, deadline: float, *, original=False, chunks=None) -> AsyncIterator[tuple[FileCheck, dict[str, Any]]]:
    """A request owns one clock-only receiver comparison. The deadline covers all candidates together."""
    loaded = _load(ws, played.banks)
    try:
        child = host.Exchange([host.node(), _engine_file("held.mjs"), "rmidi"])
        try:
            check = FileCheck(child, deadline)
            # the messages alone: what no message carries is not the file's to keep, so it plays no part in the comparison
            header = {**_header(played, loaded, {"channels": played.channels, "messages": played.rows()}), "title": title}
            if chunks:
                header.update(original=original, chunks=chunks)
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
