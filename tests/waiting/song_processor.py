"""The studio's song processor, the actual worklet.js over the vendored engine, loaded by the page's own loader
(engine.js) with the import map of the page the studio serves, and driven as the page drives it with the studio's own
performance (/api/song) and soundfont bytes (/api/soundfont), through the shared test host (song_processor.mjs). Each
scene's stereo output is one song-only WAV file (``SCENES``, kept after the run), written by the engine's own writer and
read here on its own, which the checks below read and a person can listen to: the song processor's output alone, never a
combined preview. What is checked is kept apart: the answers the page is given (delivery), the messages each instance's
engine was handed with its voices just before each, the decisions the engine reported, the actual voice pool, and the
output samples."""

from __future__ import annotations

import array
import errno
import json
import math
import struct
import tempfile
from pathlib import Path
from unittest.mock import patch

from bandroom import engine as engine_module, host
from bandroom.core.layout import song_layout
from bandroom.export.tempo import time_map

from ..authority_support import track_row
from .harness import BAR, DEFAULT, ask, close, import_map, install, node, project, served, start, studio, write

SCENES = Path(tempfile.gettempdir()) / "bandroom-scenes"  # each scene's output and record, by the scene's name
QUANTUM = 128
GM2_ON = [126, 127, 9, 3]  # GM2 System On, without F0 and F7


class Page:
    """What the page knows of the song when it asks: the studio's song (/api/song) and the time map its playback is
    timed by, the server's own (``time_map``), both of one revision."""

    def __init__(self, song, state):
        self.song = song
        assert self.song["revision"] == state["revision"]
        self.times = time_map(state, song_layout(state))

    def prepare(self, generation, tick, vocals=()):
        """The page's prepare message for the song's performance through a tick (playback.js ``prepareAt``), with the
        sung lines it plays."""
        playback = self.song["playback"]
        return {"send": {"type": "prepare", "generation": generation, "performance": playback["performance"],
                         "banks": [{key: row[key] for key in ("id", "role", "sha256")} for row in playback["banks"]],
                         "vocals": list(vocals), "target": {"tick": tick, "seconds": self.times.seconds(tick)}}}


def song_only(path, rate):
    """A scene's one output file, read on its own: its RIFF chunks walked, its format chunk checked (IEEE float, two
    channels at ``rate``, 32 bits), and its data chunk's samples, interleaved."""
    data = path.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE" and struct.unpack_from("<I", data, 4)[0] == len(data) - 8
    chunks, at = {}, 12
    while at < len(data):
        name, size = data[at:at + 4], struct.unpack_from("<I", data, at + 4)[0]
        assert name not in chunks, name
        chunks[name] = data[at + 8:at + 8 + size]
        at += 8 + size + size % 2
    tag, channels, sample_rate, _, block, bits = struct.unpack_from("<HHIIHH", chunks[b"fmt "])
    assert (tag, channels, sample_rate, block, bits) == (3, 2, rate, 8, 32)
    samples = array.array("f")
    samples.frombytes(chunks[b"data"])
    return samples


async def scene(session, name, steps, *, rate=48_000, fail_once=None, vocals=None):
    """Run a scene through the host: the song as the studio reads it now, its banks as the studio serves them
    (``harness.served``), the page's import map as the studio serves the page. The host's record (song_processor.mjs)
    and the scene's one song-only stereo output (interleaved floats), both kept in ``SCENES`` by the scene's name.
    ``fail_once``: a studio file whose first fetch fails, the worklet module then asked for twice in one page (the
    host's "fail_once"). ``vocals``: the samples of the sung lines a prepare may name, by id, which the host supplies
    when asked."""
    page = Page(await studio(session), session["store"].state)
    playback = page.song["playback"]
    files = {row["id"]: data for row, data in await served(session, playback)}
    SCENES.mkdir(parents=True, exist_ok=True)
    wav, result = SCENES / f"{name}.song-only.wav", SCENES / f"{name}.json"
    job = {"rate": rate, "importmap": await import_map(session), "playback": playback, "files": files, "steps": steps(page),
           "wav": str(wav), "result": str(result), **({"fail_once": fail_once} if fail_once else {}), "vocals": vocals or {}}
    await node("tests/song_processor.mjs", job)
    out = json.loads(result.read_text(encoding="utf-8"))
    assert out["label"] == "song-only"
    samples = song_only(wav, rate)
    assert len(samples) == 2 * out["frames"]
    return page.song, out, samples


def peak(samples, first_frame, last_frame):
    return max((abs(x) for x in samples[2 * first_frame:2 * last_frame]), default=0.0)


def reply(out, generation, kind):
    """The processor's one acknowledgment of this kind for this request. A callback can post other replies too."""
    answer, = [a for a in out["answers"] if a["generation"] == generation and a["type"] == kind]
    return answer


def pool_at(out, frame):
    """The active voices of the playing instance once it has played to ``frame``: after the quantum whose position
    answer gives that frame."""
    quantum, = [a["quantum"] for a in out["answers"] if a["type"] == "position" and a["frame"] == frame]
    return out["voices"][quantum]


def accepted(out):
    """The notes the engine accepted, by key: their ids (one note of each key in these scenes)."""
    notes = {t["key"]: t["note"] for t in out["transitions"] if t["kind"] == "accept"}
    assert len(notes) == sum(t["kind"] == "accept" for t in out["transitions"])
    return notes


def realized(out, note):
    """How the engine realized a note, in order: each "realize" decision's operation, with the decision."""
    return [(t["operation"], t) for t in out["transitions"] if t["kind"] == "realize" and t["note"] == note]


