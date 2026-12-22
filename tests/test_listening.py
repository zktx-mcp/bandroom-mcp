"""Letting an AI listen: the person's listening permission, and the common audio output the tool ``listen`` releases,
kept so the person plays the very same bytes in the studio. Technical signals only: silence, and the one test tone of the
engine's own fixture bank the song processor tests play."""

from __future__ import annotations

import array
import asyncio
import base64
import errno
import hashlib
import io
import json
import math
import os
import shutil
import struct
import sys
import wave
from pathlib import Path
from time import monotonic
from urllib.parse import quote

import pytest
from mcp import Client

from bandroom import listening, workspace
from bandroom.core import singing, views
from bandroom.engine import keep_mutes, keep_render
from bandroom.workspace import Workspace, write_json

from .authority_support import DEFAULT, ask, install, request, start, write
from .conftest import error, opened, tool
from .test_server import mcp_json_params
from .test_singing import observed
from .test_song_processor import scene

RATE = 48_000


def allow(session, value=True):
    """The person chooses AI listening on or off in the studio, for the song it shows (of the project the studio has
    open, as its song and status answers name it): the permission as the server read it back."""
    status, data, _ = request(session, "listening", {"allowed": value, "project": list(session["store"].log_file)})
    assert status == 200, data[:300]
    return json.loads(data)


def refused_in_studio(session, body, code):
    status, data, _ = request(session, "listening", {"project": list(session["store"].log_file), **body})
    assert (status, json.loads(data)["error"]["code"]) == (400, code)


def shown(session):
    """The permission as the studio's status check reads it."""
    return json.loads(request(session, "status")[1])["listening"]["allowed"]


def given(result):
    """An answer that carries a common audio output: what it says of it, and its audio."""
    assert not result.is_error, result.content[0].text
    text, audio = result.content
    assert (text.type, audio.type, audio.mime_type) == ("text", "audio", "audio/wav")
    said, data = json.loads(text.text), base64.b64decode(audio.data)
    assert (said["sha256"], said["bytes"]) == (hashlib.sha256(data).hexdigest(), len(data))
    return said, data


def refused(result, code):
    assert [c.type for c in result.content] == ["text"]  # no audio with a refusal
    assert error(result)["code"] == code


def replayed(session, output_id):
    """The studio's answer for an output: its status, and its bytes or its error code."""
    status, data, _ = request(session, f"listening/output?output_id={output_id}")
    return (status, data) if status == 200 else (status, json.loads(data)["error"]["code"])


