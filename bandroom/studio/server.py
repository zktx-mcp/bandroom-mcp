"""The studio's local web server (`bandroom-mcp studio`).

The Node host listens (``src/studio.mts``): on 127.0.0.1 only, each request handed whole to ``handle`` here, which gives
its whole answer, one request at a time; one that runs the engine awaits it. Requests whose Host or Origin is not this server are refused, so other web pages cannot read or
change the song. It serves the studio's files, the song as JSON and MIDI, and the soundfonts, so the browser never
talks to anything else.

A track may play from any soundfont under ``Resources/``. A performance
(``engine.performance``) holds the soundfont each of the song's instrument uses
keeps (as it was chosen, known by its content) and binds each use's bank select
to its bank. The song (``/api/song``) comes as one answer from one read: the
picture, what the synthesizer holds over it (the engine's, ``engine.held``), and
what the studio plays (``playback``, decided by ``engine.performance``): the
schedule of the standard MIDI file's messages and the banks it is played with.
A track not switched off whose soundfont is missing, unreadable or another file
now leaves no playback: it says which tracks and why, and nothing is played in
their place; switched off, the rest plays (``Performance.withheld``). The status
the page polls names the performance too, so a soundfont replaced with no change
to the song is noticed. The MIDI file the person downloads (``/api/song.mid``) is the
same standard one. Both come from the one build (``export_bytes``) and name the
revision they were built from; the browser saves the download where the person
chooses. The server writes no MIDI file into the project.

The finished song's WAV file the person downloads (``/api/song.wav``) is the common audio output of the whole song,
as Play plays it (``bandroom.listening.song_wav``), the same bytes an MCP export puts in the project; it is refused,
naming them, while vocal tracks switched on have no render. The browser saves it where the
person chooses, and the server writes nothing into the project for it. What an AI hears is the common audio output
too: no listening audio is kept, so there is none to play here.

The page renders a vocal track whole in the browser when the person asks (Sing, or rendering before Play) or when an
agent's sing request it claimed asks (``static/singing.js``), each vocal track named by its id: the server hands it the
track's render request and the render it keeps (``/api/sing``: ``core.singing.plan`` over the files the Node reader
reads, ``engine.singing_inputs``, and ``core.singing.marked``), the bytes of each model, as that plan named them
(``/api/sing/model``: ``engine.singing_model``), and every phrase's next step, together, from what the models predicted
for them (``POST /api/sing/phrases``: ``core.singing.staged``). It runs no model itself and reads only the files the
track's own voice, vocoder and lexicons name, never a path a request gives. The page sends every phrase it rendered back together (``POST
/api/sing/render``): the server makes the track's request again from the song and the files as they are, and keeps
the one waveform of the track they make with the work, in place of the one the track kept, only when the page rendered
that very request (``core.singing.kept``, ``engine.keep_render``). A render is fetched by its id (``GET
/api/sing/render``), what the models of the render a track plays were given when the person asks on its head (``GET
/api/sing/given``), and the song (``/api/song``) says which render each vocal track plays, its newest sing request and
what is switched off, from one read of the work paired with the state of the revision it was read at
(``core.vocals``). An agent's sing request (the
MCP tool sing) is claimed by one page only, while it is fresh and the track is still as asked and still the agent's
to have rendered (``POST /api/sing/claim``); the page tells how it ended (``POST /api/sing/outcome``), or the kept
render finishes it. The person switches tracks off and on, instrument and vocal, by id with ``/api/mute``; each
setting is kept with the work as it is now, apart from the song's history.

The server makes no musical decisions: it reads the state through core and
hands it to the studio as it is. The studio writes the person's selection
(see ``core/selection.py``), track changes, the mix (``/api/mix``: any tracks,
instrument and vocal, at once, one change) and tags and memos, which go through the same core
functions and rules as the MCP tools, recorded as the author ``human``.

A page shows the song of one project and one work (``EventStore.shown``: the project's ``.bandroom`` folder and the
active work's id, ``bandroom.works``), and every answer that belongs to them names them (``project``), so the page knows
what it shows: another project, or another work of this one (a restore, a new draft), may be served at this address
later. Each request the page makes for the person (an edit, the selection, a download) names what its song came with
when the person acted, and is done only for that project and on that work (``_made_in``); what is kept beside the work
(soundfonts, the selection) is read or written only while the folder still holds that project (``_folder``).
"""

from __future__ import annotations

import functools
import inspect
import json
import sys
import traceback
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from time import monotonic
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from bandroom import host, works
from bandroom.core.events import EventStore
from bandroom.core.gm import FAMILIES, family
from bandroom.core.rmidi import rmidi
from bandroom.core.selection import load_selection, save_selection
from bandroom.core.tracks import set_mix_in_studio, set_track_in_studio
from bandroom.core.views import timeline
from bandroom.core import tagging
from bandroom.core.tool_input import check_argument_names
from bandroom.engine import (
    TIMEOUT_S, Performance, held, keep_mutes, keep_render, performance, render_evidence, render_samples, sing_step, sing_steps, singing_inputs,
    singing_model, work_look, work_read,
)
from bandroom.core import singing
from bandroom.core.events import utc_now
from bandroom.core.inputs import track_named
from bandroom.core.lyrics import vocal_named
from bandroom.core.rules import require_sings
from bandroom.core.vocals import CLAIM_SECONDS, CLAIMED, FINISHED, WITHDRAWN, Work, mute_rows, muted, told_given, vocals
from bandroom.jsonutil import decimal_whole
from bandroom.core.held import bank_id, sound_mark
from bandroom.errors import BandroomError
from bandroom.jsonutil import json_text
from bandroom.core.sounds import Sound
from bandroom.core.state import patch_numbers, written_patch
from bandroom.export.smf import ExportResult, export_bytes, sending
from bandroom.soundfont import request_sounds, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_list, soundfont_offer
from bandroom.workspace import Workspace, resolved
from bandroom.listening import song_wav
from bandroom.studio import DEFAULT_PORT, HOST

