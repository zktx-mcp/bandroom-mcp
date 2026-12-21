"""The studio's local web server (`bandroom studio`).

It binds to 127.0.0.1 only and refuses requests whose Host or Origin is not
this server, so other web pages cannot read or change the song. It serves the
studio's files, the song as JSON and MIDI, and the soundfonts, so the browser
never talks to anything else.

A track may name any soundfont under ``soundfonts/``. A performance
(``engine.performance``) holds the default soundfont and each soundfont the
song's instrument uses name, each as it is (its own numbers) and known by its
content, and binds each use's bank select to the bank of its soundfont. The
song (``/api/song``) comes as one answer from one read: the picture, what the
synthesizer holds over it (the engine's, ``engine.held``), and what the studio
plays (``playback``, decided by ``engine.performance``): the schedule of the
standard MIDI file's messages and the banks it is played with. A soundfont a use
needs that is missing, unreadable or changed leaves no performance: the
playback says why, and nothing is played in its place. The status the page
polls names the performance too, so a soundfont replaced with no change to the
song is noticed. The MIDI file the person downloads (``/api/song.mid``) is the
same standard one. Both come from the one build (``export_bytes``) and name the
revision they were built from; the browser saves the download where the person
chooses. The server writes no MIDI file into the project.

The person lets an AI listen, or stops it, here only (``/api/listening``), and plays each common audio output released
for an AI, by its output number, as the very bytes that were released (``/api/listening/output``; ``bandroom.listening``).

The server makes no musical decisions: it reads the state through core and
hands it to the studio as it is. The studio writes the person's selection
(see ``core/selection.py``), track changes and undo/redo, which go through the
same core functions and rules as the MCP tools, recorded as the author ``human``.

A project is the event log the server has open. Each request the page makes for the person (an edit, the selection,
a download) names the project its song came with when the person acted, and is done only for that project
(``_made_in``); what is kept beside the log (soundfonts, the selection) is read or written only while the folder still
holds that log (``_folder``).
"""

from __future__ import annotations

import functools
import inspect
import json
import sys
import traceback
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from bandroom.core.answers import write_answer
from bandroom.core.events import EventStore
from bandroom.core.gm import FAMILIES, family
from bandroom.core import history
from bandroom.core.rmidi import rmidi
from bandroom.core.selection import load_selection, save_selection
from bandroom.core.tracks import set_track_in_studio
from bandroom.core.views import timeline
from bandroom.core import tagging
from bandroom.core.tool_input import check_argument_names
from bandroom.engine import Performance, held, performance
from bandroom.core.held import bank_id, sound_mark
from bandroom.errors import BandroomError
from bandroom.jsonutil import json_text
from bandroom.core.sounds import Sound
from bandroom.core.state import patch_numbers, written_patch
from bandroom.export.smf import ExportResult, export_bytes
from bandroom.soundfont import request_sounds, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_list, soundfont_offer
from bandroom.workspace import Workspace
from bandroom import listening
from bandroom.studio import DEFAULT_PORT, HOST

PORT_TRIES = 20
STATIC = Path(__file__).parent / "static"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
}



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

class StudioServer(HTTPServer):
    def __init__(self, ws: Workspace, store: EventStore, port: int = DEFAULT_PORT):
        self.ws = ws
        self.store = store
        super().__init__((HOST, port), StudioHandler)

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_port}/"

    def allowed_hosts(self) -> set[str]:
        port = self.server_port
        return {f"{HOST}:{port}", f"localhost:{port}"}


