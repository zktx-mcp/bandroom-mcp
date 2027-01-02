"""The studio's local web server (`bandroom-mcp studio`).

The Node host listens (``src/studio.mts``): on 127.0.0.1 only, each request handed whole to ``handle`` here, which gives
its whole answer, one request at a time; one that runs the engine awaits it. Requests whose Host or Origin is not this server are refused, so other web pages cannot read or
change the song. It serves the studio's files, the song as JSON and MIDI, and the soundfonts, so the browser never
talks to anything else.

A track may play from any soundfont under ``resources/``. A performance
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
as Play plays it (``bandroom.listening.song_wav``), the same bytes a whole-mix MCP export puts in the project; it is refused,
naming them, while vocal tracks switched on have no render. The browser saves it where the
person chooses, and the server writes nothing into the project for it. What an AI hears is the common audio output
too: no listening audio is kept, so there is none to play here.

A vocal track is rendered whole when the person asks in the page (Sing, or rendering before Play) or when an agent's
sing request the page claimed asks (``static/singing.js``), the track named by its id (``POST /api/sing``): the singing
engine, a process of its own, sings it beside the requests (``studio.rendering``), with the files the track's own voice,
vocoder and pronunciation settings name, never a path a request gives. The page asks how it goes (``GET /api/sing``); the
render is the server's to keep, in place of the one the track kept. A render is fetched by its id (``GET
/api/sing/render``), a track's expression as it is written and what the models of the render it plays were given when the
person asks on its head (``GET /api/sing/given``), and the song (``/api/song``) says which render each vocal track plays, its newest sing request and
what is switched off, from one read of the work paired with the state of the revision it was read at
(``core.vocals``). An agent's sing request (the
MCP tool sing) is claimed by one page only, while it is fresh and the track is still as asked and still the agent's
to have rendered (``POST /api/sing/claim``); how its render ended finishes it. The person switches tracks off and on, instrument and vocal, by id with ``/api/mute``; each
setting is kept with the work as it is now, apart from the song's history.

The server makes no musical decisions: it reads the state through core and
hands it to the studio as it is. The studio writes the person's selection
(see ``core/selection.py``), track changes, the mix (``/api/mix``: any tracks,
instrument and vocal, at once, one change) and tags and memos, which go through the same core
functions and rules as the MCP tools, recorded as the author ``human``.

A page shows the song of one project and one work (``EventStore.shown``: the project's ``.bandroom`` folder and the
work's filename and id, ``bandroom.works``), and every answer that belongs to them names them (``project``), so the page knows
what it shows: another project, or another work of this one, may be served at this address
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
from bandroom.core.answers import write_answer
from bandroom.core.exports import export_name
from bandroom.core.events import EventStore
from bandroom.core.gm import FAMILIES, family
from bandroom.core.rmidi import rmidi
from bandroom.core.selection import load_selection, save_selection
from bandroom.core.tracks import set_mix_in_studio, set_track_in_studio
from bandroom.core.views import expression_now, timeline
from bandroom.core import tagging
from bandroom.core.tool_input import check_argument_names
from bandroom.engine import TIMEOUT_S, Performance, held, keep_mutes, performance, render_evidence, render_samples, sing_step, sing_steps, work_look, work_read
from bandroom.engine import analysis, vocal
from bandroom.core import singing
from bandroom.core.events import utc_now
from bandroom.core.inputs import track_named
from bandroom.core.lyrics import vocal_named
from bandroom.core.rules import require_sings, require_unlocked
from bandroom.core.vocals import CLAIM_SECONDS, CLAIMED, FINISHED, WITHDRAWN, Work, mute_rows, muted, told_given, vocals
from bandroom.jsonutil import decimal_whole
from bandroom.core.held import bank_id, sound_mark
from bandroom.errors import BandroomError
from bandroom.jsonutil import json_text
from bandroom.core.sounds import Sound
from bandroom.core.state import TRACK_LOCKS_SET, WORK_LOCK_SET, patch_numbers, work_locked, written_patch
from bandroom.export.smf import ExportResult, export_bytes, sending
from bandroom.soundfont import general_midi, request_sounds, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_list, soundfont_offer
from bandroom.workspace import Workspace, gate, resolved
from bandroom.listening import song_wav
from bandroom.studio import DEFAULT_PORT, HOST
from bandroom.studio.rendering import Renderings, kept_work

PORT_TRIES = 20
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
}


def static_folder() -> PurePosixPath:
    """The studio's own files (``bandroom/studio/static``), on this computer's disk."""
    return PurePosixPath(host.root()).joinpath("bandroom", "studio", "static")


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
    "/api/tags/create": tagging.create_tag,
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
        self.renderings = Renderings(ws, store)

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
                query = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
                if self.method == "GET":
                    return await self._get(url.path, query)
                if self.method == "POST":
                    return await self._post(url.path)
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
        if path == "/api/engine-notices":
            # The package includes the notices even before the person chooses to download the engine.
            root = PurePosixPath(host.root())
            files = ["THIRD_PARTY_NOTICES.txt", "SOURCE-AVAILABILITY.md"]
            files.extend(f"LICENSES/{name}" for name, kind in sorted(host.list_dir(root / "LICENSES")) if kind == "file" and name.endswith(".txt"))
            text = b"\n\n".join(name.encode("utf-8") + b"\n\n" + host.read_bytes(root / name, nofollow=True) for name in files)
            return self._bytes(text, "text/plain; charset=utf-8")
        if path == "/api/works":
            return self._json({**works.get_works(self.ws), "folder": self.ws.root.name})
        if path in ("/api/status", "/api/song"):
            if "project" in query:
                self._made_in(_query_project(query))
            else:
                # Initial page load. Only an absent filename permits sole-work discovery.
                self._stack.enter_context(self.store.expecting(query.get("work"), file=query.get("file")))
            return self._json(self._status() if path == "/api/status" else await self._song())
        if path == "/api/song.mid":
            self._made_in(_query_project(query))  # the download of the song the page shows
            return self._midi(export_bytes(self.store.state))
        if path == "/api/song.wav":
            self._made_in(_query_project(query))  # the finished song the page shows
            self._folder()
            said, wav = await song_wav(self.ws, self.store)
            self.store.require_work(said["work"], file=said["file"])
            return self._bytes(wav, "audio/wav", headers={"X-Revision": str(said["revision"])})
        if path == "/api/rmidi":
            self._made_in(_query_project(query))
            self._folder()
            said, file = await rmidi(self.ws, self.store.state)
            self.store.latest_revision()  # still the page’s file after packaging
            return self._json(said, 400) if file is None else self._said_with(said, file)
        if path == "/api/soundfonts":
            self._made_in(_query_project(query))  # what the sound picker offers for a track of the song the page shows
            self._folder()
            folder = soundfont_folder(self.ws)  # one look at resources/ for the list and the files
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
            marked = general_midi(self.ws, digest)
            return self._json({**_bank_row(name, digest), "general_midi": marked, "sounds": [_sound_row(s, name, digest, marked is True) for s in sounds]})
        if path == "/api/soundfont":
            self._folder()
            return self._soundfont(query.get("soundfont"))
        if path == "/api/selection":
            self._made_in(_query_project(query))  # read for the song the page shows
            self._folder()
            state = self.store.state
            return self._json({"selection": load_selection(self.ws, state, self._work_id())})
        if path == "/api/sing":
            self._made_in(_query_project(query))  # how a render of the song the page shows goes
            project = self._project()
            return self._json({"project": project, "run": self.studio.renderings.told(project)})
        if path == "/api/sing/render":
            self._made_in(_query_project(query))  # a line the song the page shows names
            return self._render(query.get("render"))
        if path == "/api/sing/given":
            self._made_in(_query_project(query))  # what the render a vocal track of the song the page shows plays was given
            self._folder()
            return self._json(self._given(query.get("track")))
        return self._error(404, BandroomError("NOT_FOUND", f"No such page: {path}"))

    async def _post(self, path: str) -> Answer:
        if path in ("/api/download_singing_engine", "/api/download_transcription", "/api/download_separation"):
            body = self._gesture()
            check_argument_names(path, body, ("consent",))
            self._folder()
            consent = body.get("consent")
            if path == "/api/download_singing_engine":
                return self._json(vocal.download_singing_engine(consent))
            return self._json(analysis.download(path.removeprefix("/api/download_"), consent))
        if path in ("/api/sing", "/api/sing/claim"):
            body = self._gesture()
            self._folder()
            return self._json(self._claim(body) if path == "/api/sing/claim" else await self._sing(body))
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
                with gate(ws):
                    state = store.state
                    return {"selection": save_selection(ws, state, body.get("selection"), self._work_id())}

            return select
        if path == "/api/work_lock":
            return lambda: write_answer(store.append("human", WORK_LOCK_SET, self._gesture()))
        if path == "/api/track_locks":
            return lambda: write_answer(store.append("human", TRACK_LOCKS_SET, self._gesture()))
        if path == "/api/track":

            def track() -> dict[str, Any]:
                body = self._gesture()
                sounds = request_sounds(ws)  # one look at resources/ for this edit, taken when it needs one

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

                mutes = kept_work(keep)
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
        when the person acted) must be the project this server has open and the work at that filename (``EventStore.shown_here``):
        nothing is done for a request made on another project's song, or on another work's. The rest of the request is
        done on that work only (``EventStore.expecting``): a work put in place meanwhile is refused (WORK_REPLACED)."""
        if "project" not in given:
            raise BandroomError("BAD_ARGUMENT", "'project' is required: the project of the song the page shows", where="project")
        self._stack.enter_context(self.store.shown_here(given["project"], hint="Nothing was done. Check the project and open the intended work."))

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
        that is (work_target), and whether the singing engine is ready on this computer, or why not."""
        state = self.store.state
        shown = self._project()
        assert self.store.work is not None
        target = {**self.store.work.to_dict(), "folder": self.ws.root.name, "path": str(self.ws.works_dir / self.store.work.file)}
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
            return {"project": shown, "revision": state["revision"], **played, "work": work, "work_target": target, **vocal.readiness(),
                    "transcription": analysis.readiness("transcription"), "separation": analysis.readiness("separation")}

    def _project(self) -> dict[str, Any]:
        """The project this server reads and the work it read last (``EventStore.shown``). Every answer that belongs to
        them names them, so the page knows what it shows; another project or work may be served at this address later."""
        return self.store.shown

    async def _song(self) -> dict[str, Any]:
        """The song from one read: the picture with what the synthesizer holds over it, and the performance the
        studio plays (``playback``), or why there is none. A soundfont the held read finds missing, unreadable or
        changed refuses the playback of this same answer (``Held.refused``); a run that could not be made leaves it, but
        where a sound cannot be played and only a run tells whose notes need it (``Performance.withheld``). The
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
        assert store.work is not None
        file = store.work.file
        source = {"project": self._project(), "file": file, "work_locked": work_locked(state), "downloads": {ext: export_name(file, ext) for ext in ("mid", "wav", "rmi")}}
        try:
            played = self._performance(state)  # decided once for the picture and the playback alike
        except BandroomError as exc:
            return {**source, **timeline(state, await held(ws, state, exc), work), "playback": {"unavailable": exc.to_dict()}}
        read = await held(ws, state, played)
        # Play with the tracks switched off as the work keeps them; when they cannot be read, as if none were. A
        # playback refused names its performance still, as the status does, so the page reads it again only when that
        # or what is switched off changes
        withheld = played.withheld(muted(state, work) if isinstance(work, Work) else (), read.needs)
        why = withheld.to_dict() if withheld is not None else read.refused
        return {**source, **timeline(state, read, work),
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
        """What a vocal track (``track``: its id) is sung with, when the person asks for it on that track's head: the
        expression written for it now (``expression``: ``core.views.expression_now``), and with the id of the render it
        plays (``render``; null when it plays none) what that one's models were given (``core.vocals.told_given``: or why
        its evidence cannot be read); from one read of the work paired with the state of the revision it was read at, as
        the song is read."""
        ws, store = self.ws, self.store
        deadline = monotonic() + TIMEOUT_S
        work = work_read(ws, store, deadline)
        state = store.state_of(work.revision, work=work.work)
        name, _ = vocal_named(state, _track_given(state, track))
        part = next(part for part in vocals(state, sending(state), work) if part.name == name)
        told = {} if part.current is None else told_given(part.current, functools.partial(render_evidence, ws, store, deadline))
        return {"project": self._project(), "track": part.id, "name": name, "render": None if part.current is None else part.current["id"],
                "expression": expression_now(state, part.id), **told}

    async def _sing(self, body: dict[str, Any]) -> dict[str, Any]:
        """Start rendering a vocal track (body {track: its id, input: what the page was given of it, request: the sing
        request it claimed, confirmed: the changed files the person confirmed}; ``studio.rendering``): the render as it
        starts, which ``GET /api/sing`` tells of from then on."""
        check_argument_names("/api/sing", body, ("track", "input", "request", "confirmed"))
        request, confirmed = body.get("request"), body.get("confirmed")
        if confirmed is not None and not isinstance(confirmed, str):
            raise BandroomError("BAD_ARGUMENT", "'confirmed' must be the files a render asked to confirm", where="confirmed")
        track = track_named(self.store.state, body.get("track"), where="track")
        run = await self.studio.renderings.start(self._project(), track, body.get("input"), None if request is None else _request_number(request), confirmed)
        return {"project": self._project(), "run": run}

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
            require_unlocked(state)
            name, _ = require_sings(state, request["agent"], track_named(state, request["track"]))
            if singing.line(state, name).input != request["input"]:
                raise BandroomError("SUNG_LINE_CHANGED", f"{name} changed since sing request {number} was asked", where="track",
                                    hint="Nothing was sung for it. The agent can read it and ask again.")
        except BandroomError as exc:
            sing_step(ws, store, deadline, number, FINISHED, {"outcome": "refused", "error": exc.to_dict()}, utc_now(), needs=(CLAIMED,), unless=(FINISHED,))
            raise
        return {"project": self._project(), "request": number, "track": request["track"], "name": name, "input": request["input"]}

    def _midi(self, built: ExportResult) -> Answer:
        """MIDI bytes with the revision they were built from (``X-Revision``), so the page knows which song it plays."""
        return self._bytes(built.data, "audio/midi", headers={"X-Revision": str(built.revision)})

    def _said_with(self, said: dict[str, Any], file: bytes) -> Answer:
        """A file with what is said of it, in one answer of one read: one line of JSON, then the file's bytes as they
        are. What is said can be any length and hold names in any script."""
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


async def advance() -> None:
    """The singing engine wrote something or ended (``src/studio.mts``): taken between two requests."""
    assert _studio is not None
    await _studio.renderings.advance()


def closing() -> None:
    """The studio is being stopped."""
    assert _studio is not None
    _studio.renderings.close()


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


def _sound_row(s: Sound, soundfont: str, sha256: str, general_midi: bool) -> dict[str, Any]:
    """A sound as the sound picker lists it, grouped by its General MIDI family where the soundfont is a General MIDI one
    (``general_midi``) and as one group otherwise (drum kits by themselves), from ``soundfont`` as read (``sha256``):
    ``instrument``, the numbers a track change names it by (``Sound.numbers``),
    with its ``program`` and ``bank`` as written from them (``written_patch``: a drum kit's bank is 0); ``patch``, the
    numbers the file sends for it (the same written numbers, with their bank LSB), which its preview sends; and
    ``mark``, how the picker knows it as the sound a part plays (``sound_mark``: by its soundfont's path and content)."""
    written = patch_numbers(written_patch(s.numbers))
    group = "Drum kits" if s.drums else FAMILIES[family(s.program)] if general_midi else "Sounds"
    return {"name": s.name, "program": written["program"], "bank": written["bank"], "drums": s.drums, "group": group,
            "instrument": s.numbers, "patch": written, "mark": sound_mark(soundfont, sha256, s.name, s.program, s.bank, s.drums)}
