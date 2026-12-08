"""The track screen's local web server (`bandroom studio`).

It binds to 127.0.0.1 only and refuses requests whose Host or Origin is not
this server, so other web pages cannot read or change the song. It serves the
screen's files, the song as JSON and MIDI, and the soundfont, so the browser
never talks to anything else.

The server makes no musical decisions: it reads the state through core and
hands it to the screen as it is. The screen writes the person's selection
(see ``core/selection.py``), track changes and undo/redo, which go through the
same core functions and rules as the MCP tools, recorded as the actor ``human``. After a
change to the song, ``common.mid`` is rewritten.
"""

from __future__ import annotations

import json
import shutil
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from bandroom.core.events import EventStore
from bandroom.core import history
from bandroom.core.exports import refresh_common_mid
from bandroom.core.selection import load_selection, save_selection
from bandroom.core.tracks import set_track
from bandroom.core.views import timeline
from bandroom.errors import BandroomError
from bandroom.export.smf import export_bytes
from bandroom.workspace import Workspace, bandroom_home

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


def find_soundfont() -> Path | None:
    folder = bandroom_home() / "soundfonts"
    fonts = sorted(folder.glob("*.sf2")) if folder.is_dir() else []
    preferred = [f for f in fonts if "generaluser" in f.name.lower()]
    return (preferred or fonts or [None])[0]


class StudioServer(HTTPServer):
    def __init__(self, ws: Workspace, store: EventStore, port: int = DEFAULT_PORT):
        self.ws = ws
        self.store = store
        self._status: dict[str, Any] | None = None
        super().__init__((HOST, port), StudioHandler)

    def status(self) -> dict[str, Any]:
        """The latest seq and whether undo and redo are possible. The screen asks every second, so the log is read only when it grew."""
        if self._status is None or self._status["seq"] != self.store.latest_seq():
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
        if not self._local_request():
            return
        path = urlsplit(self.path).path
        try:
            if path in ("/", "/index.html"):
                self._file(STATIC / "index.html")
            elif path.startswith("/static/"):
                self._static(path.removeprefix("/static/"))
            elif path == "/api/seq":
                self._json(self.server.status())
            elif path == "/api/song":
                self._json(timeline(self.server.store.state))
            elif path == "/api/song.mid":
                self._bytes(export_bytes(self.server.store.state).data, "audio/midi")
            elif path == "/api/soundfont":
                self._soundfont()
            elif path == "/api/selection":
                self._json({"selection": load_selection(self.server.ws, self.server.store.state)})
            else:
                self._error(404, BandroomError("NOT_FOUND", f"No such page: {path}"))
        except BandroomError as exc:
            self._error(400, exc)

    def do_POST(self) -> None:  # noqa: N802
        if not self._local_request():
            return
        path = urlsplit(self.path).path
        try:
            if path == "/api/selection":
                body = self._body()
                self._json({"selection": save_selection(self.server.ws, self.server.store.state, body.get("selection"))})
            elif path == "/api/track":
                body = self._body()
                track = body.get("track")
                if not isinstance(track, str):
                    raise BandroomError("BAD_ARGUMENT", "'track' is required", where="track")
                result = set_track(self.server.store, "human", track, instrument=body.get("instrument"), persona=body.get("persona"))
                self._json({**result, **refresh_common_mid(self.server.store, self.server.ws)})
            elif path in ("/api/undo", "/api/redo"):
                step = history.undo if path == "/api/undo" else history.redo
                result = step(self.server.store, "human")
                # The step is recorded; a MIDI file that cannot be written is told alongside it, not instead of it.
                self._json({**result, **refresh_common_mid(self.server.store, self.server.ws)})
            else:
                self._error(405, BandroomError("READ_ONLY", "This kind of edit is not available from the screen"))
        except BandroomError as exc:
            self._error(400, exc)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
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
            self._error(403, BandroomError("FORBIDDEN_ORIGIN", "Only this computer's Bandroom screen may use this server"))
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

    def _soundfont(self) -> None:
        font = find_soundfont()
        if font is None:
            folder = bandroom_home() / "soundfonts"
            self._error(
                404,
                BandroomError(
                    "NO_SOUNDFONT",
                    f"No .sf2 soundfont in {folder}",
                    hint=f"Download GeneralUser GS from https://www.schristiancollins.com and put the .sf2 file in {folder}.",
                ),
            )
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(font.stat().st_size))
        self.send_header("Cache-Control", "max-age=86400")
        self.send_header("X-Soundfont-Name", font.name)
        self.end_headers()
        with font.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)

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