class StudioHandler(BaseHTTPRequestHandler):
    server: StudioServer
    server_version = "bandroom-studio"

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        self._answer(self._get)

    def do_POST(self) -> None:  # noqa: N802
        self._answer(self._post)

    def _answer(self, handle: Callable[[str, dict[str, str]], None]) -> None:
        """Every request gets an answer: an error the person can act on is 400 with {code, message, where, hint},
        one Bandroom did not expect is 500 (its details go to the studio's error output)."""
        if not self._local_request():
            return
        url = urlsplit(self.path)
        try:
            handle(url.path, {k: v[-1] for k, v in parse_qs(url.query).items()})
        except BandroomError as exc:
            self._error(400, exc)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self._error(500, BandroomError("INTERNAL_ERROR", "The studio server failed to answer", hint="Reload the page; `bandroom doctor` checks the project."))

    def _get(self, path: str, query: dict[str, str]) -> None:
        if path in ("/", "/index.html"):
            page = (STATIC / "index.html").read_text(encoding="utf-8").replace("IMPORTS", (STATIC / "vendor" / "imports.json").read_text(encoding="utf-8"), 1)
            self._bytes(page.encode("utf-8"), TYPES[".html"])
        elif path.startswith("/static/"):
            self._static(path.removeprefix("/static/"))
        elif path == "/api/status":
            self._json(self._status())
        elif path == "/api/song":
            self._json(self._song())
        elif path == "/api/song.mid":
            self._made_in(_query_project(query))  # the download of the song the page shows
            self._midi(export_bytes(self.server.store.state))
        elif path == "/api/rmidi":
            self._made_in(_query_project(query))
            self._folder()
            result = rmidi(self.server.ws, self.server.store.state)
            self._json(result, 400 if "error" in result else 200)
        elif path == "/api/soundfonts":
            self._made_in(_query_project(query))  # what the sound picker offers for a track of the song the page shows
            self._folder()
            folder = soundfont_folder(self.server.ws)  # one look at soundfonts/ for the list and the files
            listed = soundfont_list(self.server.ws, folder)
            # each with its content (sha256), so the page loads a soundfont replaced under the same path again: the
            # content the row was read from (``soundfont_digest``); a row that says why it cannot be read has none
            self._json({"soundfonts": [
                row if "error" in row else _bank_row(str(row["soundfont"]), soundfont_digest(self.server.ws, folder, str(row["soundfont"])), row)
                for row in listed
            ]})
        elif path == "/api/sounds":
            self._made_in(_query_project(query))
            self._folder()
            # the sounds with the content they were read from, from one read: the picker keeps them by it
            name, sounds, digest = soundfont_offer(self.server.ws, query.get("soundfont"), soundfont_folder(self.server.ws))
            self._json({**_bank_row(name, digest), "sounds": [_sound_row(s, name, digest) for s in sounds]})
        elif path == "/api/soundfont":
            self._folder()
            self._soundfont(query.get("soundfont"))
        elif path == "/api/selection":
            self._made_in(_query_project(query))  # read for the song the page shows
            self._folder()
            self._json({"selection": load_selection(self.server.ws, self.server.store.state)})
        elif path == "/api/listening":
            self._json({"project": self._project(), **listening.listening(self.server.ws, self.server.store)})
        elif path == "/api/listening/output":
            self._output(query.get("output_id"))
        else:
            self._error(404, BandroomError("NOT_FOUND", f"No such page: {path}"))

    def _post(self, path: str, query: dict[str, str]) -> None:
        act = self._edit(path)
        if act is None:
            self._error(405, BandroomError("NOT_AVAILABLE", "This kind of edit is not available from the studio"))
            return
        self._json(act())

    def _edit(self, path: str) -> Callable[[], dict[str, Any]] | None:
        """What a request to ``path`` asks, to be made as the person; None for a path that edits nothing. Each of the
        person's edits is of the project the page made it in (``_gesture``)."""
        store, ws = self.server.store, self.server.ws
        if path == "/api/selection":

            def select() -> dict[str, Any]:
                body = self._gesture()
                check_argument_names(path, body, ("selection",))
                self._folder()  # the selection is kept in this project's folder
                return {"selection": save_selection(ws, store.state, body.get("selection"))}

            return select
        if path == "/api/track":

            def track() -> dict[str, Any]:
                body = self._gesture()
                sounds = request_sounds(ws)  # one look at soundfonts/ for this edit, taken when it needs one

                def found(soundfont: str | None = None) -> Any:
                    self._folder()  # a sound is found in this project's soundfonts only
                    return sounds(soundfont)

                change = functools.partial(set_track_in_studio, sounds=found)
                return call_as_person(store, path, change, body, takes=("track", "instrument", "soundfont", "owner"))

            return track
        if path in TAG_ACTIONS:
            return lambda: call_as_person(store, path, TAG_ACTIONS[path], self._gesture())
        if path in ("/api/undo", "/api/redo"):

            def step() -> dict[str, Any]:
                check_argument_names(path, self._gesture(), ())  # a step takes nothing but where it was asked
                return write_answer((history.undo if path == "/api/undo" else history.redo)(store, "human"))

            return step
        if path == "/api/listening":

            def allow() -> dict[str, Any]:
                body = self._body()
                check_argument_names(path, body, ("allowed", "project"))
                return listening.set_allowed(ws, store, body.get("allowed"), body.get("project"))

            return allow
        return None

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise BandroomError("BAD_REQUEST", "Content-Length must be a whole number") from exc
        if length < 0:
            raise BandroomError("BAD_REQUEST", "Content-Length must not be negative")
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError as exc:
            raise BandroomError("BAD_JSON", "The request body is not JSON") from exc
        if not isinstance(body, dict):
            raise BandroomError("BAD_JSON", "The request body must be a JSON object")
        return body

    def _gesture(self) -> dict[str, Any]:
        """The body of a request the page makes for one of the person's gestures, checked to be of this server's
        project (``_made_in``) and without that project: the rest is what the gesture asks."""
        body = self._body()
        self._made_in(body)
        del body["project"]
        return body

    # --- guards ---

    def _made_in(self, given: dict[str, Any]) -> None:
        """The project a page request was made in (``project``: the one the song it shows came with, as it was when the
        person acted) must be the project this server has open (``EventStore.shown_here``): nothing is done for a
        request made on another project's song."""
        if "project" not in given:
            raise BandroomError("BAD_ARGUMENT", "'project' is required: the project of the song the page shows", where="project")
        self.server.store.shown_here(given["project"], hint="Nothing was done. Reload the studio page, check the song it shows, and do it there again.")

    def _folder(self) -> None:
        """The project folder must still hold the log this server reads (``EventStore.project_at``) before what is kept
        beside it (the soundfonts, the selection) is read or written for its song: PROJECT_REPLACED otherwise."""
        self.server.store.project_at(self.server.ws.db_path, where="project")

    def _performance(self, state: dict[str, Any]) -> Performance:
        """The performance of ``state`` (``engine.performance``), with this project's soundfonts only (``_folder``)."""
        self._folder()
        return performance(self.server.ws, state)

    def _local_request(self) -> bool:
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        allowed = self.server.allowed_hosts()
        if host not in allowed or (origin is not None and origin not in {f"http://{h}" for h in allowed}):
            self._error(403, BandroomError("FORBIDDEN_ORIGIN", "Only this computer's Bandroom studio may use this server"))
            return False
        return True

    # --- responses ---

    def _static(self, rel: str) -> None:
        target = (STATIC / rel).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            self._error(404, BandroomError("NOT_FOUND", f"No such file: {rel}"))
            return
        self._file(target)

    def _file(self, path: Path) -> None:
        self._bytes(path.read_bytes(), TYPES.get(path.suffix, "application/octet-stream"))

    def _soundfont(self, name: str | None) -> None:
        """A soundfont's file as it is, by its path (default: the default one)."""
        try:
            font, data, digest = soundfont_bytes(self.server.ws, name)
        except BandroomError as exc:  # no such soundfont, or not one that can be played: not found
            self._error(404, exc)
            return
        # Not kept by the browser (``_bytes``): the song's sound stays in the project folder. The name is percent-encoded,
        # since headers are Latin-1; the hash is of the content these bytes were made from.
        self._bytes(data, "application/octet-stream", headers={"X-Soundfont-Name": quote(font), "X-Soundfont-Sha256": digest})

    def _status(self) -> dict[str, Any]:
        """Where the song is in its history, and the performance the studio plays now, or, when there is none, why
        (``unavailable``, as the song's playback says it): what the page polls to know whether its picture and its
        sound are still current, and of which project (``_project``). A refusal changed with no change to the song (a
        soundfont put in place, or another one missing) is noticed as one performance replaced by another is; the same
        refusal again is the same."""
        log, state = self.server.store.read()
        try:
            played: dict[str, Any] = {"performance": self._performance(state).id}
        except BandroomError as exc:
            played = {"performance": None, "unavailable": exc.to_dict()}
        return {"project": self._project(), **history.position(log, state).status(), **played,
                "listening": listening.status(self.server.ws, self.server.store)}

    def _project(self) -> list[int] | None:
        """The project this server reads (``EventStore.project``). Every answer that belongs to one project names it, so
        the page knows what it shows; another project may be served at this address later."""
        return self.server.store.project

    def _output(self, output_id: str | None) -> None:
        """A common audio output as it was released for an AI, by its output number: the stored WAV bytes, checked
        against the SHA-256 its release recorded. None by that number, or not as it was kept, is not found (404); what
        cannot be read or refused otherwise is answered as any other error (400)."""
        try:
            entry, data = listening.output_audio(self.server.ws, self.server.store, output_id)
        except BandroomError as exc:
            if exc.code not in ("NO_SUCH_OUTPUT", "OUTPUT_CHANGED"):
                raise
            self._error(404, exc)
            return
        self._bytes(data, "audio/wav", headers={"X-Output-Id": str(entry["output_id"]), "X-Output-Sha256": entry["sha256"]})

    def _song(self) -> dict[str, Any]:
        """The song from one read: the picture with what the synthesizer holds over it, and the performance the
        studio plays (``playback``), or why there is none. A soundfont the held read finds missing, unreadable or
        changed refuses the playback of this same answer (``Held.refused``); a run that could not be made leaves it."""
        ws, state, project = self.server.ws, self.server.store.state, self._project()
        try:
            played = self._performance(state)  # decided once for the picture and the playback alike
        except BandroomError as exc:
            return {"project": project, **timeline(state, held(ws, state, exc)), "playback": {"unavailable": exc.to_dict()}}
        read = held(ws, state, played)
        return {"project": project, **timeline(state, read), "playback": {"unavailable": read.refused} if read.refused else played.to_dict()}

    def _midi(self, built: ExportResult) -> None:
        """MIDI bytes with the revision they were built from (``X-Revision``), so the page knows which song it plays."""
        self._bytes(built.data, "audio/midi", headers={"X-Revision": str(built.revision)})

    def _json(self, data: Any, status: int = 200) -> None:
        self._bytes(json_text(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def _error(self, status: int, exc: BandroomError) -> None:
        self._json({"error": exc.to_dict()}, status)

    def _bytes(self, data: bytes, content_type: str, status: int = 200, *, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # Polling would flood the log; only report failures.
        if str(code)[:1] in ("4", "5"):
            sys.stderr.write(f"studio: {self.command} {self.path} -> {code}\n")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        sys.stderr.write(f"studio: {format % args}\n")


def run_studio(ws: Workspace, port: int | None = None) -> None:
    """Serve until Ctrl+C. Without a port, use the first free one from DEFAULT_PORT."""
    with EventStore.open(ws.db_path) as store:
        server = listen(ws, store, port)
        print(f"Bandroom studio for {ws.root}", flush=True)
        print(f"Open {server.url}  (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


def listen(ws: Workspace, store: EventStore, port: int | None) -> StudioServer:
    """A studio server on this port; without one, on the first free port of PORT_TRIES from DEFAULT_PORT."""
    candidates = [port] if port is not None else range(DEFAULT_PORT, DEFAULT_PORT + PORT_TRIES)
    last: OSError | None = None
    for candidate in candidates:
        try:
            return StudioServer(ws, store, candidate)
        except OSError as exc:
            last = exc
    raise BandroomError(
        "PORT_IN_USE",
        f"Cannot listen on {HOST}:{candidates[0]}" + ("" if port is not None else f"-{candidates[-1]}") + f" ({last.strerror if last else ''})",
        hint="Another studio may already be running; open it, or pass --port with a free port.",
    )


def _query_project(query: dict[str, str]) -> dict[str, Any]:
    """The project a page request names in its query (``project``, the JSON of the project its song came with), as a
    request body names it (``StudioHandler._made_in``)."""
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