PORT_TRIES = 20
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".json": "application/json",
}
SHA256_HEX = frozenset("0123456789abcdef")
# How many times a write to the work is decided again when the song moved on while it was kept (``_kept_work``).
WORK_TRIES = 3


def static_folder() -> PurePosixPath:
    """The studio's own files (``bandroom/studio/static``), on this computer's disk."""
    return PurePosixPath(host.root()).joinpath("bandroom", "studio", "static")


def _kept_work(keep: Callable[[], int | None]) -> int:
    """A write to the work (``keep``: decide it from the song as it is now and keep it at that revision, None when the
    song moved on meanwhile), decided again a few times; WORK_CONFLICT when it never holds, with nothing kept."""
    for _ in range(WORK_TRIES):
        kept = keep()
        if kept is not None:
            return kept
    raise BandroomError("WORK_CONFLICT", "The song kept changing while this was being kept", hint="Nothing was kept. Do it again.")


# How a page may finish a sing request it claimed when no render was kept for it (``Handling._outcome``).
SING_OUTCOMES = ("failed", "confirmation_needed")
MESSAGE_CHARS = 2000


def _request_number(given: Any) -> int:
    """A sing request's id as a page names it: a whole number above zero, in a body or a query (decimal)."""
    number = decimal_whole(given) if isinstance(given, str) else given
    if not (isinstance(number, int) and not isinstance(number, bool) and number >= 1):
        raise BandroomError("NO_SUCH_REQUEST", f"No sing request {given!r} is kept with this song", where="request")
    return number


def _track_given(state: dict[str, Any], given: str | None) -> str:
    """The track a page's query names by its id (decimal), by its name now (TRACK_MISSING: it is gone)."""
    return track_named(state, decimal_whole(given) if isinstance(given, str) else None, where="track")


def _asked_since(made: str, now: str) -> float:
    """How many seconds before ``now`` a sing request was asked at ``made`` (both UTC, ISO-8601, as
    ``core.events.utc_now`` writes them)."""
    def at(when: str) -> datetime:
        return datetime.fromisoformat(when.replace("Z", "+00:00"))

    return (at(now) - at(made)).total_seconds()


# The person's tag and memo edits: each path calls the same core function as the MCP tool of that name, with the
# arguments that function takes after the store and the author. An existing tag is named by the revision it was made
# at (``tagging.in_studio``): the tag the person saw, whatever it is called now.
TAG_ACTIONS = {
    "/api/tags/create": tagging.create_tag_in_studio,
    "/api/tags/set": tagging.in_studio(tagging.set_tag),
    "/api/tags/delete": tagging.in_studio(tagging.delete_tag),
    "/api/tags/restore": tagging.in_studio(tagging.restore_tag),
    "/api/memos/write": tagging.in_studio(tagging.write_memo),
    "/api/memos/delete": tagging.in_studio(tagging.delete_memo),
    "/api/memos/restore": tagging.in_studio(tagging.restore_memo),
}


def call_as_person(store: EventStore, path: str, action: Callable[..., Any], body: dict[str, Any], *, takes: tuple[str, ...] | None = None) -> Any:
    """Call a core function as the person, with the request body as its arguments (only ``takes`` of them, when
    given): names it does not take are refused, and so is one it needs that is missing."""
    params = [p for p in list(inspect.signature(action).parameters.values())[2:] if takes is None or p.name in takes]  # after the store and the author
    check_argument_names(path, body, [p.name for p in params])
    for p in params:
        if p.default is p.empty and p.name not in body:
            raise BandroomError("BAD_ARGUMENT", f"'{p.name}' is required", where=p.name)
    return action(store, "human", **body)


@dataclass(frozen=True)
class Answer:
    """A whole answer: its status, headers and body."""

    status: int
    headers: dict[str, str]
    body: bytes


class Studio:
    """The studio of the project ``ws`` (its work read through ``store``), served on ``port``."""

    def __init__(self, ws: Workspace, store: EventStore, port: int) -> None:
        self.ws, self.store, self.port = ws, store, port

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/"

    def allowed_hosts(self) -> set[str]:
        return {f"{HOST}:{self.port}", f"localhost:{self.port}"}

    async def handle(self, method: str, target: str, headers: dict[str, str], body: bytes) -> Answer:
        """Every request gets one answer: an error the person can act on is 400 with {code, message, where, hint}, one
        Bandroom did not expect is 500 (its details go to the studio's error output). Only failures are told on the error
        output: polling would flood it."""
        answer = await Handling(self, method, target, headers, body).answer()
        if answer.status >= 400:
            sys.stderr.write(f"studio: {method} {target} -> {answer.status}\n")
        return answer


