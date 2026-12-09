"""The studio's local web server (`bandroom studio`).

It binds to 127.0.0.1 only and refuses requests whose Host or Origin is not
this server, so other web pages cannot read or change the song. It serves the
studio's files, the song as JSON and MIDI, and the soundfonts, so the browser
never talks to anything else.

A track may play from any soundfont under ``soundfonts/``. The studio's
synthesizer holds them side by side: each soundfont but the default one is
sent with its presets moved to a bank LSB of its own, and the MIDI the studio
plays (``/api/playback.mid``) selects that bank LSB on the track. The MIDI
file the person downloads (``/api/song.mid``) is the standard one.

The server makes no musical decisions: it reads the state through core and
hands it to the studio as it is. The studio writes the person's selection
(see ``core/selection.py``), track changes and undo/redo, which go through the
same core functions and rules as the MCP tools, recorded as the author ``human``. After a
change to the song, ``common.mid`` is rewritten.
"""

from __future__ import annotations

import inspect
import json
import sys
import traceback
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from bandroom.core.events import EventStore
from bandroom.core.gm import FAMILIES
from bandroom.core import history
from bandroom.core.exports import refresh_common_mid
from bandroom.core.selection import load_selection, save_selection
from bandroom.core.tracks import set_track
from bandroom.core.views import timeline
from bandroom.core import tagging
from bandroom.core.tool_input import check_argument_names
from bandroom.errors import BandroomError
from bandroom.core.sounds import Sound
from bandroom.export.rmidi import rmidi_patch, rmidi_sounds
from bandroom.export.smf import export_bytes, soundfont_patch
from bandroom.soundfont import (
    chosen_soundfont, soundfont_sounds, soundfont_bytes, soundfont_list, studio_bank_lsb,
)
from bandroom.workspace import Workspace

MAX_BODY = 4096
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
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
# arguments that function takes after the store and the author.
TAG_ACTIONS = {
    "/api/tags/create": tagging.create_tag,
    "/api/tags/set": tagging.set_tag,
    "/api/tags/delete": tagging.delete_tag,
    "/api/tags/restore": tagging.restore_tag,
    "/api/memos/write": tagging.write_memo,
    "/api/memos/delete": tagging.delete_memo,
    "/api/memos/restore": tagging.restore_memo,
}


def call_as_person(store: EventStore, path: str, action: Callable[..., Any], body: dict[str, Any]) -> Any:
    """Call a core function as the person, with the request body as its arguments: names it does not take are refused,
    and so is one it needs that is missing."""
    params = list(inspect.signature(action).parameters.values())[2:]  # after the store and the author
    check_argument_names(path, body, [p.name for p in params])
    for p in params:
        if p.default is p.empty and p.name not in body:
            raise BandroomError("BAD_ARGUMENT", f"'{p.name}' is required", where=p.name)
    return action(store, "human", **body)

