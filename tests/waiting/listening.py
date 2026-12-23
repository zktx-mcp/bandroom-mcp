"""Letting an AI listen, where the engine runs: the common audio output the tool ``listen`` gives is the song
processor's own samples, the ones the studio's Play plays, given in the answer only, and an engine failure tells
nothing of this computer. Technical signals only: silence, the one test tone of the engine's own fixture bank, and sung
lines that are this check's own sines. The permission, and that nothing of an output is kept, are the pytest tests of
``tests/test_listening.py``, which share the helpers here (none of them waits on the host)."""

from __future__ import annotations

import array
import base64
import io
import json
import math
import os
import struct
import sys
import wave
from time import monotonic

from bandroom import host
from bandroom.core import singing, views
from bandroom.engine import keep_mutes, keep_render

from ..support import error, finished, resources, shown_project
from ..voicebank import observed
from . import harness
from .harness import DEFAULT, ask, close, install, project, start, tool, write
from .song_processor import scene

RATE = 48_000


# --- what the person and the AI are given (shared with tests/test_listening.py) -------------------------------------


def allow(session, value=True):
    """The person chooses AI listening on or off in the studio, for the song it shows (of the project and work the
    studio has open): the permission as the server read it back."""
    status, data, _ = finished(harness.request(session, "listening", {"allowed": value, "project": shown_project(harness.studio_of(session))}))
    assert status == 200, data[:300]
    return json.loads(data)


def refused_in_studio(session, body, code):
    status, data, _ = finished(harness.request(session, "listening", {"project": shown_project(harness.studio_of(session)), **body}))
    assert (status, json.loads(data)["error"]["code"]) == (400, code), data[:300]


def shown(session):
    """The permission as the studio's status check reads it."""
    return json.loads(finished(harness.request(session, "status"))[1])["listening"]["allowed"]


def given(result):
    """An answer that carries a common audio output: what it says of it, and its audio."""
    assert not result["isError"], result["content"][0]["text"]
    text, audio = result["content"]
    assert (text["type"], audio["type"], audio["mimeType"]) == ("text", "audio", "audio/wav")
    said, data = json.loads(text["text"]), base64.b64decode(audio["data"])
    assert said["bytes"] == len(data) and "output_id" not in said and "sha256" not in said
    return said, data


def refused(result, code):
    assert [c["type"] for c in result["content"]] == ["text"]  # no audio with a refusal
    assert error(result)["code"] == code


def listening_files(session):
    """What the project's listening folder holds: its permission only, whatever was given."""
    return sorted(name for name, _ in host.list_dir(session["ws"].dot / "listening"))