class Handling:
    """One request, as it is answered."""

    def __init__(self, studio: Studio, method: str, target: str, headers: dict[str, str], body: bytes) -> None:
        self.studio, self.ws, self.store = studio, studio.ws, studio.store
        self.method, self.target, self.headers, self.body = method, target, headers, body
        self._stack = ExitStack()  # what the request is done within once it names its song (``_made_in``)

    async def answer(self) -> Answer:
        if not self._local_request():
            return self._error(403, BandroomError("FORBIDDEN_ORIGIN", "Only this computer's Bandroom studio may use this server"))
        url = urlsplit(self.target)
        try:
            with self._stack:
                self._stack.enter_context(self.store.reads())  # every read of one request is of one work (``EventStore.reads``)
                query = {k: v[-1] for k, v in parse_qs(url.query).items()}
                if self.method == "GET":
                    return await self._get(url.path, query)
                if self.method == "POST":
                    return self._post(url.path, query)
                return self._error(501, BandroomError("NOT_AVAILABLE", f"Unsupported method ({self.method!r})"))
        except BandroomError as exc:
            return self._error(400, exc)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return self._error(500, BandroomError("INTERNAL_ERROR", "The studio server could not complete the request", hint="Reload the page; `bandroom-mcp doctor` checks the project."))

    async def _get(self, path: str, query: dict[str, str]) -> Answer:
        if path in ("/", "/index.html"):
            static = static_folder()
            page = host.read_text(static / "index.html").replace("IMPORTS", host.read_text(static / "vendor" / "imports.json"), 1)
            return self._bytes(page.encode("utf-8"), TYPES[".html"])
        if path.startswith("/static/"):
            return self._static(path.removeprefix("/static/"))
        if path == "/api/status":
            return self._json(self._status())
        if path == "/api/song":
            return self._json(await self._song())
        if path == "/api/song.mid":
            self._made_in(_query_project(query))  # the download of the song the page shows
            return self._midi(export_bytes(self.store.state))
        if path == "/api/song.wav":
            self._made_in(_query_project(query))  # the finished song the page shows
            self._folder()
            said, wav = await song_wav(self.ws, self.store)
            return self._bytes(wav, "audio/wav", headers={"X-Revision": str(said["revision"])})
        if path == "/api/rmidi":
            self._made_in(_query_project(query))
            self._folder()
            said, file = await rmidi(self.ws, self.store.state)
            return self._json(said, 400) if file is None else self._said_with(said, file)
        if path == "/api/soundfonts":
            self._made_in(_query_project(query))  # what the sound picker offers for a track of the song the page shows
            self._folder()
            folder = soundfont_folder(self.ws)  # one look at Resources/ for the list and the files
            listed = soundfont_list(self.ws, folder)
            # each with its content (sha256), so the page loads a soundfont replaced under the same path again: the
            # content the row was read from (``soundfont_digest``); a row that says why it cannot be read has none
            return self._json({"soundfonts": [
                row if "error" in row else _bank_row(str(row["soundfont"]), soundfont_digest(self.ws, folder, str(row["soundfont"])), row)
                for row in listed
            ]})
        if path == "/api/sounds":
            self._made_in(_query_project(query))
            self._folder()
            # the sounds with the content they were read from, from one read: the picker keeps them by it
            name, sounds, digest = soundfont_offer(self.ws, query.get("soundfont"), soundfont_folder(self.ws))
            return self._json({**_bank_row(name, digest), "sounds": [_sound_row(s, name, digest) for s in sounds]})
        if path == "/api/soundfont":
            self._folder()
            return self._soundfont(query.get("soundfont"))
        if path == "/api/selection":
            self._made_in(_query_project(query))  # read for the song the page shows
            self._folder()
            state = self.store.state
            return self._json({"selection": load_selection(self.ws, state, self._work_id())})
        if path == "/api/sing":
            self._made_in(_query_project(query))  # a vocal track of the song the page shows
            self._folder()
            return self._json(self._sing(query.get("track"), query.get("input"), query.get("request")))
        if path == "/api/sing/model":
            self._made_in(_query_project(query))
            self._folder()
            return self._model(query)
        if path == "/api/sing/render":
            self._made_in(_query_project(query))  # a line the song the page shows names
            return self._render(query.get("render"))
        if path == "/api/sing/given":
            self._made_in(_query_project(query))  # what the render a vocal track of the song the page shows plays was given
            self._folder()
            return self._json(self._given(query.get("track")))
        return self._error(404, BandroomError("NOT_FOUND", f"No such page: {path}"))

    def _post(self, path: str, query: dict[str, str]) -> Answer:
        if path in ("/api/sing/render", "/api/sing/phrases"):  # what they are of is in the query
            self._made_in(_query_project(query))
            self._folder()
            return self._json(self._keep(query) if path == "/api/sing/render" else self._phrases(query))
        if path in ("/api/sing/claim", "/api/sing/outcome"):
            body = self._gesture()
            self._folder()
            return self._json(self._claim(body) if path == "/api/sing/claim" else self._outcome(body))
        act = self._edit(path)
        if act is None:
            return self._error(405, BandroomError("NOT_AVAILABLE", "This kind of edit is not available from the studio"))
        return self._json(act())

    def _edit(self, path: str) -> Callable[[], dict[str, Any]] | None:
        """What a request to ``path`` asks, to be made as the person; None for a path that edits nothing. Each of the
        person's edits is of the project and the work the page made it in (``_gesture``)."""
        store, ws = self.store, self.ws
        if path == "/api/selection":

            def select() -> dict[str, Any]:
                body = self._gesture()
                check_argument_names(path, body, ("selection",))
                self._folder()  # the selection is kept in this project's folder
                state = store.state
                return {"selection": save_selection(ws, state, body.get("selection"), self._work_id())}

            return select
        if path == "/api/track":

            def track() -> dict[str, Any]:
                body = self._gesture()
                sounds = request_sounds(ws)  # one look at Resources/ for this edit, taken when it needs one

                def found(soundfont: str | None = None) -> Any:
                    self._folder()  # a sound is found in this project's soundfonts only
                    return sounds(soundfont)

                change = functools.partial(set_track_in_studio, sounds=found)
                return call_as_person(store, path, change, body, takes=("track", "instrument", "soundfont", "sha256", "owner"))

            return track
        if path == "/api/mix":
            return lambda: call_as_person(store, path, set_mix_in_studio, self._gesture())
        if path in TAG_ACTIONS:
            return lambda: call_as_person(store, path, TAG_ACTIONS[path], self._gesture())
        if path == "/api/mute":

            def mute() -> dict[str, Any]:
                body = self._gesture()
                check_argument_names(path, body, ("tracks", "muted", "all"))
                self._folder()
                deadline = monotonic() + TIMEOUT_S

                def keep() -> int | None:  # checked against the song as it is, and kept only while it still is
                    state = store.state
                    rows = mute_rows(state, body.get("tracks"), body.get("muted"), every=body.get("all", False))
                    return keep_mutes(ws, store, deadline, state["revision"], rows)

                mutes = _kept_work(keep)
                return {"project": self._project(), "mutes": mutes}

            return mute
        return None

    def _raw(self) -> bytes:
        """The request's body, as many bytes as its Content-Length says."""
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError as exc:
            raise BandroomError("BAD_REQUEST", "Content-Length must be a whole number") from exc
        if length < 0:
            raise BandroomError("BAD_REQUEST", "Content-Length must not be negative")
        return self.body[:length]

    def _body(self) -> dict[str, Any]:
        try:
            body = json.loads(self._raw() or b"{}")
        except ValueError as exc:
            raise BandroomError("BAD_JSON", "The request body is not JSON") from exc
        if not isinstance(body, dict):
            raise BandroomError("BAD_JSON", "The request body must be a JSON object")
        return body

    def _gesture(self) -> dict[str, Any]:
        """The body of a request the page makes for one of the person's gestures, checked to be of this server's
        project and work (``_made_in``) and without them: the rest is what the gesture asks."""
        body = self._body()
        self._made_in(body)
        del body["project"]
        return body

    # --- guards ---

    def _made_in(self, given: dict[str, Any]) -> None:
        """The project and work a page request was made in (``project``: what the song it shows came with, as it was
        when the person acted) must be the project this server has open and its active work (``EventStore.shown_here``):
        nothing is done for a request made on another project's song, or on another work's. The rest of the request is
        done on that work only (``EventStore.expecting``): a work put in place meanwhile is refused (WORK_REPLACED)."""
        if "project" not in given:
            raise BandroomError("BAD_ARGUMENT", "'project' is required: the project of the song the page shows", where="project")
        work = self.store.shown_here(given["project"], hint="Nothing was done. Reload the studio page, check the song it shows, and do it there again.")
        self._stack.enter_context(self.store.expecting(work))

    def _folder(self) -> None:
        """The project folder must still hold the project this server opened (``EventStore.project_here``) before what
        is kept beside the work (the soundfonts, the selection) is read or written for its song: PROJECT_REPLACED
        otherwise."""
        self.store.project_here()

    def _work_id(self) -> str:
        """The work the store read last (``EventStore.work``)."""
        assert self.store.work is not None
        return self.store.work.id

    def _performance(self, state: dict[str, Any]) -> Performance:
        """The performance of ``state`` (``engine.performance``), with this project's soundfonts only (``_folder``)."""
        self._folder()
        return performance(self.ws, state)

    def _local_request(self) -> bool:
        host_name = self.headers.get("host", "")
        origin = self.headers.get("origin")
        allowed = self.studio.allowed_hosts()
        return host_name in allowed and (origin is None or origin in {f"http://{h}" for h in allowed})

    # --- responses ---

    def _static(self, rel: str) -> Answer:
        static = PurePosixPath(resolved(static_folder()))
        target = PurePosixPath(resolved(static / rel))
        found = host.stat(target) if static in target.parents else None
        if found is None or found.kind != "file":
            return self._error(404, BandroomError("NOT_FOUND", f"No such file: {rel}"))
        return self._bytes(host.read_bytes(target), TYPES.get(target.suffix, "application/octet-stream"))

    def _soundfont(self, name: str | None) -> Answer:
        """A soundfont's file as it is, by its path (default: the default one)."""
        try:
            font, data, digest = soundfont_bytes(self.ws, name)
        except BandroomError as exc:  # no such soundfont, or not one that can be played: not found
            return self._error(404, exc)
        # Not kept by the browser (``_bytes``): the song's sound stays in the project folder. The name is percent-encoded,
        # since headers are Latin-1; the hash is of the content these bytes were made from.
        return self._bytes(data, "application/octet-stream", headers={"X-Soundfont-Name": quote(font), "X-Soundfont-Sha256": digest})

    def _status(self) -> dict[str, Any]:
        """The song's revision, and the performance the studio plays now, or, when there is none, why
        (``unavailable``, as the song's playback says it): what the page polls to know whether its picture and its
        sound are still current, and of which project and work (``_project``). A refusal changed with no change to the
        song (a soundfont put in place, or another one missing) is noticed as one performance replaced by another is;
        the same refusal again is the same. The work kept beside the song is named by its newest rows (``work``: what a
        sung line kept or a mute set changes), or why it could not be looked at: the page reads the song again when
        either changes, and never takes a failed look for no mutes. All of it is of the work read first: one put in
        place meanwhile is told as the work not looked at, and named by the next poll. The status also says which work
        that is, for the person to see (``active_work``: its id, when it was put in place and where it came from, with
        the project folder's name), and the numbered backups beside it (``backups``: each one's number and file name,
        from one listing of ``Work/``, as ``get_backups`` lists them but for when each was saved; or why they could not
        be listed)."""
        state = self.store.state
        shown = self._project()
        assert self.store.work is not None
        active = {**self.store.work.to_dict(), "folder": self.ws.root.name}
        try:
            backups: Any = works.backups(self.ws)
        except BandroomError as exc:
            backups = {"unavailable": exc.to_dict()}
        with self.store.expecting(shown["work"]):
            try:
                played: dict[str, Any] = {"performance": self._performance(state).id}
            except BandroomError as exc:
                played = {"performance": None, "unavailable": exc.to_dict()}
            try:
                looked = work_look(self.ws, self.store, monotonic() + TIMEOUT_S)
                work: dict[str, Any] = dict(looked["changes"])
            except BandroomError as exc:  # a replaced folder or work included: nothing of it is read, and the rest is told as it is
                work = {"unavailable": exc.to_dict()}
            return {"project": shown, "revision": state["revision"], **played, "work": work, "active_work": active, "backups": backups}

    def _project(self) -> dict[str, Any]:
        """The project this server reads and the work it read last (``EventStore.shown``). Every answer that belongs to
        them names them, so the page knows what it shows; another project or work may be served at this address later."""
        return self.store.shown

    async def _song(self) -> dict[str, Any]:
        """The song from one read: the picture with what the synthesizer holds over it, and the performance the
        studio plays (``playback``), or why there is none. A soundfont the held read finds missing, unreadable or
        changed refuses the playback of this same answer (``Held.refused``); a run that could not be made leaves it. The
        work is read first, and the song is the state of the revision it was read at, of that work
        (``EventStore.state_of``), so its lines and mutes are of that state; a work that cannot be read is said so
        (``work.unavailable``, mutes null), and the song is the latest."""
        ws, store = self.ws, self.store
        work: Work | BandroomError
        try:
            work = work_read(ws, store, monotonic() + TIMEOUT_S)
            state = store.state_of(work.revision, work=work.work)
        except BandroomError as exc:  # a replaced folder too: the opened log's song, nothing of the folder's (``_performance``)
            work, state = exc, store.state
        project = self._project()
        try:
            played = self._performance(state)  # decided once for the picture and the playback alike
        except BandroomError as exc:
            return {"project": project, **timeline(state, await held(ws, state, exc), work), "playback": {"unavailable": exc.to_dict()}}
        read = await held(ws, state, played)
        # Play with the tracks switched off as the work keeps them; when they cannot be read, as if none were. A
        # playback refused names its performance still, as the status does, so the page reads it again only when that
        # or what is switched off changes
        withheld = played.withheld(muted(state, work) if isinstance(work, Work) else ())
        why = withheld.to_dict() if withheld is not None else read.refused
        return {"project": project, **timeline(state, read, work),
                "playback": {"performance": played.id, "unavailable": why} if why else played.to_dict()}

    def _render(self, given: str | None) -> Answer:
        """The samples of a render the work keeps, by its id (a kept row never changes: a new render of its part takes
        its place with an id of its own), with its id and the SHA-256 its row names, which they were checked to be
        (``engine.render_samples``)."""
        number = decimal_whole(given) if isinstance(given, str) else None
        if number is None or number < 1:
            raise BandroomError("NO_SUCH_RENDER", f"No sung line {given!r} is kept with this song", where="render")
        self._folder()
        sha256, data = render_samples(self.ws, self.store, monotonic() + TIMEOUT_S, [number])[number]
        return self._bytes(data, "application/octet-stream", headers={"X-Render-Id": str(number), "X-Render-Sha256": sha256})

    def _given(self, track: str | None) -> dict[str, Any]:
        """What the models of the render the vocal track ``track`` (its id) plays now were given, when the person asks
        for it on that track's head, with the render's id (``core.vocals.told_given``: or why its evidence cannot be
        read); from one read of the work paired with the state of the revision it was read at, as the song is read.
        NO_SUCH_RENDER when the track plays none."""
        ws, store = self.ws, self.store
        deadline = monotonic() + TIMEOUT_S
        work = work_read(ws, store, deadline)
        state = store.state_of(work.revision, work=work.work)
        name, _ = vocal_named(state, _track_given(state, track))
        part = next(part for part in vocals(state, sending(state), work) if part.name == name)
        if part.current is None:
            raise BandroomError("NO_SUCH_RENDER", f"{name} plays no render now", where="track", hint="The studio reads the song again on its next check.")
        told = told_given(part.current, functools.partial(render_evidence, ws, store, deadline))
        return {"project": self._project(), "track": part.id, "name": name, "render": part.current["id"], **told}

    def _plan(self, line: singing.Line, deadline: float) -> dict[str, Any]:
        """``line``'s render request made now from the files as read now (``core.singing.plan``)."""
        return singing.plan(line, singing_inputs(self.ws, self.store, deadline, **singing.inputs(line)))

    def _phrases(self, query: dict[str, str]) -> dict[str, Any]:
        """Each phrase's next step (``core.singing.staged``) from what the page's models predicted for it: the body
        {identity, phrases: [{durations?, pitch?}]}, the phrases in order, of the request with that identity
        (``/api/sing``), made again now from the song and the files as they are (SUNG_LINE_CHANGED when it is not the
        one the vocal track has now)."""
        body = self._body()
        check_argument_names("/api/sing/phrases", body, ("identity", "phrases"))
        state = self.store.state
        made = singing.rendering(self._plan(singing.line(state, _track_given(state, query.get("track"))), monotonic() + TIMEOUT_S), body.get("identity"))
        asked = body.get("phrases")
        if not (isinstance(asked, list) and len(asked) == len(made["phrases"]) and all(isinstance(p, dict) for p in asked)):
            raise BandroomError("BAD_ARGUMENT", f"'phrases' must be the {len(made['phrases'])} phrases' predictions, in order: {{durations, pitch}} each", where="phrases")
        for given in asked:
            check_argument_names("phrase", given, ("durations", "pitch"))
        steps = singing.staged(made["phrases"], asked)
        return {"project": self._project(), "identity": made["identity"], "phrases": [{"phrase": p["phrase"], **step} for p, step in zip(made["phrases"], steps)]}

    def _keep(self, query: dict[str, str]) -> dict[str, Any]:
        """Keep the render the page made of the vocal track ``track`` (its id): the body one line of JSON {identity,
        phrases: [{durations, pitch, bytes}]} (the phrases in order), then each phrase's cut samples in that order. It is
        kept when the request made again now, from the song as it is and the files read now, is the one the page
        rendered (``identity``) and each phrase's samples are what it gives (``core.singing.kept``), as one waveform of
        the whole track; nothing is kept of a request that is no longer the one the track has (SUNG_LINE_CHANGED), nor
        for a track deleted meanwhile (``engine.keep_render``: decided at a revision before it). With ``request``, the
        sing request the page claimed for it is finished with it, in the same write, only while it is claimed and not
        finished, and its agent may still have it rendered (``require_sings``). The files are read once; while the song
        moves on as it is kept, it is decided again on the song as it is then."""
        ws, store = self.ws, self.store
        raw = self._raw()
        end = raw.find(b"\n")
        try:
            header = json.loads(raw[:end]) if end >= 0 else None
        except ValueError:
            header = None
        if not isinstance(header, dict) or not isinstance(header.get("phrases"), list) or not header["phrases"]:
            raise BandroomError("BAD_REQUEST", "The body must be one line of JSON {identity, phrases: [...]} and the samples", where="phrases")
        check_argument_names("/api/sing/render", header, ("identity", "phrases"))
        predicted, samples, at = [], [], end + 1
        for given in header["phrases"]:
            size = given.get("bytes") if isinstance(given, dict) else None
            if not (isinstance(size, int) and not isinstance(size, bool) and 0 <= size <= len(raw) - at):
                raise BandroomError("BAD_SAMPLES", "Each phrase must name how many bytes of samples it has, in the body", where="bytes", hint="Nothing was kept.")
            check_argument_names("phrase", given, ("durations", "pitch", "bytes"))
            predicted.append(given)
            samples.append(raw[at : at + size])
            at += size
        if at != len(raw):
            raise BandroomError("BAD_SAMPLES", f"The body has {len(raw) - at} bytes more than the phrases name", where="bytes", hint="Nothing was kept.")
        number = _request_number(query["request"]) if "request" in query else None
        deadline = monotonic() + TIMEOUT_S
        state = store.state
        line = singing.line(state, _track_given(state, query.get("track")))
        observed = singing_inputs(ws, store, deadline, **singing.inputs(line))

        def keep() -> int | None:
            state = store.state
            now = singing.line(state, track_named(state, line.track))  # the same track, whatever it is called now
            row, waveform = singing.kept(singing.plan(now, observed), header.get("identity"), predicted, samples)
            finished = None
            if number is not None:
                self._claimed(number, now, state, deadline, shown=None)
                finished = {"request": number, "detail": {"outcome": "kept"}, "made": utc_now()}
            return keep_render(ws, store, deadline, state["revision"], {**row, "made": utc_now()}, waveform, finished)

        render = _kept_work(keep)
        return {"project": self._project(), "track": line.track, "render": render}

    def _claimed(self, number: int, line: singing.Line, state: dict[str, Any], deadline: float, *, shown: str | None) -> dict[str, Any]:
        """The sing request ``number``, while the page that claimed it renders it: claimed and not finished, for this
        vocal track (and, with ``shown``, for the track as the page was given it), and its agent may still have it
        rendered (``require_sings``); SING_REQUEST_TAKEN or what refuses it otherwise."""
        asked = sing_steps(self.ws, self.store, deadline, number)
        request, steps = asked["request"], asked["steps"]
        if CLAIMED not in steps or FINISHED in steps or request["track"] != line.track or (shown is not None and request["input"] != shown):
            raise BandroomError("SING_REQUEST_TAKEN", f"Sing request {number} is not one this page is singing for {line.name} as it is",
                                where="request", hint="Nothing was kept for it. Read the song again.")
        require_sings(state, request["agent"], line.name)
        return request

    def _claim(self, body: dict[str, Any]) -> dict[str, Any]:
        """Claim an agent's sing request for this page (body {request}): only one that nothing happened to yet, asked no
        longer than ``CLAIM_SECONDS`` ago (SING_REQUEST_LATE otherwise: one the asking call gave up on is never sung),
        decided in the work's write so one page claims it or the asking call
        withdraws it, never both (SING_REQUEST_TAKEN). Claimed, it is finished at once as refused when its vocal track is
        gone, no longer as asked or no longer its agent's to have rendered; otherwise the page renders the track it names
        as asked, whatever the page shows."""
        ws, store = self.ws, self.store
        check_argument_names("/api/sing/claim", body, ("request",))
        number = _request_number(body.get("request"))
        deadline = monotonic() + TIMEOUT_S
        asked = sing_steps(ws, store, deadline, number)
        request = asked["request"]
        if asked["steps"]:
            raise BandroomError("SING_REQUEST_TAKEN", f"Sing request {number} was already claimed or withdrawn", where="request", hint="Nothing was done for it here.")
        if _asked_since(request["made"], utc_now()) > CLAIM_SECONDS:
            raise BandroomError("SING_REQUEST_LATE", f"Sing request {number} was asked more than {CLAIM_SECONDS} seconds ago", where="request",
                                hint="It is not sung: the agent that asked has been told it was not. It can ask again.")
        sing_step(ws, store, deadline, number, CLAIMED, {}, utc_now(), unless=(CLAIMED, WITHDRAWN))
        try:
            state = store.state
            name, _ = require_sings(state, request["agent"], track_named(state, request["track"]))
            if singing.line(state, name).input != request["input"]:
                raise BandroomError("SUNG_LINE_CHANGED", f"{name} changed since sing request {number} was asked", where="track",
                                    hint="Nothing was sung for it. The agent can read it and ask again.")
        except BandroomError as exc:
            sing_step(ws, store, deadline, number, FINISHED, {"outcome": "refused", "error": exc.to_dict()}, utc_now(), needs=(CLAIMED,), unless=(FINISHED,))
            raise
        return {"project": self._project(), "request": number, "track": request["track"], "name": name, "input": request["input"]}

    def _outcome(self, body: dict[str, Any]) -> dict[str, Any]:
        """Finish a sing request this page claimed with how it ended, when no render was kept for it (body {request,
        outcome, message}): ``failed`` (the models or a step failed) or ``confirmation_needed`` (its files changed, and
        only the person confirms rendering with them)."""
        check_argument_names("/api/sing/outcome", body, ("request", "outcome", "message"))
        number = _request_number(body.get("request"))
        outcome, message = body.get("outcome"), body.get("message")
        if outcome not in SING_OUTCOMES:
            raise BandroomError("BAD_ARGUMENT", f"'outcome' must be one of {', '.join(SING_OUTCOMES)}", where="outcome")
        if message is not None and not (isinstance(message, str) and len(message) <= MESSAGE_CHARS):
            raise BandroomError("BAD_ARGUMENT", f"'message' must be text of at most {MESSAGE_CHARS} characters", where="message")
        detail = {"outcome": outcome, **({"message": message} if message else {})}
        sing_step(self.ws, self.store, monotonic() + TIMEOUT_S, number, FINISHED, detail, utc_now(), needs=(CLAIMED,), unless=(FINISHED,))
        return {"project": self._project(), "request": number, "outcome": outcome}

    def _sing(self, track: str | None, shown: str | None, request: str | None) -> dict[str, Any]:
        """What the page renders the vocal track ``track`` (its id) with (``core.singing.plan``, ``core.singing.marked``:
        the track's request and the render it keeps), from the song as it is and the files of its voice, vocoder and
        lexicons as the Node reader reads them now (``engine.singing_inputs``), only while the track is what the page was
        given (``shown``: the track's ``input`` in the song read, or the input of the sing ``request`` the page claimed,
        ``_claimed``): words, marks, a voice, notes or a tempo changed since are not rendered in its place
        (SUNG_LINE_CHANGED); other changes to the song are no matter. When the track was rendered with this voice,
        vocoder or lexicon and other files than these, a predictor the voicebank no longer has, or one it has now that it
        was made without (``changed_from``: whatever render it keeps now), the answer names those. Nothing is rendered
        here: the page runs the models."""
        ws, store = self.ws, self.store
        deadline = monotonic() + TIMEOUT_S
        work = work_read(ws, store, deadline)  # the renders kept now, of the state of the revision they were read at
        state = store.state_of(work.revision, work=work.work)
        line = singing.line(state, _track_given(state, track))
        if shown != line.input:
            raise BandroomError("SUNG_LINE_CHANGED", f"{line.name} is not as the page shows it: it changed since the page read the song",
                                where="track", hint="Nothing was sung. Look at it again, then Sing.")
        if request is not None:
            self._claimed(_request_number(request), line, state, deadline, shown=shown)
        observed = singing_inputs(ws, store, deadline, **singing.inputs(line))
        part = next(part for part in vocals(state, sending(state), work) if part.name == line.name)
        return {"project": self._project(), **singing.marked(singing.plan(line, observed), part)}

    def _model(self, query: dict[str, str]) -> Answer:
        """The bytes of one model the vocal track ``track`` (its id) is sung with (``model``, by its name in
        ``core.singing.MODELS``), read from the configuration its voice or vocoder gives now, and given only when their
        SHA-256 is ``sha256``, the content its singing request named (VOICE_CHANGED otherwise)."""
        state = self.store.state
        name, record = vocal_named(state, _track_given(state, query.get("track")))
        model, sha256 = query.get("model"), query.get("sha256", "")
        where = singing.model_named(model)
        if len(sha256) != 64 or not set(sha256) <= SHA256_HEX:
            raise BandroomError("BAD_ARGUMENT", "sha256 must be the model's SHA-256 its singing request named, in lowercase hex", where="sha256")
        if "voice" not in record or "vocoder" not in record:
            raise singing.cannot(f"{name} names no voice or no vocoder", where="track")
        data = singing_model(self.ws, self.store, monotonic() + TIMEOUT_S, singing.configs(record), str(model), where, sha256)
        return self._bytes(data, "application/octet-stream", headers={"X-Model-Sha256": sha256})

    def _midi(self, built: ExportResult) -> Answer:
        """MIDI bytes with the revision they were built from (``X-Revision``), so the page knows which song it plays."""
        return self._bytes(built.data, "audio/midi", headers={"X-Revision": str(built.revision)})

    def _said_with(self, said: dict[str, Any], file: bytes) -> Answer:
        """A file with what is said of it, in one answer of one read: one line of JSON, then the file's bytes as they are
        (as the page sends a render, ``_keep``). What is said can be any length and hold names in any script."""
        return self._bytes(json_text(said, ensure_ascii=False).encode("utf-8") + b"\n" + file, "application/octet-stream")

    def _json(self, data: Any, status: int = 200) -> Answer:
        return self._bytes(json_text(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def _error(self, status: int, exc: BandroomError) -> Answer:
        return self._json({"error": exc.to_dict()}, status)

    def _bytes(self, data: bytes, content_type: str, status: int = 200, *, headers: dict[str, str] | None = None) -> Answer:
        """The one way every answer is made: its status, headers and whole body (the host sends it)."""
        return Answer(status, {"Content-Type": content_type, "Content-Length": str(len(data)), "Cache-Control": "no-store", **(headers or {})}, data)


# --- what the host serves -------------------------------------------------------------------------------------------

_opening: tuple[Workspace, EventStore] | None = None  # the project ``start`` set up, until the host listens for it
_studio: Studio | None = None  # the studio the host serves, once it listens


def start(ws: Workspace, port: int | None = None) -> None:
    """Set up the studio of the project ``ws`` and leave it to the host to serve until Ctrl+C: on ``port``, or without
    one on the first free port of PORT_TRIES from DEFAULT_PORT (``opened`` once it listens, ``not_opened`` when it
    cannot)."""
    global _opening
    _opening = (ws, EventStore.open(ws))
    ports = [port] if port is not None else list(range(DEFAULT_PORT, DEFAULT_PORT + PORT_TRIES))
    host.serve("studio", {"host": HOST, "ports": ports})


def opened(port: int) -> None:
    """The host listens on ``port``: the studio is served there from now on."""
    global _studio
    assert _opening is not None
    ws, store = _opening
    _studio = Studio(ws, store, port)
    print(f"Bandroom studio for {ws.root}", flush=True)
    print(f"Open {_studio.url}  (Ctrl+C to stop)", flush=True)


def not_opened(ports: list[int], code: str) -> int:
    """The host could listen on none of ``ports`` (``code``: the last system error, EADDRINUSE): told as a command's
    error, with the command's exit status."""
    from bandroom.cli import report

    report(BandroomError(
        "PORT_IN_USE",
        f"Cannot listen on {HOST}:{ports[0]}" + ("" if len(ports) == 1 else f"-{ports[-1]}") + f" ({host.strerror(code)})",
        hint="Another studio may already be running; open it, or pass --port with a free port.",
    ))
    return 1


async def handle(method: str, target: str, headers: str, body: Any) -> tuple[int, str, bytes]:
    """One request the host received (``headers``: as JSON, by lowercase name; ``body``: its bytes), answered: its
    status, its headers as JSON and its body."""
    assert _studio is not None
    answer = await _studio.handle(method, target, json.loads(headers), host.given_bytes(body))
    return answer.status, json.dumps(answer.headers), answer.body


def _query_project(query: dict[str, str]) -> dict[str, Any]:
    """The project a page request names in its query (``project``, the JSON of the project and work its song came
    with), as a request body names it (``Handling._made_in``)."""
    if "project" not in query:
        return {}
    try:
        return {"project": json.loads(query["project"])}
    except ValueError as exc:
        raise BandroomError("BAD_ARGUMENT", "project must be the project the page shows, as JSON", where="project") from exc


def _bank_row(soundfont: str, sha256: str, row: dict[str, Any] | None = None) -> dict[str, Any]:
    """A soundfont as the page names it: its path, its content and the bank it is loaded as (``bank_id``, the one
    place a bank's id is made)."""
    return {**(row or {}), "soundfont": soundfont, "sha256": sha256, "bank_id": bank_id(soundfont, sha256)}


def _sound_row(s: Sound, soundfont: str, sha256: str) -> dict[str, Any]:
    """A sound as the sound picker lists it, grouped by its General MIDI family (drum kits by themselves), from
    ``soundfont`` as read (``sha256``): ``instrument``, the numbers a track change names it by (``Sound.numbers``),
    with its ``program`` and ``bank`` as written from them (``written_patch``: a drum kit's bank is 0); ``patch``, the
    numbers the file sends for it (the same written numbers, with their bank LSB), which its preview sends; and
    ``mark``, how the picker knows it as the sound a part plays (``sound_mark``: by its soundfont's path and content)."""
    written = patch_numbers(written_patch(s.numbers))
    return {"name": s.name, "program": written["program"], "bank": written["bank"], "drums": s.drums, "group": "Drum kits" if s.drums else FAMILIES[family(s.program)],
            "instrument": s.numbers, "patch": written, "mark": sound_mark(soundfont, sha256, s.name, s.program, s.bank, s.drums)}