def pcm(data):
    """A WAV file's 16-bit samples, interleaved, read on their own."""
    with wave.open(io.BytesIO(data), mode="rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, RATE)
        samples = array.array("h", w.readframes(w.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def silence(monkeypatch, frames, then=None):
    """The engine's part left out: ``frames`` frames of silence, made after ``then`` if any."""

    def made(ws, played, start, end, deadline, *, sung=(), mute=None):
        if then:
            then()
        return frames, bytes(8 * frames), []

    monkeypatch.setattr(listening, "common_audio", made)


def kept(session):
    """The outputs the project lists: their numbers, and the audio files."""
    ws, store = session["ws"], session["store"]
    ids = [entry["output_id"] for entry in listening.listening(ws, store)["outputs"]]
    return ids, sorted(path.name for path in (listening.listening_folder(ws, store) / "audio").glob("*"))


def test_without_the_persons_permission_nothing_is_made_or_given(empty, tmp_path, monkeypatch):
    ws = empty["ws"]
    start(empty, 1)
    monkeypatch.setattr(listening, "common_audio", lambda *args: pytest.fail("made without permission"))
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_NOT_ALLOWED")
    assert allow(empty) == {"allowed": True} and shown(empty) is True
    copy = tmp_path / "copy"
    shutil.copytree(ws.root, copy)
    with opened(Workspace(copy)) as other:
        assert listening.status(other["ws"], other["store"])["allowed"] is False  # a copied folder does not inherit it
    assert allow(empty, False) == {"allowed": False} and shown(empty) is False
    refused_in_studio(empty, {"allowed": "yes"}, "BAD_ARGUMENT")
    other_page = list(other["store"].log_file)  # a page still showing the copied project's song at this address
    refused_in_studio(empty, {"allowed": True, "project": other_page}, "PROJECT_REPLACED")
    assert shown(empty) is False

    # kept, but its file cannot be looked up: not told as a setting either way, and nothing is given
    allow(empty)
    folder = listening.listening_folder(ws, empty["store"])
    mode = folder.stat().st_mode
    folder.chmod(0o600)  # no search permission in the folder
    try:
        assert shown(empty) is None
        refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_FAILED")
    finally:
        folder.chmod(mode)
    assert shown(empty) is True

    # kept, but not read back after the person's change: an error, not a setting
    read = listening.read_json

    def failing(path):
        if path.name == "permission.json":
            raise OSError(errno.EIO, "Input/output error")
        return read(path)

    monkeypatch.setattr(listening, "read_json", failing)
    refused_in_studio(empty, {"allowed": True}, "LISTENING_FAILED")
    assert shown(empty) is None
    monkeypatch.setattr(listening, "read_json", read)
    assert shown(empty) is True

    # not of the shape Bandroom keeps: not read as off either
    kept_bytes = (folder / "permission.json").read_bytes()
    write_json(folder / "permission.json", {"allowed": True})
    assert shown(empty) is None
    (folder / "permission.json").write_bytes(kept_bytes)

    # linked to another place, outside the project or onto another of its files: nothing is read or written through it
    outside = tmp_path / "outside"
    shutil.move(ws.dot / "listening", outside)
    os.symlink(outside, ws.dot / "listening")
    assert shown(empty) is None
    refused_in_studio(empty, {"allowed": True}, "LISTENING_LINKED")
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_LINKED")
    assert sorted(path.name for path in outside.iterdir()) == ["permission.json"]
    (ws.dot / "listening").unlink()
    (ws.dot / "listening").mkdir()
    marker = ws.root / "marker.txt"
    marker.write_bytes(b"marker")
    os.symlink(marker, ws.dot / "listening" / "permission.json")
    refused_in_studio(empty, {"allowed": True}, "LISTENING_LINKED")
    assert marker.read_bytes() == b"marker"


def test_a_folder_that_holds_another_project_now_is_not_listened_for(empty, tmp_path, monkeypatch):
    """Projects swapped while the log stayed open: the permission and the outputs of the folder's project now are not
    taken for the one whose song is read."""
    ws = empty["ws"]
    start(empty, 1)
    copy = tmp_path / "copy"
    shutil.copytree(ws.root, copy)
    with opened(Workspace(copy)) as other:
        assert listening.set_allowed(other["ws"], other["store"], True, list(other["store"].log_file)) == {"allowed": True}
    ask(empty, "set_song_info", title="Only in the original")  # a revision the copy does not have, seen by the main agent
    ws.root.rename(tmp_path / "aside")
    copy.rename(ws.root)
    seen = (ws.cache_dir / "seen.json").read_bytes()
    monkeypatch.setattr(listening, "common_audio", lambda *args: pytest.fail("made for another project"))
    refused(tool(empty, "listen", {"bars": "1"}), "PROJECT_REPLACED")
    refused_in_studio(empty, {"allowed": False}, "PROJECT_REPLACED")
    assert shown(empty) is None
    assert sorted(path.name for path in (ws.dot / "listening").iterdir()) == ["permission.json"]
    assert (ws.cache_dir / "seen.json").read_bytes() == seen  # nor is the original's revision taken as seen there


def test_a_permission_withdrawn_while_the_audio_is_made_gives_nothing(empty, monkeypatch):
    start(empty, 1)
    allow(empty)
    # a folder that takes no change: nothing is kept or changed, and that is what is said
    folder = listening.listening_folder(empty["ws"], empty["store"])
    mode = folder.stat().st_mode
    folder.chmod(0o555)
    silence(monkeypatch, 4)
    try:
        refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_FAILED")
        refused_in_studio(empty, {"allowed": False}, "LISTENING_FAILED")
        assert shown(empty) is True
    finally:
        folder.chmod(mode)
    project = list(empty["store"].log_file)
    silence(monkeypatch, 4, then=lambda: listening.set_allowed(empty["ws"], empty["store"], False, project))
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_NOT_ALLOWED")
    assert kept(empty) == ([], [])


def test_an_output_is_released_as_kept_or_not_at_all_and_its_number_names_only_it(empty, monkeypatch):
    folder = listening.listening_folder(empty["ws"], empty["store"])
    start(empty, 1)
    allow(empty)
    silence(monkeypatch, 4)
    first, data = given(tool(empty, "listen", {"bars": "1"}))
    second, same = given(tool(empty, "listen", {"bars": "1"}))
    sound = f"{first['sha256']}.wav"
    assert (second["output_id"], same) == (2, data) and kept(empty) == ([2, 1], [sound])  # the same bytes, kept once

    # changed outside Bandroom: what needs it fails, and the file is left as it is
    (folder / "audio" / sound).write_bytes(b"other bytes")
    assert replayed(empty, 1) == (404, "OUTPUT_CHANGED")
    refused(tool(empty, "listen", {"bars": "1"}), "OUTPUT_CHANGED")  # its number is taken, and not used again
    assert (folder / "audio" / sound).read_bytes() == b"other bytes" and kept(empty) == ([2, 1], [sound])
    (folder / "audio" / sound).unlink()
    assert replayed(empty, 2) == (404, "OUTPUT_CHANGED")
    (folder / "audio" / sound).write_bytes(data)  # the person puts it back
    assert replayed(empty, 1) == replayed(empty, 2) == (200, data)

    # the newest record moved away: its number still names it, not the next output
    (folder / "outputs" / "000002.json").rename(folder / "aside.json")
    fourth, _ = given(tool(empty, "listen", {"bars": "1"}))
    assert fourth["output_id"] == 4 and replayed(empty, 2) == (404, "NO_SUCH_OUTPUT")
    (folder / "last_output.json").rename(folder / "last_aside.json")
    refused(tool(empty, "listen", {"bars": "1"}), "OUTPUT_CHANGED")  # the last number is not guessed from what is left
    (folder / "last_aside.json").rename(folder / "last_output.json")

    # what cannot be read is said as such: never as no outputs, a missing file or another's failure
    def unreadable(path, mode, check):
        kept_mode = path.stat().st_mode
        path.chmod(mode)
        try:
            check()
        finally:
            path.chmod(kept_mode)

    def unlisted():  # the folder's names cannot be read, its records can
        status, answer, _ = request(empty, "listening")
        assert (status, json.loads(answer)["error"]["code"]) == (400, "LISTENING_FAILED")
        assert replayed(empty, 1) == (200, data)
        refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_FAILED")

    def unsearchable():  # the audio folder cannot be searched: its file is not taken as gone
        assert replayed(empty, 1) == (400, "LISTENING_FAILED")

    def one_unread():  # one record cannot be read: listed with why, the others still listed and played
        rows = listening.listening(empty["ws"], empty["store"])["outputs"]
        assert [(row["output_id"], "error" in row) for row in rows] == [(4, False), (1, True)]
        assert replayed(empty, 4)[0] == 200

    unreadable(folder / "outputs", 0o300, unlisted)
    unreadable(folder / "audio", 0o600, unsearchable)
    unreadable(folder / "outputs" / "000001.json", 0o000, one_unread)

    # the record put in place is the release, whatever becomes of a temporary name after it
    discard = workspace.discard

    def stuck(path):
        if path.name.startswith("."):
            raise OSError(errno.EIO, "Input/output error")
        return discard(path)

    monkeypatch.setattr(workspace, "discard", stuck)
    fifth, _ = given(tool(empty, "listen", {"bars": "1"}))
    assert replayed(empty, fifth["output_id"]) == (200, data)
    monkeypatch.setattr(workspace, "discard", discard)

    put = listening._put

    def full(folder, name, content):
        if name.endswith(".json"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return put(folder, name, content)

    monkeypatch.setattr(listening, "_put", full)
    silence(monkeypatch, 8)  # other bytes, so they would be a new file
    refused(tool(empty, "listen", {"bars": "1"}), "LISTENING_FAILED")
    assert kept(empty) == ([5, 4, 1], [sound]) and replayed(empty, 1) == (200, data)

    # a record that cannot be read: listed by its number with why, the others still play, and the permission is changed
    # and read back on its own
    write_json(folder / "outputs" / "000003.json", {**second, "output_id": 3, "sha256": "../../.bandroom/project.db"})
    assert replayed(empty, 3) == (404, "OUTPUT_CHANGED")
    (folder / "outputs" / "000003.json").write_text('{"output_id": 3', encoding="utf-8")
    rows = listening.listening(empty["ws"], empty["store"])["outputs"]
    assert [row["output_id"] for row in rows] == [5, 4, 3, 1] and set(rows[2]) == {"output_id", "error"}
    assert allow(empty, False) == {"allowed": False} and replayed(empty, 1) == (200, data)

    # names no release gives, though they read as numbers: no output of their own, and nothing else is kept from being
    # told, listed or played, nor the next output from being released
    monkeypatch.setattr(listening, "_put", put)
    (folder / "outputs" / "1.json").write_bytes((folder / "outputs" / "000001.json").read_bytes())
    (folder / "outputs" / "².json").write_text('{"output_id": 2}', encoding="utf-8")  # a superscript two
    assert request(empty, "status")[0] == 200 and shown(empty) is False
    assert [row["output_id"] for row in listening.listening(empty["ws"], empty["store"])["outputs"]] == [5, 4, 3, 1]
    allow(empty)
    sixth, made = given(tool(empty, "listen", {"bars": "1"}))
    assert replayed(empty, sixth["output_id"]) == (200, made)
    # a record whose number is not the whole number its name gives, all else of it as released: listed by that name's
    # number with why, not played, and the others still played; a digit that is not a decimal one names no output
    record = folder / "outputs" / "000001.json"
    released = record.read_bytes()
    write_json(record, {**json.loads(released), "output_id": True})
    rows = listening.listening(empty["ws"], empty["store"])["outputs"]
    assert [row["output_id"] for row in rows] == [sixth["output_id"], 5, 4, 3, 1] and set(rows[4]) == {"output_id", "error"}
    assert replayed(empty, 1) == (404, "OUTPUT_CHANGED") and replayed(empty, sixth["output_id"]) == (200, made)
    assert replayed(empty, quote("²")) == (404, "NO_SUCH_OUTPUT")
    record.write_bytes(released)
    assert replayed(empty, 1) == (200, data)


def test_an_engine_failure_tells_no_details_of_this_computer(empty):
    """What the engine reports when it fails stays in Bandroom's log: neither ``listen`` nor the performed read puts it
    in an answer. The fixture bank with one chunk misnamed, its presets still readable."""
    ws = empty["ws"]
    install(empty)
    start(empty, 1, bpm=120)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    bank = ws.soundfonts_dir / DEFAULT
    bank.write_bytes(bank.read_bytes().replace(b"pbag", b"pbax", 1))
    allow(empty)
    failed = tool(empty, "listen", {"bars": "1"})
    refused(failed, "ENGINE_FAILED")
    performed = tool(empty, "get_state", {"detail": "performed", "bars": "1"})
    assert not performed.is_error and "ENGINE_FAILED" in performed.content[0].text  # its other values still told
    places = {str(ws.root), str(ws.root.resolve()), str(Path(listening.__file__).resolve().parents[1])}
    for text in (failed.content[0].text, performed.content[0].text):
        assert not [place for place in places if place in text]


SUNG_BY = {"voice": "test/voice", "vocoder": "test/vocoder"}  # references only, as a write keeps them: nothing is read there
LINE_HZ = 110  # the sung line's samples: a sine of this frequency at half scale, at the line's rate


def write_line(session, mix):
    """The lyrics "lead", one syllable with its phoneme hint, fitted to the first note of Guide and sung by ``SUNG_BY``
    (so they need nothing more), with ``mix``; written whole."""
    melody = views.melody_view(session["store"].state, "Guide")["melody"]
    ask(session, "write_lyrics", lyrics="lead", text="la\n", language="en", marks=[{"from": 0, "to": 2, "hint": "en/aa"}],
        fit={"track": "Guide", "melody": melody, "syllables": [[3, [1]]]}, mix=mix, **SUNG_BY)


def sung_line(session, mix):
    """``write_line``, and a line kept for it as the studio keeps one: the request made from the song as it is and the
    files read (``core.singing.request``, here the voicebank files of test_singing, read as the Node reader tells them),
    its samples ``LINE_HZ`` at the line's rate, kept by ``core.singing.kept`` and ``engine.keep_render``. The request,
    and the samples as float32 values."""
    store = session["store"]
    write_line(session, mix)
    asked = singing.request(singing.line(store.state, "lead"), observed())
    count = asked["frames"] * asked["hop"]
    data = struct.pack(f"<{count}f", *(0.5 * math.sin(2 * math.pi * LINE_HZ * i / asked["rate"]) for i in range(count)))
    row = {**singing.kept(asked, asked["identity"], data), "made": "2026-12-01T00:00:00.000Z"}
    assert keep_render(session["ws"], store, monotonic() + 60, store.state["revision"], row, data) == 1
    return asked, list(struct.unpack(f"<{count}f", data))


def test_the_ai_and_the_person_hear_the_bytes_of_what_the_song_processor_plays(empty, tmp_path):
    """Asked over the stdio process the project's .mcp.json starts, with no studio running; then replayed in the studio
    by output number. The samples are the song processor's own, as the page drives it from the song's start, cut to each
    output's bars: the instrument Lead, the sung line the song plays where its fit places it, with its mix, read back
    from the work, and its guide track switched off, as the song read says them. What the line adds is also checked
    against the line itself, apart from the processor: where it is, and its gain."""
    install(empty)
    start(empty, 2, bpm=120)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[{"position": "2:4:0", "pitch": 60, "duration": "4n"}])  # the test tone, on the song's last beat
    ask(empty, "create_track", track="Guide", instrument=73)
    write(empty, "Guide", notes=[{"position": "2:1:0", "pitch": 60, "duration": "4n"}])  # the note the line is sung on
    store = empty["store"]
    asked, values = sung_line(empty, {"volume": 64, "pan": 20})
    # placed as its fit gives it: on frames of 512 samples at 44100 Hz, the note's start (2.0 s) and end (2.5 s) each on
    # its nearest frame (172.27 and 215.33), so it starts just before the bar line
    assert (asked["rate"], asked["hop"], asked["start"], asked["frames"]) == (44100, 512, 172, 43)
    guide = store.state["tracks"]["Guide"]["id"]
    assert keep_mutes(empty["ws"], store, monotonic() + 60, store.state["revision"], [{"kind": "track", "key": str(guide), "muted": True}]) == 1

    def page_plays(page):
        # what playback.js sends for the song read: its mutes, and its lines with their mix and content
        lines = [{"id": v["current"]["id"], "lyrics": v["lyrics"], "seconds": v["current"]["seconds"], "rate": v["current"]["rate"],
                  "samples": v["current"]["samples"], "sha256": v["current"]["sha256"], "volume": v["mix"]["volume"], "pan": v["mix"]["pan"]}
                 for v in page.song["vocals"] if v.get("current")]
        assert [line["lyrics"] for line in lines] == ["lead"] and page.song["muted"] == {"tracks": [guide], "lyrics": []}
        return [{"send": {"type": "mute", "origins": page.song["muted"]["tracks"], "lyrics": page.song["muted"]["lyrics"]}},
                page.prepare(1, 0, lines), {"supply": True}, {"until": "ended", "limit": 2000}]

    song, _, played = scene(empty, tmp_path, "common", page_plays, vocals={"1": values})
    allow(empty)

    async def run():
        async with Client(mcp_json_params(empty["ws"], cwd=empty["ws"].root)) as client:
            return [await client.call_tool("listen", {"bars": bars}) for bars in ("1", "2")]

    outputs = [given(answer) for answer in asyncio.run(run())]
    frames = 2 * RATE  # a bar of 4/4 at 120 bpm; the song ends with bar 2
    onset = math.floor(asked["seconds"] * RATE)  # the frame the line starts in: Guide is off, so nothing sounds before it
    after = math.ceil((asked["seconds"] + len(values) / asked["rate"]) * RATE) + 1  # past the line's last frame
    tone = 7 * RATE // 2  # 3.5 s, the last beat: Lead
    assert len(played) >= 2 * 2 * frames and not any(played[:2 * onset]) and any(played[2 * onset:2 * frames])
    assert not any(played[2 * after:2 * tone]) and any(played[2 * tone:2 * 2 * frames])
    assert outputs[0][1] != outputs[1][1]
    for n, (said, audio) in enumerate(outputs):
        assert said["output_id"] == n + 1
        assert (said["muted"], said["vocals"], said["sung"]) == ({"tracks": ["Guide"], "lyrics": []}, [{"lyrics": "lead", "line": "current", "render": 1}], ["lead"])
        fields = {key: said[key] for key in ("bars", "seconds", "frames", "rate", "channels")}
        assert fields == {"bars": str(n + 1), "seconds": [2 * n, 2 * n + 2], "frames": frames, "rate": RATE, "channels": 2}
        heard = pcm(audio)
        assert len(heard) == 2 * frames
        cut = played[2 * n * frames:2 * (n + 1) * frames]  # from the bar's first frame on the song's time map
        assert all(abs(h - round(max(-1.0, min(1.0, x)) * 32767)) <= 1 for h, x in zip(heard, cut))

    # bar 2 as the AI is given it, against the line itself: where nothing else sounds, each channel is the line's signal
    # at that time in the song (the sine from the line's start, whatever the processor's rates and steps), times one gain
    # each, together the volume's: (64 / 127) squared, split by an equal-power pan, here left of center
    heard = pcm(outputs[1][1])
    span = range(frames + 8, after - 8)
    line = [0.5 * math.sin(2 * math.pi * LINE_HZ * (n / RATE - asked["seconds"])) for n in span]
    left, right = ([heard[2 * (n - frames) + side] / 32767 for n in span] for side in (0, 1))
    power = sum(x * x for x in line)
    gains = [sum(x * y for x, y in zip(line, channel)) / power for channel in (left, right)]
    assert math.hypot(*gains) == pytest.approx((64 / 127) ** 2, rel=2e-3) and gains[0] > gains[1] > 0
    assert all(abs(y - gain * x) < 2e-3 for channel, gain in zip((left, right), gains) for x, y in zip(line, channel))

    listed = json.loads(request(empty, "listening")[1])
    assert [entry["output_id"] for entry in listed["outputs"]] == [2, 1]
    project = list(empty["store"].log_file)  # the song shown, the status and the numbers are all of this project
    now = json.loads(request(empty, "status")[1])
    assert (song["project"], listed["project"], now["project"], now["listening"]) == (project, project, project, {"allowed": True, "latest": 2})
    for said, audio in outputs:
        status, data, headers = request(empty, f"listening/output?output_id={said['output_id']}")
        assert status == 200 and data == audio and headers["X-Output-Sha256"] == said["sha256"]
    assert replayed(empty, 3) == (404, "NO_SUCH_OUTPUT")

    # the same line at volume 0 (written whole again, sung by the same): still the current line, but it gives these
    # bars nothing, and the output does not say it does; Lead still sounds
    write_line(empty, {"volume": 0})
    said, audio = given(tool(empty, "listen", {"bars": "2"}))
    heard = pcm(audio)
    assert (said["vocals"], said["sung"]) == ([{"lyrics": "lead", "line": "current", "render": 1}], [])
    assert not any(heard[:2 * (tone - frames)]) and any(heard[2 * (tone - frames):])