def pcm(data):
    """A WAV file's 16-bit samples, interleaved, read on their own."""
    with wave.open(io.BytesIO(data), mode="rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, RATE)
        samples = array.array("h", w.readframes(w.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


# --- sung lines -----------------------------------------------------------------------------------------------------

SUNG_BY = {"voice": "test/voice", "vocoder": "test/vocoder"}  # references only, as a write keeps them: nothing is read there
LINE_HZ = 110  # the sung line's samples: a sine of this frequency at half scale, at the line's rate


async def write_line(session, mix, *, lyrics="lead", track="Guide", voice=SUNG_BY["voice"], vocoder=SUNG_BY["vocoder"]):
    """The lyrics ``lyrics``, one syllable with its phoneme hint, fitted to the first note of ``track`` and sung by
    ``voice`` and ``vocoder`` (so they need nothing more), with ``mix``; written whole."""
    melody = views.melody_view(session["store"].state, track)["melody"]
    await ask(session, "write_lyrics", lyrics=lyrics, text="la\n", language="en", marks=[{"from": 0, "to": 2, "hint": "en/aa"}],
              fit={"track": track, "melody": melody, "syllables": [[3, [1]]]}, mix=mix, voice=voice, vocoder=vocoder)


async def sung_line(session, mix, *, lyrics="lead", track="Guide", voice=SUNG_BY["voice"], vocoder=SUNG_BY["vocoder"], read=None, hz=LINE_HZ):
    """``write_line``, and the part rendered as the studio keeps a render: its request made from the song as it is and
    the files read (``core.singing.plan``, here the test voicebank as the Node reader tells it, ``voicebank.observed``,
    or ``read``), its one phrase's samples a sine of ``hz`` at half scale at the part's rate for its cut, kept by
    ``core.singing.kept`` and ``engine.keep_render``. The row kept, with its id and where it starts (``seconds``), and
    the samples as float32 values."""
    store = session["store"]
    await write_line(session, mix, lyrics=lyrics, track=track, voice=voice, vocoder=vocoder)
    made = singing.plan(singing.line(store.state, lyrics), read or observed())
    [phrase] = made["phrases"]
    count = singing.staged(phrase, None, None)["crop"]["frames"] * made["hop"]
    data = struct.pack(f"<{count}f", *(0.5 * math.sin(2 * math.pi * hz * i / made["rate"]) for i in range(count)))
    row, waveform = singing.kept(made, made["identity"], [{}], [data])
    assert waveform == data  # one phrase: the part's waveform is its cut
    kept = keep_render(session["ws"], store, monotonic() + 60, store.state["revision"], {**row, "made": "2026-12-01T00:00:00.000Z"}, waveform)
    assert kept is not None
    return {**row, "id": kept, "seconds": row["start"] * row["hop"] / row["rate"]}, list(struct.unpack(f"<{count}f", data))


# --- the checks -----------------------------------------------------------------------------------------------------


async def check_an_engine_failure_tells_no_details_of_this_computer():
    """What the engine reports when it fails stays in Bandroom's log: neither ``listen`` nor the performed read puts it
    in an answer. The fixture bank with one chunk misnamed, its presets still readable; the track's sound chosen from
    it as it is, so it is the file the sound was chosen from that the engine fails on."""
    async with project() as empty:
        ws = empty["ws"]
        await install(empty)
        bank = resources(ws) / DEFAULT
        bank.write_bytes(bank.read_bytes().replace(b"pbag", b"pbax", 1))
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty)
        allow(empty)
        failed = await tool(empty, "listen", {"bars": "1"})
        refused(failed, "ENGINE_FAILED")
        performed = await tool(empty, "get_state", {"detail": "performed", "bars": "1"})
        assert not performed["isError"] and "ENGINE_FAILED" in performed["content"][0]["text"]  # its other values still told
        places = {str(ws.root), os.path.realpath(str(ws.root)), host.root()}
        for text in (failed["content"][0]["text"], performed["content"][0]["text"]):
            assert not [place for place in places if place in text]


async def check_the_ai_and_the_person_hear_the_bytes_of_what_the_song_processor_plays():
    """Asked of the project's MCP server as the main agent, with no studio page running. The samples are the song
    processor's own, as the page drives it from the song's start for Play, cut to each output's bars, and nothing of
    them is kept: the instrument Lead, the sung line the song plays where its fit places it, with its mix, read back
    from the work, and its guide track switched off, as the song read says them. What the line adds is also checked
    against the line itself, apart from the processor: where it is, and its gain."""
    async with project() as empty:
        await install(empty)
        await start(empty, 2, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[{"position": "2:4:0", "pitch": 60, "duration": "4n"}])  # the test tone, on the song's last beat
        await ask(empty, "create_track", track="Guide", instrument=73)
        await write(empty, "Guide", notes=[{"position": "2:1:0", "pitch": 60, "duration": "4n"}])  # the note the line is sung on
        store = empty["store"]
        asked, values = await sung_line(empty, {"volume": 64, "pan": 20})
        # placed as its fit gives it: on frames of 512 samples at 44100 Hz, the note's start (2.0 s) and end (2.5 s) each
        # on its nearest frame (172.27 and 215.33), so it starts just before the bar line
        assert (asked["id"], asked["rate"], asked["hop"], asked["start"], asked["frames"]) == (1, 44100, 512, 172, 43)
        guide = store.state["tracks"]["Guide"]["id"]
        assert keep_mutes(empty["ws"], store, monotonic() + 60, store.state["revision"], [{"kind": "track", "key": str(guide), "muted": True}]) == 1

        def page_plays(page):
            # what playback.js sends for the song read: its mutes, and each part's current render with the part's mix
            lines = [{"id": v["current"]["id"], "lyrics": v["lyrics"], "seconds": v["current"]["seconds"], "rate": v["current"]["rate"],
                      "samples": v["current"]["samples"], "sha256": v["current"]["sha256"], "volume": v["mix"]["volume"], "pan": v["mix"]["pan"]}
                     for v in page.song["vocals"] if v.get("current")]
            assert [line["lyrics"] for line in lines] == ["lead"] and page.song["muted"] == {"tracks": [guide], "lyrics": []}
            return [{"send": {"type": "mute", "origins": page.song["muted"]["tracks"], "lyrics": page.song["muted"]["lyrics"]}},
                    page.prepare(1, 0, lines), {"supply": True}, {"until": "ended", "limit": 2000}]

        song, _, played = await scene(empty, "common", page_plays, vocals={"1": values})
        allow(empty)
        outputs = [given(await tool(empty, "listen", {"bars": bars})) for bars in ("1", "2")]
        frames = 2 * RATE  # a bar of 4/4 at 120 bpm; the song ends with bar 2
        onset = math.floor(asked["seconds"] * RATE)  # the frame the line starts in: Guide is off, so nothing sounds before it
        after = math.ceil((asked["seconds"] + len(values) / asked["rate"]) * RATE) + 1  # past the line's last frame
        tone = 7 * RATE // 2  # 3.5 s, the last beat: Lead
        assert len(played) >= 2 * 2 * frames and not any(played[:2 * onset]) and any(played[2 * onset:2 * frames])
        assert not any(played[2 * after:2 * tone]) and any(played[2 * tone:2 * 2 * frames])
        assert outputs[0][1] != outputs[1][1]
        page = store.shown  # the song shown, the status and the outputs are all of this project and its work
        for n, (said, audio) in enumerate(outputs):
            assert said["work"] == page["work"]
            assert (said["muted"], said["vocals"], said["sung"]) == ({"tracks": ["Guide"], "lyrics": []}, [{"lyrics": "lead", "line": "current", "render": 1}], ["lead"])
            fields = {key: said[key] for key in ("bars", "seconds", "frames", "rate", "channels")}
            assert fields == {"bars": str(n + 1), "seconds": [2 * n, 2 * n + 2], "frames": frames, "rate": RATE, "channels": 2}
            heard = pcm(audio)
            assert len(heard) == 2 * frames
            cut = played[2 * n * frames:2 * (n + 1) * frames]  # from the bar's first frame on the song's time map
            assert all(abs(h - round(max(-1.0, min(1.0, x)) * 32767)) <= 1 for h, x in zip(heard, cut))

        # bar 2 as the AI is given it, against the line itself: where nothing else sounds, each channel is the line's
        # signal at that time in the song (the sine from the line's start, whatever the processor's rates and steps),
        # times one gain each, together the volume's: (64 / 127) squared, split by an equal-power pan, here left of center
        heard = pcm(outputs[1][1])
        span = range(frames + 8, after - 8)
        line = [0.5 * math.sin(2 * math.pi * LINE_HZ * (n / RATE - asked["seconds"])) for n in span]
        left, right = ([heard[2 * (n - frames) + side] / 32767 for n in span] for side in (0, 1))
        power = sum(x * x for x in line)
        gains = [sum(x * y for x, y in zip(line, channel)) / power for channel in (left, right)]
        assert close(math.hypot(*gains), (64 / 127) ** 2, rel=2e-3) and gains[0] > gains[1] > 0
        assert all(abs(y - gain * x) < 2e-3 for channel, gain in zip((left, right), gains) for x, y in zip(line, channel))

        now = json.loads(finished(harness.request(empty, "status"))[1])
        assert (song["project"], now["project"], now["listening"]) == (page, page, {"allowed": True})
        assert listening_files(empty) == ["permission.json"]  # no output was kept

        # the same line at volume 0 (written whole again, sung by the same): still the current line, but it gives these
        # bars nothing, and the output does not say it does; Lead still sounds
        await write_line(empty, {"volume": 0})
        said, audio = given(await tool(empty, "listen", {"bars": "2"}))
        heard = pcm(audio)
        assert (said["vocals"], said["sung"]) == ([{"lyrics": "lead", "line": "current", "render": 1}], [])
        assert not any(heard[:2 * (tone - frames)]) and any(heard[2 * (tone - frames):])


async def check_two_parts_with_one_vocoder_or_two_each_keep_and_mix_their_own_render():
    """Two lyrics parts on two tracks, each sung by a voice of its own, the second rendered with the first one's
    vocoder, then with another: each keeps its own render, and the common output the song processor makes for the AI
    mixes both, each its own render's samples with its own mix. The renders are this check's signals, told apart by
    their frequencies: no model is run, and which voicebanks and vocoders a person has is not checked here."""
    async with project() as empty:
        await install(empty)
        await start(empty, 2, bpm=120)
        for track, pitch in (("Guide", 60), ("Low", 48)):
            await ask(empty, "create_track", track=track, instrument=73)
            await write(empty, track, notes=[{"position": "2:1:0", "pitch": pitch, "duration": "4n"}])
        allow(empty)
        store = empty["store"]
        lead, lead_values = await sung_line(empty, {"volume": 90, "pan": 20})
        # the tracks the parts are fitted to are off, as a person mutes them: in bar 2 only the parts sound
        off = [{"kind": "track", "key": str(store.state["tracks"][track]["id"]), "muted": True} for track in ("Guide", "Low")]
        keep_mutes(empty["ws"], store, monotonic() + 60, store.state["revision"], off)
        frames = 2 * RATE  # a bar of 4/4 at 120 bpm
        for vocoder, hz in ((SUNG_BY["vocoder"], 165), ("test/vocoder2", 220)):
            read = observed()
            read["configs"]["acoustic"]["files"]["acoustic"]["sha256"] = "8" * 64  # the second voice's own acoustic model
            if vocoder != SUNG_BY["vocoder"]:
                read["configs"]["vocoder"]["files"]["model"]["sha256"] = "9" * 64  # another vocoder's model
            low, low_values = await sung_line(empty, {"volume": 40, "pan": 100}, lyrics="low", track="Low", voice="test/voice2", vocoder=vocoder, read=read, hz=hz)
            assert low["id"] != lead["id"] and (low["provenance"]["voice"], low["provenance"]["vocoder"]) == ("test/voice2", vocoder)
            assert (low["seconds"], len(low_values)) == (lead["seconds"], len(lead_values))  # fitted to notes at the same time
            said, audio = given(await tool(empty, "listen", {"bars": "2"}))
            assert sorted(said["vocals"], key=lambda v: v["lyrics"]) == [{"lyrics": "lead", "line": "current", "render": lead["id"]},
                                                                         {"lyrics": "low", "line": "current", "render": low["id"]}]
            assert sorted(said["sung"]) == ["lead", "low"]
            # where only the parts sound, each channel is the two parts' signals at that time in the song (each sine from
            # its line's start), each times a gain of its own: per part, together its volume's, (volume / 127) squared,
            # split by an equal-power pan; the lead's left of center, the low part's right. The old render's 165 Hz would
            # not fit the 220 Hz the current one has.
            heard = pcm(audio)
            after = math.ceil((lead["seconds"] + len(lead_values) / lead["rate"]) * RATE) + 1  # past the lines' last frame
            span = range(frames + 8, after - 8)
            lines = [[0.5 * math.sin(2 * math.pi * f * (n / RATE - lead["seconds"])) for n in span] for f in (LINE_HZ, hz)]
            products = [[sum(x * y for x, y in zip(a, b)) for b in lines] for a in lines]
            det = products[0][0] * products[1][1] - products[0][1] ** 2
            gains = []  # per channel, left then right: the lead's gain and the low part's
            for side in (0, 1):
                channel = [heard[2 * (n - frames) + side] / 32767 for n in span]
                t = [sum(x * y for x, y in zip(line, channel)) for line in lines]
                gain = ((t[0] * products[1][1] - t[1] * products[0][1]) / det, (t[1] * products[0][0] - t[0] * products[0][1]) / det)
                assert all(abs(y - gain[0] * a - gain[1] * b) < 2e-3 for y, a, b in zip(channel, *lines))
                gains.append(gain)
            (lead_left, low_left), (lead_right, low_right) = gains
            assert close(math.hypot(lead_left, lead_right), (90 / 127) ** 2, rel=2e-3) and lead_left > lead_right > 0
            assert close(math.hypot(low_left, low_right), (40 / 127) ** 2, rel=2e-3) and low_right > low_left > 0