async def check_stopped_while_a_fresh_instance_is_prepared_the_asked_position_stays():
    # A song plays to its end; Play from bar 1 beat 3 starts a fresh preparation; Stop comes before it plays. The
    # finished instance's position is no answer to that Stop: the page keeps the tick it asked for, and nothing waits.
    # Its page's first Play found no sound: a module the worklet imports could not be fetched. The next Play, in the
    # same page, loads it again (the host fails when it cannot), sharing what was loaded (the host refuses a module
    # made twice).
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty)
        song, out, _ = await scene(empty, "stop-while-preparing", lambda page: [
            page.prepare(1, 0), {"supply": True}, {"until": "ended", "limit": 1000},
            page.prepare(2, 960), {"send": {"type": "pause", "generation": 3}},
        ], fail_once="/static/engine/dispatcher.js")
        assert out["failed_first"] == "ENGINE_MISSING"
        ended = reply(out, 1, "ended")
        assert (ended["finished"], ended["tick"]) == (True, song["total_ticks"])  # the end is its last group's tick
        paused = reply(out, 3, "paused")
        assert paused == {"quantum": paused["quantum"], "type": "paused", "generation": 3}


async def check_a_pause_on_a_group_boundary_answers_with_the_groups_tick():
    # At 44.1 kHz and 120 BPM, tick 2009 is at frame 92288.4375; the cursor delivers it at 92288, the end of quantum
    # 721. Paused there, the answer gives the group's tick, which that frame read through the time map does not.
    async with project() as empty:
        await install(empty)
        await start(empty, 2, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[{"position": "2:1:89", "pitch": 64, "duration": "4n"}])
        _, out, _ = await scene(empty, "pause-on-a-group", lambda page: [
            page.prepare(1, 0), {"supply": True}, {"quanta": 721}, {"send": {"type": "pause", "generation": 2}},
            {"send": {"type": "resume", "generation": 3}},
        ], rate=44_100)
        paused, playing = reply(out, 2, "paused"), reply(out, 3, "playing")
        assert (paused["type"], paused["frame"], paused["tick"], paused["finished"]) == ("paused", 92288, BAR + 89, False)
        assert (playing["type"], playing["generation"], playing["tick"]) == ("playing", 3, BAR + 89)


async def check_one_content_is_parsed_once_and_a_cancelled_requests_banks_go_with_it():
    async with project() as empty:
        folder = await install(empty)
        # the same content under a second path, after the default one by name: the default soundfont and an alternate one
        (folder / "Twin.sf2").write_bytes((folder / DEFAULT).read_bytes())
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await ask(empty, "create_track", track="Alt", instrument=40, soundfont="Twin.sf2")
        await write(empty)
        await write(empty, "Alt")
        song, out, _ = await scene(empty, "bank-ownership", lambda page: [
            page.prepare(1, 0), {"supply": True}, {"send": {"type": "pause", "generation": 2}},  # cancelled before it plays
            page.prepare(3, 0), {"supply": True}, {"until": "position", "limit": 4},
        ])
        banks = song["playback"]["banks"]
        assert {row["soundfont"]: row["role"] for row in banks} == {DEFAULT: "default", "Twin.sf2": "alternate"}
        assert len({row["id"] for row in banks}) == 2 and len({row["sha256"] for row in banks}) == 1
        ids = {row["soundfont"]: row["id"] for row in banks}
        first, again = reply(out, 1, "need"), reply(out, 3, "need")
        assert len(first["banks"]) == 1 and first["banks"][0] in ids.values() and first["schedule"] is True
        assert again["banks"] == first["banks"] and again["schedule"] is False
        assert "performance" not in reply(out, 2, "paused")
        assert not any(a["type"] == "failed" or (a["generation"] == 1 and a["type"] == "playing") for a in out["answers"])
        # Both bindings used one loader result. Cancellation released them and the next request parsed fresh content.
        cancelled, active = out["banks"]
        assert cancelled == {"generation": 1, "loaded": dict.fromkeys(ids.values(), 1), "parses": 1, "remaining": []}
        assert active == {"generation": 3, "loaded": dict.fromkeys(ids.values(), 2), "parses": 2}
        playing = reply(out, 3, "playing")
        assert (playing["performance"], playing["tick"], playing["frame"]) == (song["playback"]["performance"], 0, 0)
        attacks = [t for t in out["transitions"] if t.get("operation") == "attack"]
        assert sorted((t["generation"], t["origin"], t["material"]["soundBank"]) for t in attacks) == sorted([
            (3, track_row(song)["id"], ids[DEFAULT]), (3, track_row(song, "Alt")["id"], ids["Twin.sf2"]),
        ])
        serviced = reply(out, 3, "position")
        assert (serviced["performance"], serviced["frame"]) == (playing["performance"], QUANTUM)
        assert {v["note"] for v in out["voices"][serviced["quantum"]]} == {t["note"] for t in attacks}


async def check_the_song_only_output_of_one_interval_follows_the_mute():
    # The same interval twice, its track muted in the second: the one output file each time is what both read.
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty)
        origin = track_row(await studio(empty))["id"]
        heard = []
        for name, mute in (("open", []), ("muted", [origin])):
            _, out, samples = await scene(empty, f"mute-{name}", lambda page, mute=mute: [
                {"send": {"type": "mute", "origins": mute}}, page.prepare(1, 0), {"supply": True}, {"quanta": 100},
            ])
            assert out["frames"] == 100 * QUANTUM
            heard.append(peak(samples, 0, out["frames"]))
        assert heard[0] > 0 and heard[1] == 0


# Two sung lines sharing nothing but the song, of two vocal tracks (by id): the track 91's from 0.01 s at the instance's
# rate, all left; the track 92's from 1.99 s at half that rate, all right, its end past the song's, which ends inside a
# render quantum (2 s at 44.1 kHz: 88200 frames).
RATE_44K = 44_100
VOCAL_A, VOCAL_B = 91, 92


