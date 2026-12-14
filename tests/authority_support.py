"""MCP and studio requests on one project, plus independent MIDI and engine readers."""

from __future__ import annotations

import base64
import functools
import io
import json
import subprocess
from http.client import HTTPResponse
from pathlib import Path
from urllib.parse import urlencode

import mido

from bandroom.studio.server import StudioHandler, StudioServer
from .conftest import Session, new_occurrences, payload, tool

Q = 480
BAR = 4 * Q
DEFAULT = "Main.sf2"
SOUNDS = (("House Piano", 0, 0), ("Solo Bow", 40, 0), ("Air Flute", 73, 0), ("House Kit", 0, 128))


def ask(session: Session, name: str, **args):
    return payload(tool(session, name, args))


def start(session, bars=2, **fields):
    order = new_occurrences("A")
    result = ask(session, "set_structure", sections=[{"name": "A", "bars": bars, **fields}], occurrences=order)
    return result["occurrences"][0]["id"]


def write(session, track="Lead", *, section="A", notes=None, **fields):
    if notes is None:
        notes = [{"position": "1:1:0", "pitch": 60, "duration": "4n"}]
    clip = {"section": section, "kind": "notes", "notes": notes, **fields}
    return ask(session, "write_clips", track=track, clips=[clip])


class _Stream:
    """The socket interface used by the HTTP request handler and response reader."""

    def __init__(self, data):
        self.input = io.BytesIO(data)
        self.output = io.BytesIO()

    def makefile(self, *args):
        return self.input

    def sendall(self, data):
        self.output.write(data)


def request(session, path, body=None):
    """Exercise HTTP parsing, routing, action dispatch and serialization without binding a port."""
    server = StudioServer.__new__(StudioServer)
    server.ws, server.store, server.server_port = session["ws"], session["store"], 8765
    method = "GET" if body is None else "POST"
    data = b"" if body is None else json.dumps(body).encode()
    headers = (f"{method} /api/{path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\n"
               f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n")
    stream = _Stream(headers.encode() + data)
    StudioHandler(stream, ("127.0.0.1", 0), server)
    with HTTPResponse(_Stream(stream.output.getvalue())) as response:
        response.begin()
        return response.status, response.read(), response.headers


def studio(session, path="song", body=None):
    status, data, _ = request(session, path, body)
    assert status == 200, (path, data[:500])
    return json.loads(data)


def download(session, path):
    status, data, _ = request(session, path)
    assert status == 200, (path, data[:500])
    return data


def studio_midi(session):
    """The MIDI the studio plays: the one in its performance."""
    return base64.b64decode(studio(session)["playback"]["midi"])


def track_row(view, name="Lead"):
    tracks = view["tracks"]
    if isinstance(tracks, dict):
        return tracks[name]
    row, = [row for row in tracks if row["track"] == name]
    return row


def track_ref(row):
    """Build an edit from the row the person saw, without a fresh name lookup."""
    return row.get("id", row["track"])


def tag_request(tag, **args):
    """Serialize the tag row at the time the form is opened: by what stays when it is renamed, as the studio sends it."""
    return {"tag": tag.get("created_at_revision", tag["tag"]), **args}


def events(data, track=None):
    """Absolute ticks read from an SMF with mido, within one track if named."""
    midi = mido.MidiFile(file=io.BytesIO(data), charset="utf8")
    assert (midi.type, midi.ticks_per_beat) == (1, Q)
    rows = midi.tracks if track is None else [next(row for row in midi.tracks if row.name == track)]
    result = []
    for row in rows:
        tick = 0
        for message in row:
            tick += message.time
            result.append((tick, message))
    return sorted(result, key=lambda pair: pair[0])


def engine(**job):
    helper = Path(__file__).with_name("authority_engine.mjs")
    run = subprocess.run(["node", str(helper)], input=json.dumps(job), capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@functools.cache
def bank(sounds=SOUNDS):
    return base64.b64decode(engine(make=sounds))


def install(session, sounds=SOUNDS):
    folder = session["ws"].soundfonts_dir
    # Replace just the sample-free file from the isolated project fixture.
    (folder / "Default.sf3").rename(folder / DEFAULT)
    (folder / DEFAULT).write_bytes(bank(sounds))
    return folder


def play(session, *, channel=0, extra=None):
    """Run the actual studio inputs through the independent player, with the default bank first."""
    files = {DEFAULT: 0}
    if extra:
        files.update(extra)
    banks = {}
    for name, lsb in files.items():
        query = urlencode({"soundfont": name, "bank_lsb": lsb})
        data = download(session, "soundfont?" + query)
        banks[name] = base64.b64encode(data).decode()
    midi = studio_midi(session)
    result = engine(midi=base64.b64encode(midi).decode(), banks=banks, channel=channel)
    return {int(tick): state for tick, state in result.items()}