class StudioServer(HTTPServer):
    def __init__(self, ws: Workspace, store: EventStore, port: int = DEFAULT_PORT):
        self.ws = ws
        self.store = store
        self._status: dict[str, Any] | None = None
        super().__init__((HOST, port), StudioHandler)

    def status(self) -> dict[str, Any]:
        """The latest revision and whether undo and redo are possible. The studio asks every second, so the log is read only when it grew."""
        if self._status is None or self._status["revision"] != self.store.latest_revision():
            self._status = history.status(self.store)
        return self._status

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
            self._file(STATIC / "index.html")
        elif path.startswith("/static/"):
            self._static(path.removeprefix("/static/"))
        elif path == "/api/status":
            self._json(self.server.status())
        elif path == "/api/song":
            self._json(timeline(self.server.store.state))
        elif path == "/api/song.mid":
            self._bytes(export_bytes(self.server.store.state).data, "audio/midi")
        elif path == "/api/playback.mid":
            patch = soundfont_patch(studio_bank_lsb(self.server.ws))
            self._bytes(export_bytes(self.server.store.state, patch=patch).data, "audio/midi")
        elif path == "/api/rmidi.mid":
            patch = rmidi_patch(rmidi_sounds(self.server.store.state))
            self._bytes(export_bytes(self.server.store.state, patch=patch).data, "audio/midi")
        elif path == "/api/rmidi":
            self._json(self._rmidi())
        elif path == "/api/soundfonts":
            lsb = studio_bank_lsb(self.server.ws)
            listed = soundfont_list(self.server.ws)
            self._json({"soundfonts": [{**row, "bank_lsb": lsb.get(str(row["soundfont"]), 0)} for row in listed]})
        elif path == "/api/sounds":
            name, sounds = soundfont_sounds(self.server.ws, query.get("soundfont"))
            self._json({"soundfont": name, "sounds": [_sound_row(s) for s in sounds]})
        elif path == "/api/soundfont":
            self._soundfont(query.get("soundfont"), query.get("bank_lsb", "0"))
        elif path == "/api/selection":
            self._json({"selection": load_selection(self.server.ws, self.server.store.state)})
        else:
            self._error(404, BandroomError("NOT_FOUND", f"No such page: {path}"))

    def _post(self, path: str, query: dict[str, str]) -> None:
        if path == "/api/selection":
            body = self._body()
            check_argument_names("/api/selection", body, ("selection",))
            self._json({"selection": save_selection(self.server.ws, self.server.store.state, body.get("selection"))})
        elif path == "/api/track":
            body = self._body()
            check_argument_names("/api/track", body, ("track", "instrument", "soundfont", "owner"))
            track = body.get("track")
            if not isinstance(track, str):
                raise BandroomError("BAD_ARGUMENT", "'track' is required", where="track")
            result = set_track(
                self.server.store, "human", track, instrument=body.get("instrument"), soundfont=body.get("soundfont"),
                owner=body.get("owner"), sounds=lambda font=None: soundfont_sounds(self.server.ws, font),
            )
            self._json({**result, **refresh_common_mid(self.server.store, self.server.ws)})
        elif path in TAG_ACTIONS:
            self._json(call_as_person(self.server.store, path, TAG_ACTIONS[path], self._body()))
        elif path in ("/api/undo", "/api/redo"):
            step = history.undo if path == "/api/undo" else history.redo
            result = step(self.server.store, "human")
            # The step is recorded; a MIDI file that cannot be written is told alongside it, not instead of it.
            self._json({**result, **refresh_common_mid(self.server.store, self.server.ws)})
        else:
            self._error(405, BandroomError("NOT_AVAILABLE", "This kind of edit is not available from the studio"))

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise BandroomError("BAD_REQUEST", "Content-Length must be a whole number") from exc
        if length < 0:
            raise BandroomError("BAD_REQUEST", "Content-Length must not be negative")
        if length > MAX_BODY:
            raise BandroomError("TOO_LARGE", f"Request body over {MAX_BODY} bytes")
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
        if not bank_lsb.isdigit() or int(bank_lsb) > 127:
            raise BandroomError("BAD_ARGUMENT", "bank_lsb must be 0-127", where="bank_lsb")
        try:
            font, data = soundfont_bytes(self.server.ws, name, int(bank_lsb))
        except BandroomError as exc:  # no such soundfont, or not one that can be played: not found
            self._error(404, exc)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")  # the song's sound stays in the project folder, not in the browser
        self.send_header("X-Soundfont-Name", quote(font))  # percent-encoded: headers are Latin-1
        self.end_headers()
        self.wfile.write(data)

    def _rmidi(self) -> dict[str, Any]:
        """What the studio needs to build the RMIDI file: the sounds to copy and from which soundfont, and a file name."""
        ws, state = self.server.ws, self.server.store.state
        sounds = rmidi_sounds(state)
        for sound in sounds:  # each refused if it is gone; the default one stands for a sound that names none
            sound["soundfont"] = chosen_soundfont(ws, sound["soundfont"]).relative_to(ws.soundfonts_dir).as_posix()
        title = (state.get("song") or {}).get("title") or ws.root.name
        return {"sounds": sounds, "title": title}

    def _json(self, data: Any, status: int = 200) -> None:
        self._bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def _error(self, status: int, exc: BandroomError) -> None:
        self._json({"error": exc.to_dict()}, status)

    def _bytes(self, data: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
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
    store = EventStore.open(ws.db_path)
    try:
        server = _listen(ws, store, port)
        print(f"Bandroom studio for {ws.root}", flush=True)
        print(f"Open {server.url}  (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    finally:
        store.close()


def _listen(ws: Workspace, store: EventStore, port: int | None) -> StudioServer:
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


def _sound_row(s: Sound) -> dict[str, Any]:
    """A sound as the sound picker lists it, grouped by its General MIDI family (drum kits by themselves)."""
    return {"name": s.name, "program": s.program, "bank": 0 if s.drums else s.bank, "drums": s.drums, "group": "Drum kits" if s.drums else FAMILIES[s.program // 8]}