def sung_mix(**levels):
    """A vocal track's mix as the page sends it, whole: full volume, centered, and dry unless a send is given, so that
    a check of the line itself hears nothing of the song's effects."""
    return {"volume": 127, "pan": 64, "reverb": 0, "chorus": 0, "delay": 0, **levels}


LINES = [
    {"id": 1, "sha256": "a" * 64, "track": VOCAL_A, "seconds": 0.01, "rate": RATE_44K, "samples": 1000, "mix": sung_mix(pan=0)},
    {"id": 2, "sha256": "b" * 64, "track": VOCAL_B, "seconds": 1.99, "rate": RATE_44K // 2, "samples": 441, "mix": sung_mix(pan=127)},
]
# another project's line 1: the same id, other content
OTHER = [{**LINES[0], "sha256": "c" * 64}]
SAMPLES = {"1": [0.5] * 1000, "2": [0.25] * 441}


def channel(samples, side, first, last):
    return samples[2 * first + side:2 * last:2]


async def check_sung_lines_are_mixed_by_frame_with_their_gains_and_their_mutes():
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty)
        origin = track_row(await studio(empty))["id"]  # the track switched off: what sounds is the lines alone
        _, out, samples = await scene(empty, "vocals", lambda page: [
            {"send": {"type": "mute", "origins": [origin]}}, page.prepare(1, 0, LINES), {"supply": True},
            {"until": "ended", "limit": 800},
        ], rate=RATE_44K, vocals=SAMPLES)
        need = reply(out, 1, "need")
        assert sorted(need["vocals"]) == ["1", "2"]
        ended = reply(out, 1, "ended")["frame"]
        assert ended == 2 * RATE_44K and ended % QUANTUM  # the song's end, inside a quantum
        start_a, start_b = round(0.01 * RATE_44K), round(1.99 * RATE_44K)
        # "a": its first sample at its frame, full volume and all left; nothing before it, nothing after its last
        assert set(channel(samples, 0, 0, start_a)) == {0.0} and set(channel(samples, 0, start_a + 1, start_a + 999)) == {0.5}
        assert max(abs(x) for x in channel(samples, 1, start_a, start_a + 1000)) < 1e-6
        assert close(channel(samples, 0, start_a + 999, start_a + 1000)[0], 0.5)
        assert set(channel(samples, 0, start_a + 1000, start_b)) == {0.0}
        # "b": half the rate, so each sample two frames; all right; cut where the song ends, the partial quantum included
        assert set(channel(samples, 1, start_b, ended)) == {0.25} and set(channel(samples, 1, ended, out["frames"])) == {0.0}
        assert max(abs(x) for x in channel(samples, 0, start_b, ended)) < 1e-6

        # a vocal track switched off and on while it plays, by its id as any track is; a pause and resume; a seek with the
        # same lines needs nothing
        _, out, samples = await scene(empty, "vocals-mute", lambda page: [
            {"send": {"type": "mute", "origins": [origin]}}, page.prepare(1, 0, LINES), {"supply": True}, {"quanta": 5},
            {"send": {"type": "mute", "origins": [origin, VOCAL_A]}}, {"quanta": 2},
            {"send": {"type": "pause", "generation": 2}}, {"send": {"type": "resume", "generation": 3}},
            {"send": {"type": "mute", "origins": [origin]}}, {"quanta": 2},
            page.prepare(4, 960, LINES), {"until": "playing", "limit": 400}, {"quanta": 2},
            {"send": {"type": "pause", "generation": 5}}, page.prepare(6, 0, OTHER),
        ], rate=RATE_44K, vocals=SAMPLES)
        assert close(peak(samples, start_a, 5 * QUANTUM), 0.5)
        assert peak(samples, 5 * QUANTUM, 7 * QUANTUM) == 0  # switched off from the next quantum on
        assert close(peak(samples, 7 * QUANTUM, 9 * QUANTUM), 0.5)  # on again where it was, after the resume
        assert [a for a in out["answers"] if a["type"] == "need" and a["generation"] == 4] == []
        # a line of the same id with other content, the instance with the first one paused and kept: asked for, not reused
        assert reply(out, 6, "need")["vocals"] == ["1"]
        assert not any(a["type"] == "failed" for a in out["answers"])


async def check_a_sung_line_sounds_on_after_every_track_of_the_file_has_ended():
    # Two seconds of song whose instrument tracks and conductor end by its middle, at ends of their own. A line sung from
    # before the last of these ends sounds on to its own end, and the song plays on to the end of its sections: in the
    # studio's play and in the common audio output, asked for more than there is.
    line = {"id": 4, "sha256": "e" * 64, "track": VOCAL_A, "seconds": 0.9, "rate": 48_000, "samples": 48_000, "mix": sung_mix(pan=0)}
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        for track, beat in (("Lead", 3), ("Bass", 2)):
            await ask(empty, "create_track", track=track, instrument=73)
            await write(empty, track)
            await ask(empty, "set_track", track=track, track_end={"section": "A", "bar": 1, "beat": beat})
        await ask(empty, "set_song_info", track_end={"section": "A", "bar": 1, "beat": 2})
        read = await studio(empty)
        assert max(m["tick"] for m in read["playback"]["schedule"]["messages"]) == BAR // 2 < read["total_ticks"] == BAR
        tracks = [track_row(read, track)["id"] for track in ("Lead", "Bass")]  # switched off: what sounds is the line alone
        _, out, played = await scene(empty, "sung-past-the-tracks", lambda page: [
            {"send": {"type": "mute", "origins": tracks}}, page.prepare(1, 0, [line]), {"supply": True}, {"until": "ended", "limit": 1000},
        ], vocals={"4": [0.5] * line["samples"]})
        ended = reply(out, 1, "ended")
        assert (ended["frame"], ended["tick"], ended["finished"]) == (96_000, BAR, True)
        frames, data, sung = await engine_module.common_audio(
            empty["ws"], engine_module.performance(empty["ws"], empty["store"].state), 0.0, 3.0,
            sung=[(line, array.array("f", [0.5] * line["samples"]).tobytes())], mute={"origins": tracks})
        assert (frames, sung) == (96_000, [VOCAL_A])
        for samples in (played, array.array("f", data)):
            assert set(channel(samples, 0, 43_201, 91_199)) == {0.5}  # through frame 48000, where the last track ends
            assert set(channel(samples, 0, 0, 43_200)) == set(channel(samples, 0, 91_200, 96_000)) == {0.0}


