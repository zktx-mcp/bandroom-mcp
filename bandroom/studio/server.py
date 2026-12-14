"""The studio's local web server (`bandroom studio`).

It binds to 127.0.0.1 only and refuses requests whose Host or Origin is not
this server, so other web pages cannot read or change the song. It serves the
studio's files, the song as JSON and MIDI, and the soundfonts, so the browser
never talks to anything else.

A track may name any soundfont under ``soundfonts/``. The studio's synthesizer
holds several side by side: ``studio_bank_lsb`` gives soundfonts other than the
default one bank LSBs of their own in list order, as far as it assigns them,
and leaves the rest without one. A performance (``engine.performance``) holds
the default soundfont and each readable soundfont the song names that has a
bank LSB, sent with its presets moved there, and the MIDI the studio plays
selects that bank LSB on the track. The song (``/api/song``) comes as one
answer from one read: the picture, what the synthesizer holds over it (the
engine's, ``engine.held``), and what the studio plays (``playback``, decided by
``engine.performance``): that MIDI and the banks it is played with, each known
by its content. The status the page polls names the performance too, so a
soundfont replaced with no change to the song is noticed. The MIDI file the
person downloads (``/api/song.mid``) is the standard one. Both come from the
one build (``export_bytes``), which chooses each route's numbers, and name the
revision they were built from.

The server makes no musical decisions: it reads the state through core and
hands it to the studio as it is. The studio writes the person's selection
(see ``core/selection.py``), track changes and undo/redo, which go through the
same core functions and rules as the MCP tools, recorded as the author ``human``. After a
change to the song, ``common.mid`` is rewritten.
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
from bandroom.core.exports import rmidi_plan, with_common_mid
from bandroom.core.selection import load_selection, save_selection
from bandroom.core.tracks import set_track_in_studio
from bandroom.core.views import timeline
from bandroom.core import tagging
from bandroom.core.tool_input import check_argument_names
from bandroom.engine import held, performance
from bandroom.core.held import BANK_ID, Bank
from bandroom.errors import BandroomError
from bandroom.jsonutil import json_text, whole_range
from bandroom.midi.numbers import DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTES
from bandroom.core.sounds import Sound
from bandroom.core.state import patch_numbers, written_patch
from bandroom.export.smf import ExportResult, export_bytes, soundfont_patch
from bandroom.soundfont import (
    request_sounds, soundfont_bytes, soundfont_digest, soundfont_folder, soundfont_list, soundfont_offer, studio_bank_lsb,
)
from bandroom.workspace import Workspace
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
            self._midi(export_bytes(self.server.store.state))
        elif path == "/api/rmidi":
            self._json(rmidi_plan(self.server.ws, self.server.store.state))
        elif path == "/api/soundfonts":
            folder = soundfont_folder(self.server.ws)  # one look at soundfonts/ for the list, the bank LSBs and the files
            lsb = studio_bank_lsb(self.server.ws, folder)
            listed = soundfont_list(self.server.ws, folder)
            # each with its bank LSB and its content (sha256), so the page loads a soundfont replaced under the same path
            # again: the content the row was read from (``soundfont_digest``)
            self._json({"soundfonts": [
                _bank_row(str(row["soundfont"]), soundfont_digest(self.server.ws, folder, str(row["soundfont"])), lsb, row)
                for row in listed
            ]})
        elif path == "/api/sounds":
            # the sounds with the content they were read from, from one read: the picker keeps them by it
            folder = soundfont_folder(self.server.ws)
            name, sounds, digest = soundfont_offer(self.server.ws, query.get("soundfont"), folder)
            lsb = studio_bank_lsb(self.server.ws, folder)
            self._json({**_bank_row(name, digest, lsb), "sounds": [_sound_row(s, name, digest, lsb) for s in sounds]})
        elif path == "/api/soundfont":
            self._soundfont(query.get("soundfont"), query.get("bank_lsb", "0"))
        elif path == "/api/selection":
            self._json({"selection": load_selection(self.server.ws, self.server.store.state)})
        else:
            self._error(404, BandroomError("NOT_FOUND", f"No such page: {path}"))

    def _post(self, path: str, query: dict[str, str]) -> None:
        act = self._edit(path)
        if act is None:
            self._error(405, BandroomError("NOT_AVAILABLE", "This kind of edit is not available from the studio"))
            return
        self._json(with_common_mid(self.server.store, self.server.ws, act))

    def _edit(self, path: str) -> Callable[[], dict[str, Any]] | None:
        """What a request to ``path`` asks, to be made as the person; None for a path that edits nothing."""
        store, ws = self.server.store, self.server.ws
        if path == "/api/selection":

            def select() -> dict[str, Any]:
                body = self._body()
                check_argument_names("/api/selection", body, ("selection",))
                return {"selection": save_selection(ws, store.state, body.get("selection"))}

            return select
        if path == "/api/track":
            change = functools.partial(set_track_in_studio, sounds=request_sounds(ws))  # one look at soundfonts/ for this edit
            return lambda: call_as_person(store, path, change, self._body(), takes=("track", "instrument", "soundfont", "owner"))
        if path in TAG_ACTIONS:
            return lambda: call_as_person(store, path, TAG_ACTIONS[path], self._body())
        if path in ("/api/undo", "/api/redo"):
            return lambda: write_answer((history.undo if path == "/api/undo" else history.redo)(store, "human"))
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

    # --- guards ---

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

    def _soundfont(self, name: str | None, bank_lsb: str) -> None:
        """A soundfont by its path (default: the default one), moved to ``bank_lsb`` for the synthesizer."""
        if not bank_lsb.isdigit() or int(bank_lsb) not in DATA_BYTES:
            raise BandroomError("BAD_ARGUMENT", f"bank_lsb must be {whole_range(DATA_BYTE_MIN, DATA_BYTE_MAX)}, got {bank_lsb!r}", where="bank_lsb")
        try:
            font, data, digest = soundfont_bytes(self.server.ws, name, int(bank_lsb))
        except BandroomError as exc:  # no such soundfont, or not one that can be played: not found
            self._error(404, exc)
            return
        # Not kept by the browser (``_bytes``): the song's sound stays in the project folder. The name is percent-encoded,
        # since headers are Latin-1; the hash is of the content these bytes were made from.
        self._bytes(data, "application/octet-stream", headers={"X-Soundfont-Name": quote(font), "X-Soundfont-Sha256": digest})

    def _status(self) -> dict[str, Any]:
        """Where the song is in its history, and the performance the studio plays now (null when there is none): what
        the page polls to know whether its picture and its sound are still current."""
        log, state = self.server.store.read()
        try:
            played = performance(self.server.ws, state).id
        except BandroomError:
            played = None
        return {**history.position(log, state).status(), "performance": played}

    def _song(self) -> dict[str, Any]:
        """The song from one read: the picture with what the synthesizer holds over it, and the performance the
        studio plays (``playback``), or why there is none."""
        ws, state = self.server.ws, self.server.store.state
        try:
            played = performance(ws, state)  # decided once for the picture and the playback alike
        except BandroomError as exc:
            return {**timeline(state, held(ws, state, exc)), "playback": {"unavailable": exc.to_dict()}}
        return {**timeline(state, held(ws, state, played)), "playback": played.to_dict()}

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


def _bank_row(soundfont: str, sha256: str, lsb: dict[str, int], row: dict[str, Any] | None = None) -> dict[str, Any]:
    """A soundfont as the page names it: its path, its content, the bank LSB the studio gives it and the bank it is
    loaded as when a performance loads it (``Bank.id``, the one place a bank's id is made). One the studio gives no
    bank LSB (``studio_bank_lsb``) has no bank id: its path and content only."""
    if soundfont not in lsb:
        return {**(row or {}), "soundfont": soundfont, "sha256": sha256}
    return {**(row or {}), **Bank(soundfont, sha256, lsb[soundfont]).describe(("soundfont", "bank_lsb", "sha256", "id"), BANK_ID)}


def _sound_row(s: Sound, soundfont: str, sha256: str, lsb: dict[str, int]) -> dict[str, Any]:
    """A sound as the sound picker lists it, grouped by its General MIDI family (drum kits by themselves), from
    ``soundfont`` as read (``sha256``) with the bank LSBs the studio gives (``lsb``): ``instrument``, the numbers a
    track change names it by (``Sound.numbers``), with its ``program`` and ``bank`` as written from them
    (``written_patch``: a drum kit's bank is 0); ``patch``, the numbers the studio's route sends for it
    (``soundfont_patch``), which its preview sends; and ``mark``, how the picker knows it as the sound a track plays
    (``Bank.mark``), only from a soundfont the studio gives a bank LSB, whether or not a performance loads it."""
    written = patch_numbers(written_patch(s.numbers))
    row = {"name": s.name, "program": written["program"], "bank": written["bank"], "drums": s.drums, "group": "Drum kits" if s.drums else FAMILIES[family(s.program)],
           "instrument": s.numbers, "patch": patch_numbers(soundfont_patch(lsb)({**s.numbers, "soundfont": soundfont}))}
    if soundfont in lsb:
        row["mark"] = Bank(soundfont, sha256, lsb[soundfont]).mark(s.name, s.program, s.bank, s.drums)
    return row
