"""MCP and studio requests on one project, as their callers make them, and independent MIDI and RIFF readers. The
requests are those of the checks that wait on the host (``tests/waiting/harness.py``), run here to their end for the
pytest tests, which make none that waits (``support.finished``); what the engine holds, the RMIDI file and the
independent player are checked there."""

from __future__ import annotations

import io
import struct

import mido

from .support import chunk, finished, resources, said_general_midi, soundfont_file
from .waiting import harness
from .waiting.harness import BAR, DEFAULT, Q, SOUNDS  # noqa: F401  (the tests' numbers and fixture sounds)


def ask(session, name: str, **args):
    return finished(harness.ask(session, name, **args))


def start(session, bars: int = 2, **fields):
    return finished(harness.start(session, bars, **fields))


def write(session, track: str = "Lead", *, section: str = "A", notes=None, **fields):
    return finished(harness.write(session, track, section=section, notes=notes, **fields))


def request(session, path: str, body=None):
    """A request to the studio's API (``/api/<path>``) as the page makes it (``harness.request``)."""
    return finished(harness.request(session, path, body))


def studio(session, path: str = "song", body=None):
    return finished(harness.studio(session, path, body))


def download(session, path: str) -> bytes:
    return finished(harness.download(session, path))


def studio_midi(session) -> bytes:
    """The MIDI the studio plays: the one in its performance."""
    return finished(harness.studio_midi(session))


def install(session, sounds: tuple = SOUNDS, *, general_midi: bool = True):
    """The project's default soundfont replaced by one with ``sounds`` as its presets, as ``DEFAULT``: sample-free
    (``support.soundfont_file``), for what reads a soundfont's presets; one that plays them is ``harness.install``'s. A
    General MIDI one to the project unless ``general_midi`` is false: then nobody said anything of it."""
    folder = resources(session["ws"])
    data = soundfont_file(list(sounds))
    (folder / "Default.sf3").rename(folder / DEFAULT)
    (folder / DEFAULT).write_bytes(data)
    said_general_midi(session["ws"], *([data] if general_midi else []))
    return folder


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


def lists_without_dmod(data):
    """The LIST chunks of a fixture bank (``harness.bank``), by name, without its own list of default modulators (the
    DMOD chunk of INFO), as an ordinary SF2 file is: it then plays by the defaults of SoundFont 2.04, section 8.4."""
    (_, file), = chunks(data)
    lists = {block[:4]: block[4:] for kind, block in chunks(file[4:]) if kind == b"LIST"}
    info = list(chunks(lists[b"INFO"]))
    assert b"DMOD" in dict(info)
    lists[b"INFO"] = b"".join(chunk(k, v) for k, v in info if k != b"DMOD")
    return lists


def soundfont_of(lists):
    """The soundfont file of its LIST chunks (``lists_without_dmod``)."""
    return chunk(b"RIFF", b"sfbk" + b"".join(chunk(b"LIST", name + block) for name, block in lists.items()))


def unpack_rmidi(data):
    (kind, file), = chunks(data)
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