def window(samples, first_quantum, last_quantum):
    """The loudest sample of the quanta from ``first_quantum`` to before ``last_quantum``."""
    return peak(samples, first_quantum * QUANTUM, last_quantum * QUANTUM)


async def check_a_mix_saved_while_playing_is_heard_from_where_the_song_is_without_a_new_preparation():
    # One held note. A saved volume change (the AI's, as here, or the person's) reaches the instance that plays only
    # through its adoption of the new schedule: no preview was sent, and no later message carries the level. The same
    # instance plays on from the frame it reached, at the new level, with no quantum silent; a preview then replaces the
    # level where the song holds it, and its end gives back the level the schedule holds there.
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73, mix={"reverb": 0})  # no tail across the windows
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": "1n"}])
        await ask(empty, "set_track", track="Lead", mix={"volume": 40})
        quiet = (await studio(empty))["playback"]
        await ask(empty, "set_track", track="Lead", mix={"volume": None})  # the instrument's own volume again: the song the scene's page plays first
        origin = track_row(await studio(empty))["id"]

        def steps(page, *, adopts=True, previews=True):
            adopt = {"type": "adopt", "generation": 2, "from": page.song["playback"]["performance"], "performance": quiet["performance"],
                     "schedule": quiet["schedule"], "vocals": []}
            mix = lambda tracks: [{"send": {"type": "mix", "tracks": tracks, "vocals": {}}}] if previews else []
            return [page.prepare(1, 0), {"supply": True}, {"until": "playing", "limit": 100}, {"quanta": 200},
                    *([{"send": adopt}] if adopts else []), {"quanta": 100},
                    *mix({str(origin): {"7": 127}}), {"quanta": 100}, *mix({}), {"quanta": 100}]

        song, out, samples = await scene(empty, "mix-adopted", steps)
        _, _, unpreviewed = await scene(empty, "mix-adopted-alone", lambda page: steps(page, previews=False))
        _, _, before = await scene(empty, "mix-not-adopted", lambda page: steps(page, adopts=False, previews=False))
        assert quiet["performance"] != song["playback"]["performance"]
        adopted = reply(out, 2, "playing")
        played = [a for a in out["answers"] if a["type"] == "position" and a["generation"] == 1]
        assert (adopted["performance"], adopted["frame"]) == (quiet["performance"], played[-1]["frame"])
        assert not [a for a in out["answers"] if a["type"] in ("need", "failed") and a["generation"] == 2]
        assert len(out["banks"]) == 1  # the one instance prepared: the adoption made none
        at = adopted["quantum"]
        # each level against the same quanta of the song without the change: the held note's own level moves as it sounds
        level = lambda output, n: window(output, at + n * 100 + 10, at + (n + 1) * 100)
        assert 0 < level(samples, 0) < level(before, 0) / 2, (level(samples, 0), level(before, 0))
        assert level(samples, 1) > level(before, 1), (level(samples, 1), level(before, 1))
        assert close(level(samples, 2), level(unpreviewed, 2), rel=0.05), (level(samples, 2), level(unpreviewed, 2))
        assert all(window(samples, q, q + 1) > 0 for q in range(at, at + 300))  # it played on, no quantum silent


async def check_a_mix_previewed_on_a_shared_channel_is_the_later_track_s_where_both_give_a_level():
    # Low and Lead play on channel 1 of the second port. Low's mix lowers the volume and Lead, after it in the file, sends
    # none, so Lead's note plays at Low's. A preview of Lead's is heard where the song would send it, after Low's, so one
    # of Low's beside it changes nothing; and with Lead's gone, Low's level is what Lead plays at again, previewed or not.
    # A held note's own level moves as it sounds, so a level is only compared with the same quanta of another output.
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Low", instrument=73, port=2, channel=1, mix={"volume": 40, "reverb": 0})
        await ask(empty, "create_track", track="Lead", instrument=73, port=2, channel=1, instrument_at_start=False)  # nor a mix with it
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": "1n"}])
        song = await studio(empty)
        low, lead = (str(track_row(song, name)["id"]) for name in ("Low", "Lead"))

        async def heard(name, previews):
            """The first quantum of the first preview, and the output: 100 quanta played on, then 100 for each preview."""
            _, out, samples = await scene(empty, name, lambda page: [
                page.prepare(1, 0), {"supply": True}, {"until": "playing", "limit": 100}, {"quanta": 100},
                *(step for tracks in previews for step in ({"send": {"type": "mix", "tracks": tracks, "vocals": {}}}, {"quanta": 100})),
            ])
            return reply(out, 1, "playing")["quantum"] + 101, samples

        loud = {lead: {"7": 127}}
        first, samples = await heard("mix-shared-channel", ({}, loud, {**loud, low: {"7": 10}}, {}, {low: {"7": 127}}, {}))
        # each preview against the one level it is to be heard at, given alone; and against the song with none
        same, alone = await heard("mix-shared-channel-alone", ({}, loud, loud, {}, loud, {}))
        still, unpreviewed = await heard("mix-shared-channel-none", ({},) * 6)
        assert first == same == still and apart(samples, alone, 0, first + 600) == 0
        for n, previewed in enumerate((False, True, True, False, True, False)):
            level, held = (window(one, first + n * 100 + 10, first + n * 100 + 100) for one in (samples, unpreviewed))
            assert held > 0 and (level > 3 * held if previewed else close(level, held, rel=0.05)), (n, level, held)


