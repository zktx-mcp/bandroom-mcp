"""MCP and studio requests on one project, plus independent MIDI and engine readers."""

from __future__ import annotations

import base64
import functools
import io
import json
import re
import subprocess
import struct
from http.client import HTTPResponse
from pathlib import Path
from urllib.parse import urlencode

import mido

from bandroom.studio.server import StudioHandler, StudioServer
from .conftest import Session, as_the_page, new_occurrences, payload, tool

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


def _handle(session, target, body=None):
    """Exercise HTTP parsing, routing, action dispatch and serialization without binding a port: one request for
    ``target`` (a path and query, as the page asks it)."""
    server = StudioServer.__new__(StudioServer)
    server.ws, server.store, server.server_port = session["ws"], session["store"], 8765
    method = "GET" if body is None else "POST"
    data = b"" if body is None else json.dumps(body).encode()
    headers = (f"{method} {target} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\n"
               f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n")
    stream = _Stream(headers.encode() + data)
    StudioHandler(stream, ("127.0.0.1", 0), server)
    with HTTPResponse(_Stream(stream.output.getvalue())) as response:
        response.begin()
        return response.status, response.read(), response.headers


def request(session, path, body=None):
    """A request to the studio's API (``/api/<path>``) as the page makes it (``conftest.as_the_page``): a GET without
    a body, a POST with one."""
    target, body = as_the_page(session["store"].project, "GET" if body is None else "POST", f"/api/{path}", body)
    return _handle(session, target, body)


def import_map(session):
    """The import map of the page the studio serves (``/``), as the page's script element holds it: the text
    engine.js reads."""
    status, data, _ = _handle(session, "/")
    assert status == 200, data[:300]
    found = re.findall(r'<script type="importmap">(.*?)</script>', data.decode("utf-8"), re.DOTALL)
    assert len(found) == 1, "the page holds one import map"
    return found[0]


def studio(session, path="song", body=None):
    status, data, _ = request(session, path, body)
    assert status == 200, (path, data[:500])
    return json.loads(data)


def download(session, path):
    status, data, _ = request(session, path)
    assert status == 200, (path, data[:500])
    return data


def chunks(data):
    """Independent RIFF reader, checking sizes and word padding at each level."""
    at = 0
    while at < len(data):
        kind, size = struct.unpack_from("<4sI", data, at)
        at += 8
        assert at + size <= len(data)
        yield kind, data[at:at + size]
        at += size
        if size % 2:
            assert data[at:at + 1] == b"\0"
            at += 1
    assert at == len(data)


def unpack_rmidi(answer):
    (kind, file), = chunks(base64.b64decode(answer["data"]))
    assert kind == b"RIFF" and file[:4] == b"RMID"
    (first, midi), (info, meta), (bank, sf) = chunks(file[4:])
    assert first == b"data" and midi[:4] == b"MThd"
    assert info == b"LIST" and meta[:4] == b"INFO" and dict(chunks(meta[4:]))[b"DBNK"] == b"\0\0"
    assert bank == b"RIFF" and sf[:4] == b"sfbk"
    sections = {block[:4]: dict(chunks(block[4:])) for kind, block in chunks(sf[4:]) if kind == b"LIST"}
    phdr = sections[b"pdta"][b"phdr"]
    headers = {(program, number): name.rstrip(b"\0").decode("latin1")
               for name, program, number in struct.iter_unpack("<20sHH14x", phdr[:-38])}
    return midi, headers, sections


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
def bank(sounds=SOUNDS, generators=()):
    """The technical fixture bank: the engine's own sample bank with ``sounds`` as its presets, and ``generators``,
    (SF2 generator number, value) pairs, set on its one instrument's global zone. A tuple of values sets each local zone in
    order instead. None removes the global generators."""
    return base64.b64decode(engine(make=sounds, generators=None if generators is None else dict(generators)))


def install(session, sounds=SOUNDS, generators=()):
    folder = session["ws"].soundfonts_dir
    # Replace just the sample-free file from the isolated project fixture.
    (folder / "Default.sf3").rename(folder / DEFAULT)
    (folder / DEFAULT).write_bytes(bank(sounds, generators))
    return folder


def play(session, *, channel=0):
    """Run the actual studio inputs through the independent player: the performance the page is given, its banks as
    the studio serves their files, and its schedule with each use's binding."""
    played = studio(session)["playback"]
    banks = []
    for row in played["banks"]:
        status, data, headers = request(session, "soundfont?" + urlencode({"soundfont": row["soundfont"]}))
        assert status == 200 and headers["X-Soundfont-Sha256"] == row["sha256"], (row, data[:300])
        banks.append({**row, "data": base64.b64encode(data).decode()})
    result = engine(schedule=played["schedule"], banks=banks, channel=channel)
    return {int(tick): state for tick, state in result.items()}