def apart(samples, control, first_quantum, last_quantum):
    """The largest difference between two outputs over the quanta from ``first_quantum`` to before ``last_quantum``."""
    first, last = 2 * first_quantum * QUANTUM, 2 * last_quantum * QUANTUM
    return max((abs(a - b) for a, b in zip(samples[first:last], control[first:last])), default=0.0)


async def check_a_vocal_track_is_switched_on_and_off_where_the_song_is_without_a_new_preparation():
    # A vocal track switched off when Play was pressed: the song is prepared and plays without its line. Switched on, its
    # line is adopted with its samples by the instance that plays; switched off, it is let go; switched on again while
    # paused, it is adopted there and heard as the song plays on. Against the same frames of the same song played with no
    # line at all, nothing else that is heard changes.
    line = {"id": 3, "sha256": "d" * 64, "track": VOCAL_A, "seconds": 0, "rate": 48_000, "samples": 96_000, "mix": sung_mix()}
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": "1n"}])

        def steps(page, sung):
            performance = page.song["playback"]["performance"]
            add = {line["sha256"]: [0.25] * line["samples"]}

            def switched(generation, on):  # as the page does with the song read after the switch
                adopt = {"type": "adopt", "generation": generation, "from": performance, "performance": performance,
                         "vocals": [line] if on else [], "add": add if on else {}}
                return [*([{"send": adopt}] if sung else []), {"send": {"type": "mute", "origins": [] if on else [VOCAL_A]}}]

            return [{"send": {"type": "mute", "origins": [VOCAL_A]}}, page.prepare(1, 0), {"supply": True},
                    {"until": "playing", "limit": 100}, {"quanta": 100},
                    *switched(2, True), {"quanta": 50}, *switched(3, False), {"quanta": 50},
                    {"send": {"type": "pause", "generation": 4}}, *switched(5, True), {"send": {"type": "resume", "generation": 6}}, {"quanta": 50}]

        song, out, samples = await scene(empty, "vocal-switched", lambda page: steps(page, True))
        _, _, control = await scene(empty, "vocal-switched-control", lambda page: steps(page, False))
        assert not reply(out, 1, "need")["vocals"]
        on = reply(out, 1, "playing")["quantum"] + 101  # the first quantum after the 100 played on
        assert out["frames"] == (on + 150) * QUANTUM and window(control, on, on + 150) > 0
        assert apart(samples, control, 0, on) == 0
        assert apart(samples, control, on, on + 50) > 0.1
        assert apart(samples, control, on + 50, on + 100) == 0  # the accompaniment played on as it was
        assert apart(samples, control, on + 100, on + 150) > 0.1
        # its samples are let go with it, once the instance has played it too: held from the first adoption (step 5) until
        # the one without it (step 8), before another quantum, and again from the one while paused (step 12)
        assert out["sung_held"] == [0] * 5 + [1] * 3 + [0] * 4 + [1] * 4
        for generation, kind in ((2, "playing"), (3, "playing"), (5, "paused")):  # it answers as it was, playing or paused
            assert reply(out, generation, kind)["performance"] == song["playback"]["performance"]
        assert len(out["banks"]) == 1 and not any(a["type"] == "failed" for a in out["answers"])  # one instance throughout


async def check_a_mix_previewed_leaves_a_level_a_curve_holds_and_sets_a_send_never_set():
    # The note's volume is a curve's from the song's start (its point at 1:1:0 takes the place of the track's mix level
    # there): a preview of the volume changes nothing heard, and its end leaves the curve's level as it is. The track
    # sets no chorus send, so the engine holds its own: a preview of one is heard. Each against the same frames of the
    # same song played with no preview; once with the track's pan and reverb its mix's, and once with them curves from
    # the song's start too, so no level of the track's mix is left in the song.
    starts = {"volume": 60, "pan": 64, "reverb": 0}
    for curved in (("volume",), ("volume", "pan", "reverb")):
        async with project() as empty:
            await install(empty)
            await start(empty, 1, bpm=120)
            await ask(empty, "create_track", track="Lead", instrument=73, mix={"reverb": 0})
            await write(empty, notes=[{"position": "1:1:0", "pitch": 64, "duration": "1n"}],
                        controllers=[{"controller": name, "shape": "step", "points": [["1:1:0", starts[name]]]} for name in curved])
            song = await studio(empty)
            origin = track_row(song)["id"]
            sent = [m for m in song["playback"]["schedule"]["messages"] if m["origin"] == origin and m["data"][0] & 0xF0 == 0xB0]
            # each level once, by its controller: the mix's own are the marked ones and go out before a curve's
            levels = [(m["tick"], m["data"][1:], m.get("mix", False)) for m in sent if m["data"][1] in (7, 10, 91, 93)]
            assert sorted(levels) == [(0, [7, 60], False), (0, [10, 64], "pan" not in curved), (0, [91, 0], "reverb" not in curved)]
            assert [marked for *_, marked in levels] == sorted((marked for *_, marked in levels), reverse=True)

            def steps(page, mix):
                played = [page.prepare(1, 0), {"supply": True}, {"until": "playing", "limit": 100}, {"quanta": 200}]
                for levels in ({"7": 127}, {}, {"93": 127}):  # the volume previewed, its end, then a chorus send
                    if mix:
                        played.append({"send": {"type": "mix", "tracks": {str(origin): levels} if levels else {}, "vocals": {}}})
                    played.append({"quanta": 100})
                return played

            name = f"mix-under-curves-{'-'.join(curved)}"
            _, out, samples = await scene(empty, name, lambda page: steps(page, True))
            _, unchanged, control = await scene(empty, f"{name}-control", lambda page: steps(page, False))
            moved = reply(out, 1, "playing")["quantum"] + 201  # the first quantum after the 200 played on
            assert reply(unchanged, 1, "playing")["quantum"] + 201 == moved and out["frames"] == unchanged["frames"]
            assert window(control, moved, moved + 200) > 0
            assert apart(samples, control, 0, moved + 200) == 0, curved  # the volume previewed, then its end: nothing heard changed
            assert apart(samples, control, moved + 200, moved + 300) > 0, curved  # the chorus send previewed is heard


async def check_a_pan_previewed_leaves_the_random_pan_the_song_gives_the_part():
    # The mix's pan is the base; the part's random pan stands over it from the first note. A preview of the mix's pan, and
    # its end, leave every note a place of its own: with the random placement lost, the notes attacked after either would
    # all lie at one place. The places themselves are the engine's choice, so only that they differ is asked.
    async with project() as empty:
        await install(empty)
        await start(empty, 2, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=73, mix={"pan": 40, "reverb": 0}, gs={"pan": "random"})
        await write(empty, notes=[{"position": f"{1 + n // 8}:{1 + n % 8 // 2}:{n % 2 * 240}", "pitch": 64, "duration": 200} for n in range(16)])
        origin = track_row(await studio(empty))["id"]
        _, out, samples = await scene(empty, "random-pan-preview", lambda page: [
            page.prepare(1, 0), {"supply": True}, {"until": "playing", "limit": 100}, {"quanta": 200},
            {"send": {"type": "mix", "tracks": {str(origin): {"10": 127}}, "vocals": {}}}, {"quanta": 400},
            {"send": {"type": "mix", "tracks": {}, "vocals": {}}}, {"quanta": 350},
        ])
        first = reply(out, 1, "playing")["quantum"] * QUANTUM

        def places(notes):
            """How far left each of these notes lies, from the middle of it (an eighth is 12000 frames)."""
            at = [first + n * 12_000 + 2_000 for n in notes]
            sides = [[max(map(abs, channel(samples, side, frame, frame + 6_000))) for side in (0, 1)] for frame in at]
            return [left / (left + right) for left, right in sides]

        for during in ((3, 4, 5), (7, 8, 9)):  # attacked under the preview, and after its end
            found = places(during)
            assert max(found) - min(found) > 0.001, (during, found)


async def check_legato_switched_on_over_one_sounding_note_takes_it_over_without_a_second_attack():
    # A note attacked in poly mode, the legato footswitch on in the middle of it, and a second key before the first is
    # released (MIDI 1.0, Legato Footswitch). The new key takes over the sounding voices: the engine decides a take-over
    # by the footswitch and realizes the new note by moving those voices, and the pool gains none. Without and with a
    # portamento control command.
    for command in (False, True):
        async with project() as empty:
            await install(empty)
            await start(empty, 1, bpm=120)
            await ask(empty, "create_track", track="Lead", instrument=73)
            controls = [{"controller": "legato", "shape": "step", "points": [["1:1:240", 127]]}]
            if command:
                # The command names an unsounding key. Its pitch starts the glide, while 60 supplies the voices.
                controls.extend([{"controller": "portamento_time", "points": [["1:2:0", 32]]},
                                 {"controller": 84, "points": [["1:2:0", 62]]}])
            await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": 720},
                                      {"position": "1:2:0", "pitch": 64, "duration": "4n"}], controllers=controls)
            name = "legato-command" if command else "legato-mid-note"
            _, out, _ = await scene(empty, name, lambda page: [page.prepare(1, 0), {"supply": True}, {"quanta": 376}])
            notes = accepted(out)
            # at 48 kHz and 120 BPM the second key (tick 480) is at frame 24000, inside quantum 187
            transfer, = [t for t in out["transitions"] if t["kind"] == "transfer"]
            assert (transfer["frame"], transfer["cause"], transfer["source"], transfer["note"]) == (24000, "legato", notes[60], notes[64]), name
            (operation, moved), = realized(out, notes[64])
            assert operation == "transfer", name
            before, after = pool_at(out, 23936), pool_at(out, 24064)
            assert before and {v["note"] for v in before} == {notes[60]}, "the first note no longer sounds where the second key comes"
            assert {v["note"] for v in after} == {notes[64]} and [v["sample"] for v in after] == [v["sample"] for v in before], name
            assert {v["start"] for v in after} == {0}, name
            if command:
                used, = [t for t in out["transitions"] if t["kind"] == "portamentoConsumed"]
                assert (used["from"], used["source"], used["note"]) == (62, notes[60], notes[64])
                assert moved["zones"] and all(z["glide"]["from"] == 62 for z in moved["zones"])
                assert sorted(v["tuningCents"] for v in after) == sorted(v["tuningCents"] + 200 for v in before)
            lifted, = [t for t in out["transitions"] if t["kind"] == "keyUp"]
            ended, = [t for t in out["transitions"] if t["kind"] == "end"]
            assert (lifted["frame"], lifted["note"], lifted["transferredTo"]) == (36000, notes[60], notes[64]), name
            assert (ended["frame"], ended["note"], ended["reason"]) == (48000, notes[64], "noteOff"), name


# The engine's sample bank (the technical fixture) with its one instrument decaying to a sustain level 60 dB below its
# peak in a second, and releasing as fast as the volume envelope allows: a released voice falls past its sustain level
# within a few hundred frames, so where its release starts decides whether the re-damper (GM2 3.3.7) catches it. The
# bank's own zone holds a constant level (sustain 0), which no released level is below, so it is never caught: it could
# not tell two release starts apart by a hold.
DECAY_TO_SUSTAIN = ((36, 0), (37, 600), (38, -7200))  # decayVolEnv (timecents), sustainVolEnv (cB), releaseVolEnv


async def check_a_release_starts_at_its_own_frame_however_the_engine_is_moved_to_it():
    # A piano note (program 0, GM2) shorter than the engine's minimum length, so its release is decided for a frame no
    # message falls on, and the damper down soon after it. Played after an activation at beat 2 (frame 24000, half a
    # render quantum off the frames the preparation's spans start at) and prepared from the start through tick 1440,
    # the engine is moved in spans that start at different frames around that release. The release starts at its own
    # frame either way, so the level the damper decides on, the hold, and what the cut at tick 1440 starts again agree.
    async with project() as empty:
        await install(empty, generators=DECAY_TO_SUSTAIN)
        await start(empty, 1, bpm=120)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "data": GM2_ON}])
        await ask(empty, "create_track", track="Lead", instrument=0)
        await write(empty, notes=[{"position": "1:2:24", "pitch": 60, "duration": 24, "velocity": 96}],
                    controllers=[{"controller": "sustain", "shape": "step", "points": [["1:1:0", 0], ["1:2:63", 127]]}])
        _, played, _ = await scene(empty, "beat-2-played", lambda page: [
            page.prepare(1, 480), {"supply": True}, {"until": "playing", "limit": 100}, {"quanta": 374},
            {"send": {"type": "pause", "generation": 2}}, {"send": {"type": "resume", "generation": 3}}, {"quanta": 4},
        ])
        _, prepared, _ = await scene(empty, "tick-1440-prepared", lambda page: [
            page.prepare(1, 1440), {"supply": True}, {"until": "playing", "limit": 100}, {"quanta": 3},
        ])
        paused = reply(played, 2, "paused")
        assert paused["frame"] == 72000  # the cut of the played history is at tick 1440 too

        def at_damper(out):
            delivery, = [d for d in out["deliveries"] if d["data"][0] & 0xF0 == 0xB0 and d["data"][1:] == [64, 127]]
            # Oscillator phase is not part of the hold decision.
            return delivery["frame"], [{k: value for k, value in v.items() if k != "cursor"} for v in delivery["voices"]]

        frame, voices = at_damper(played)
        assert voices and all(v["release"] is not None and v["released"] == v["release"] for v in voices)
        assert at_damper(prepared) == (frame, voices)  # the release, and the level the damper decides on, are the same
        release = voices[0]["release"]

        def next_span(out):
            """Where the first span at or after the release starts: where a release taken at a span's start would start."""
            return min(s["frame"] for s in out["spans"] if s["frame"] >= release)

        assert next_span(played) != next_span(prepared), "the two histories no longer move through different spans there"

        def decided(out):
            return [(t["frame"], t["kind"], t.get("cause")) for t in out["transitions"] if t["kind"] in ("hold", "restart", "end")]

        assert decided(played) == decided(prepared)
        assert pool_at(played, 72512) == pool_at(prepared, 72512)


async def check_a_tuned_key_taken_over_sounds_where_the_new_key_sounds():
    # The original instant move from 61.5 to 64, a glide within one integral key, exact unison and a
    # fractional destination. MIDI Tuning Standard frequency data gives the high fraction byte in 128ths.
    for target, fraction, time in ((64, 0, 0), (61, 0, 32), (61, 64, 32), (64, 74, 32)):
        async with project() as empty:
            await install(empty)
            await start(empty, 1, bpm=120)
            tuning = [60, 61, 64, 0]
            if fraction:
                tuning.extend([target, target, fraction, 0])
            await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "data": [127, 127, 8, 2, 40, len(tuning) // 4, *tuning]}])
            await ask(empty, "create_track", track="Lead", instrument=40)
            controls = [{"controller": 84, "shape": "step", "points": [["1:2:0", 60]]}]
            if time:
                controls.append({"controller": "portamento_time", "points": [["1:2:0", time]]})
            await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": "2n"},
                                      {"position": "1:2:0", "pitch": target, "duration": "2n"}], controllers=controls)
            name = f"tuned-{target}-{fraction}" if time else "tuned-take-over"
            _, out, _ = await scene(empty, name, lambda page: [
                page.prepare(1, 0), {"supply": True}, {"quanta": 250},
                {"send": {"type": "pause", "generation": 2}}, {"send": {"type": "resume", "generation": 3}}, {"quanta": 2},
            ])
            notes = accepted(out)
            (attack, struck), = realized(out, notes[60])
            assert (attack, struck["zoneKey"]) == ("attack", 61), name  # the tuning reached the engine: 60 is selected where it puts it
            transfer, = [t for t in out["transitions"] if t["kind"] == "transfer"]
            assert (transfer["frame"], transfer["cause"], transfer["source"], transfer["note"]) == (24000, "portamentoControl", notes[60], notes[target]), name
            (moved, take_over), (restarted, later) = realized(out, notes[target])
            assert (moved, restarted) == ("transfer", "restart") and later["zoneKey"] == target, name
            assert {z["targetKey"] for z in take_over["zones"]} == {z["targetKey"] for z in later["zones"]} == {later["zoneKey"]}, name
            destination = target + fraction / 128
            # CC5=32 runs at 1191 sixteenths of a semitone per second in the Sound Canvas rate table.
            seconds = abs(destination - 61.5) * 16 / 1191 if time else 0
            glides = [z["glide"] for z in take_over["zones"]]
            for glide in glides:
                if seconds:
                    assert glide["from"] == 61.5 and glide["seconds"] == seconds, name
                else:
                    assert glide is None, name
            assert all(z["glide"] is None for z in later["zones"]), name

            def sounding(record, frame, pitch, target=target):
                voices = pool_at(record, frame)
                assert voices and {v["note"] for v in voices} == {accepted(record)[target]}
                assert all(math.isfinite(v["cursor"]) for v in voices)
                # The fixture has two layers rooted at 65, with fine tunings of 0 and -9 cents.
                expected = [2 ** (((pitch - 65) * 100 + fine) / 1200) for fine in (-9, 0)]
                assert close(sorted(v["ratio"] for v in voices), expected), (frame, pitch)
                return sorted((v["sample"], v["targetKey"]) for v in voices)

            opening = 61.5 if seconds else destination
            zones = sounding(out, 24064, opening)
            if seconds:
                # The next span begins 64 frames into the glide, at the same rate in either direction.
                advance = math.copysign(64 * 1191 / (16 * 48000), destination - opening)
                assert sounding(out, 24192, opening + advance) == zones, name
            # At 64 + 74/128 the last step at this rate is less than a cent. The ratio must reach the endpoint.
            assert sounding(out, 32000, destination) == sounding(out, 32128, destination) == zones, name

            # Check the cut in the take-over's own group once for each operation (instant and gliding).
            if fraction:
                continue
            _, onset, _ = await scene(empty, name + "-onset", lambda page: [
                page.prepare(1, 480), {"supply": True}, {"until": "playing", "limit": 100},
            ])
            (moved, _), (restarted, again) = realized(onset, accepted(onset)[target])
            assert (moved, restarted, again["zoneKey"]) == ("transfer", "restart", 61), name  # 60's zones, selected where 60 sounds
            assert {z["targetKey"] for z in again["zones"]} == {target}, name
            assert [z["glide"] for z in again["zones"]] == glides and sounding(onset, 24128, opening) == zones, name


async def check_a_held_transfer_restarts_with_its_material_outside_the_zone_range():
    async with project() as empty:
        await install(empty)
        await start(empty, 1, bpm=120)
        # Program 73 admits key 11. Its transferred program 40 material instead sounds at -1.
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "data": [127, 127, 8, 2, 73, 1, 11, 12, 0, 0]}])
        await ask(empty, "create_track", track="Lead", instrument=40, coarse_tuning=-12, gs={"scale_tuning": [0] * 11 + [5]})
        await ask(empty, "set_track", track="Lead", instrument_changes=[{"section": "A", "bar":1, "beat": 2, "instrument": 73}])
        await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": "2n"},
                                  {"position": "1:2:0", "pitch": 11, "duration": "2n"}],
                    controllers=[{"controller": 84, "points": [["1:2:0", 60]]}])
        _, out, _ = await scene(empty, "shifted", lambda page: [
            page.prepare(1, 0), {"supply": True}, {"quanta": 250},
            {"send": {"type": "pause", "generation": 2}}, {"send": {"type": "resume", "generation": 3}}, {"quanta": 2},
        ])
        target = accepted(out)[11]
        (move, _), (restart, again) = realized(out, target)
        assert (move, restart, again["zoneKey"], again["material"]["program"]) == ("transfer", "restart", 48, 40)
        for frame in (32000, 32128):
            voices = pool_at(out, frame)
            assert {(v["note"], v["targetKey"]) for v in voices} == {(target, -1)}
            assert sorted(v["tuningCents"] for v in voices) == [-6604, -6595]


async def check_a_glide_uses_each_layer_scale_and_both_octave_offsets():
    async with project() as empty:
        await install(empty, generators=((56, (100, 50)),))
        await start(empty, 1, bpm=120)
        await ask(empty, "create_track", track="Lead", instrument=40, gs={"scale_tuning": [50, -50] + [0] * 10})
        await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": "2n"},
                                  {"position": "1:2:0", "pitch": 61, "duration": "2n"}],
                    controllers=[{"controller": 84, "points": [["1:2:0", 60]]},
                                 {"controller": "portamento_time", "points": [["1:2:0", 32]]}])
        _, out, _ = await scene(empty, "octave", lambda page: [page.prepare(1, 0), {"supply": True}, {"quanta": 200}])
        (op, transfer), = realized(out, accepted(out)[61])
        assert op == "transfer"
        # A one-key move and a 100-cent drop in octave tuning cancel on the first
        # layer. The second moves down 50 cents and keeps its -9 cents of fine tuning.
        glides = [z["glide"] for z in transfer["zones"]]
        assert glides.count(None) == 1
        moving, = [g for g in glides if g is not None]
        assert moving["cents"] == -50 and moving["seconds"] == 8 / 1191
        for frame, second in ((23936, -209), (24064, -209), (25600, -259)):
            assert sorted(v["tuningCents"] for v in pool_at(out, frame)) == [-450, second]


async def check_a_run_that_cannot_be_made_leaves_the_playback():
    # The engine cannot be started (Node not found): nothing held is read, and the performance still plays. A new request
    # reads the identical performance once the engine can be started.
    async with project() as empty:
        await install(empty)
        await start(empty)
        await ask(empty, "create_track", track="Lead", instrument=73)
        await ask(empty, "set_track", track="Lead", instrument_changes=[{"section": "A", "bar":2, "instrument": 40}])
        await write(empty)
        with patch.object(engine_module, "_RUNS", {}):  # no run of this performance kept from another check
            with patch.object(host, "run", side_effect=OSError(errno.ENOENT, "No such file or directory", "node")):
                song = await studio(empty)
            assert song["held_unavailable"]["code"] == "ENGINE_FAILED"
            assert song["playback"]["performance"] and song["playback"]["schedule"]["messages"]
            row = track_row(song)
            assert row["channel"] is not None and row["program"] == 73 and row["sounds"] == []
            again = await studio(empty)
        assert again["playback"]["performance"] == song["playback"]["performance"]
        assert again["held_unavailable"] is None
        assert [(tick, part["sound"]["program"]) for tick, (part,) in track_row(again)["sounds"]] == [(0, 73), (BAR, 40)]
