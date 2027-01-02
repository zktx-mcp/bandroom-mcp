"""What a vocal track sends into the song's effects, heard in the song processor's own output (``song_processor.scene``)
and in the common audio output. The one instrument track is switched off, so what sounds is the line and what the effects
return of it, but in the check that compares the two: there a vocal track sings what the instrument played, so both
send, pan and set the level of one signal. The other lines are this check's own sines. What the effects return is told
apart as the difference from the same scene with the same sound dry (every send 0)."""

from __future__ import annotations

import math
from pathlib import Path
from time import monotonic

from bandroom.engine import keep_mutes

from ..authority_reads import at, bar
from ..authority_support import lists_without_dmod, soundfont_of, track_row
from .harness import BAR, DEFAULT, ask, bank, close, download, install, project, start, studio, tool, write
from .listening import given, lines_of, pcm, sung_line
from .song_processor import QUANTUM, VOCAL_A, apart, channel, peak, reply, scene, sung_mix

RATE = 48_000
BURST = [0.5 * math.sin(2 * math.pi * 440 * i / RATE) for i in range(4_800)]  # 0.1 s
HELD = [0.5 * math.sin(2 * math.pi * 440 * i / RATE) for i in range(3 * RATE)]
SECOND_BAR = 2 * RATE // QUANTUM  # the quantum bar 2 starts at: a bar of 4/4 at 120 bpm is 2 s
HEARD = 1e-3  # what an effect returns of these lines is well above this, and a difference in rounding well below


async def song(session, bars=2, soundfont=None):
    """A song at 120 bpm with one instrument track, on the fixture bank or on ``soundfont`` (bytes) in its place."""
    folder = await install(session)
    if soundfont:
        (folder / DEFAULT).write_bytes(soundfont)
    await start(session, bars, bpm=120)
    await ask(session, "create_track", track="Lead", instrument=73)
    await write(session)


async def plays(session, name, mix, samples=BURST, *, quanta=300, then=None):
    """The output of the song with one sung line from its start: ``mix`` its track's levels, ``samples`` its own.
    ``then(page, line, off)``: the steps after the supply, in place of ``quanta``; ``off`` is the instrument's id."""
    off = track_row(await studio(session))["id"]
    line = {"id": 5, "sha256": "e" * 64, "track": VOCAL_A, "seconds": 0, "rate": RATE, "samples": len(samples), "mix": mix}

    def steps(page):
        after = then(page, line, off) if then else [{"quanta": quanta}]
        return [{"send": {"type": "mute", "origins": [off]}}, page.prepare(1, 0, [line]), {"supply": True}, *after]

    _, out, output = await scene(session, f"sung-{name}", steps, vocals={"5": samples})
    assert not [a for a in out["answers"] if a["type"] == "failed"], name
    return output


def returned(wet, dry):
    """What the effects return: the output less the same line's with every send 0."""
    assert len(wet) == len(dry)
    return [a - b for a, b in zip(wet, dry)]


def scaled(part, whole, factor):
    """Whether ``part`` is ``whole`` times ``factor``, sample by sample, but for rounding."""
    return max(abs(a - factor * b) for a, b in zip(part, whole)) < HEARD / 100


async def reaches(session, tick=0):
    """What the song says each send reaches at ``tick``: the studio's series, which the performed read agrees with."""
    told = {send: at(points, tick) for send, points in (await studio(session))["sends_reach"].items()}
    if tick % BAR == 0:
        read = (await bar(session, tick // BAR + 1))["synthesizer"]
        assert {send: read[f"{send} send reaches"] for send in told} == told
    return told


async def check_a_vocal_track_alone_reaches_each_gs_effect_at_its_send_and_at_no_send_none():
    async with project() as empty:
        await song(empty)
        assert await reaches(empty) == {"reverb": "reverb", "chorus": "chorus", "delay": "delay"}
        dry = await plays(empty, "dry", sung_mix())
        assert peak(dry, 0, len(BURST)) > 0.3 and peak(dry, len(BURST), 300 * QUANTUM) == 0  # the line, and nothing after it
        back = {}
        for send in ("reverb", "chorus", "delay"):
            back[send] = returned(await plays(empty, send, sung_mix(**{send: 127})), dry)
            assert peak(back[send], len(BURST), 300 * QUANTUM) > HEARD, send  # it rings on after the line
        # the delay's one echo comes 340 ms after the line (delay1, get_guide('mix')), with nothing between them
        echo = round(0.34 * RATE)
        assert peak(back["delay"], len(BURST) + 500, echo - 500) < peak(back["delay"], echo - 500, 300 * QUANTUM) / 100
        # what is sent is the line at its volume times its send, before its pan. The send is what the engine makes of the
        # controller for a voice: 64 is the middle of its range and 40 is 40/128 of it, times the amount of its default
        # modulator (200 for the reverb, SoundFont 2.04 section 8.4.8, 1000 for the delay), cut to whole steps of 0.1 %
        for name, send, mix, factor in (("half-send", "reverb", sung_mix(reverb=64), 100 / 200), ("low-send", "reverb", sung_mix(reverb=40), 62 / 200),
                                        ("low-delay", "delay", sung_mix(delay=40), 312 / 1000),
                                        ("softer", "reverb", sung_mix(volume=90, reverb=127), (90 / 127) ** 2)):
            control = await plays(empty, f"{name}-dry", {**mix, send: 0})
            assert scaled(returned(await plays(empty, name, mix), control), back[send], factor), name
        left = await plays(empty, "left-dry", sung_mix(pan=0))
        assert scaled(returned(await plays(empty, "left", sung_mix(pan=0, reverb=127)), left), back["reverb"], 1)
        # and times the song's own gain for the send
        await ask(empty, "set_song_info", synthesizer={"reverb_gain": 0.5})
        assert scaled(returned(await plays(empty, "send-gain", sung_mix(reverb=127)), dry), back["reverb"], 0.5)


def share(part, whole):
    """How much of ``whole`` there is in ``part``: the factor that fits them best."""
    return sum(a * b for a, b in zip(part, whole)) / sum(b * b for b in whole)


async def check_a_vocal_track_and_an_instrument_of_the_same_sound_respond_to_the_same_mix_alike():
    """An instrument's note heard dry, and a vocal track that sings that very output: from there on the two differ only in
    how each answers its mix. The engine's one calculation gives both their sends and their pan, so the shares agree but
    for rounding: within 0.2 %, where a send taken as its level over 127 would be 0.8 % off at 64 and 1.6 % at 40, and at
    full volume the pan's gains within 0.0002, where one between the engine's whole steps would be 0.001 off at 65. The
    volume is each path's own, so with it the gains agree within a hundredth."""
    async with project() as empty:
        # without the fixture bank's own default modulators, whose other amounts would hide a difference
        await song(empty, soundfont=soundfont_of(lists_without_dmod(await bank())))

        async def both(name, mix, line=None):
            """The instrument's output with ``mix``, and the vocal track's of ``line`` with the same."""
            await ask(empty, "set_track", track="Lead", mix=mix)
            _, _, played = await scene(empty, f"instrument-{name}", lambda page: [page.prepare(1, 0), {"supply": True}, {"quanta": 300}])
            line = line or [x * math.sqrt(2) for x in channel(played, 0, 0, 300 * QUANTUM)]  # one side of a centered sound
            return played, await plays(empty, f"as-{name}", mix, line), line

        async def sends(system, levels):
            played, sung, line = await both(f"{system}-dry", sung_mix())
            assert peak(played, 0, 300 * QUANTUM) > 10 * HEARD and apart(played, sung, 0, 300) < HEARD / 100  # one sound
            for send, level in levels:
                wet, sung_wet, _ = await both(f"{system}-{send}-{level}", sung_mix(**{send: level}), line)
                back, sung_back = returned(wet, played), returned(sung_wet, sung)
                assert peak(back, 0, 300 * QUANTUM) > HEARD / 10, (system, send)  # the note is softer than the sines
                factor = share(sung_back, back)
                assert close(factor, 1, rel=0.002), (system, send, level, factor)
                assert max(abs(a - factor * b) for a, b in zip(sung_back, back)) < peak(back, 0, 300 * QUANTUM) / 50, (system, send)
            return line

        line = await sends("gs", (("reverb", 127), ("reverb", 64), ("reverb", 40), ("chorus", 40), ("delay", 40)))
        # the pan between center and the side, and past where it ends; then the volume with it
        for mix, apart_by in ((sung_mix(pan=40), 2e-4), (sung_mix(pan=65), 2e-4), (sung_mix(volume=64, pan=78), 0.01), (sung_mix(volume=100, pan=20), 0.01)):
            heard = await both(f"balance-{mix['volume']}-{mix['pan']}", mix, line)
            instrument, vocal = ([share(channel(output, side, 0, 300 * QUANTUM), line) for side in (0, 1)] for output in heard[:2])
            assert close(vocal, instrument, abs_=apart_by), (mix, instrument, vocal)
            if mix["pan"] == 65:
                # an equal-power pan 15 steps right of center: 65 is 1/63 of the way to the end, times 1000 (section 8.4.6)
                # cut to whole steps, where the side is at 500
                angle = (500 + 15) / 1000 * math.pi / 2
                assert close(vocal, [math.cos(angle), math.sin(angle)], abs_=2e-4), vocal

        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "xg_on"}])
        await ask(empty, "set_effects", xg_variation={"type": "delay_lcr", "connection": "system"})
        await sends("xg", (("reverb", 127), ("chorus", 127), ("delay", 127)))


async def check_a_send_that_reaches_nothing_gives_nothing_and_the_song_says_so():
    async with project() as empty:
        await song(empty)
        every = sung_mix(reverb=127, chorus=127, delay=127)
        dry = await plays(empty, "nothing-dry", sung_mix())
        await ask(empty, "set_song_info", synthesizer={"reverb_gain": 0, "chorus_gain": 0, "delay_gain": 0})
        assert set((await reaches(empty)).values()) == {"nothing"}
        assert apart(await plays(empty, "no-gain", every), dry, 0, 300) == 0
        await ask(empty, "set_song_info", synthesizer={"reverb_gain": 1, "chorus_gain": 1, "delay_gain": 1, "effects": False})
        assert set((await reaches(empty)).values()) == {"nothing"}
        assert apart(await plays(empty, "effects-off", every), dry, 0, 300) == 0


async def check_in_xg_the_third_send_reaches_the_variation_only_while_it_is_a_system_effect():
    async with project() as empty:
        await song(empty)
        await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":1, "message": "xg_on"}])
        dry = await plays(empty, "xg-dry", sung_mix())
        assert await reaches(empty) == {"reverb": "xg_reverb", "chorus": "xg_chorus", "delay": "nothing"}
        for send in ("reverb", "chorus"):
            wet = await plays(empty, f"xg-{send}", sung_mix(**{send: 127}))
            assert peak(returned(wet, dry), len(BURST), 300 * QUANTUM) > HEARD, send
        assert apart(await plays(empty, "xg-insertion", sung_mix(delay=127)), dry, 0, 300) == 0  # the variation is an insertion effect
        await ask(empty, "set_effects", xg_variation={"type": "delay_lcr", "connection": "system"})
        assert (await reaches(empty))["delay"] == "xg_variation"
        wet = await plays(empty, "xg-variation", sung_mix(delay=127))
        assert peak(returned(wet, dry), len(BURST), 300 * QUANTUM) > HEARD


async def check_the_sends_follow_the_songs_effects_where_an_entry_or_a_reset_changes_them():
    # A line held over the bar line, against the same song and line dry: what the effects return up to bar 2 and from it.
    async with project() as empty:
        await song(empty)

        async def back(name, entry, send):
            await ask(empty, "set_song_info", system_exclusive=[{"section": "A", "bar":2, **entry}])
            dry = await plays(empty, f"{name}-dry", sung_mix(), HELD, quanta=SECOND_BAR + 375)
            found = returned(await plays(empty, name, sung_mix(**{send: 127}), HELD, quanta=SECOND_BAR + 375), dry)
            assert peak(found, RATE, SECOND_BAR * QUANTUM) > HEARD, name
            return found

        end = (SECOND_BAR + 375) * QUANTUM  # a second into bar 2, the line still sung
        quiet = await back("level-0", {"effects": {"reverb": {"level": 0}}}, "reverb")
        assert peak(quiet, end - RATE // 2, end) < HEARD / 100
        # into XG, where nothing takes the third send: silent from the message on
        gone = await back("to-xg", {"message": "xg_on"}, "delay")
        assert peak(gone, (SECOND_BAR + 1) * QUANTUM, end) == 0
        assert (await reaches(empty), await reaches(empty, BAR)) == (
            {"reverb": "reverb", "chorus": "chorus", "delay": "delay"}, {"reverb": "xg_reverb", "chorus": "xg_chorus", "delay": "nothing"})
        # a reset stops the GS delay and clears it; the line still sung starts it again, its echo as late as at first
        again = await back("gs-reset", {"message": "gs_reset"}, "delay")
        assert peak(again, (SECOND_BAR + 1) * QUANTUM, SECOND_BAR * QUANTUM + RATE // 4) < HEARD / 100
        assert peak(again, end - RATE // 2, end) > HEARD


async def check_a_muted_vocal_track_sends_nothing_more_and_what_it_sent_rings_out():
    async with project() as empty:
        await song(empty)
        mix = sung_mix(reverb=127, delay=127)

        def muted(page, line, off):
            return [{"quanta": 200}, {"send": {"type": "mute", "origins": [off, VOCAL_A]}}, {"quanta": 300}]

        stopped = await plays(empty, "muted", mix, HELD, then=muted)
        assert peak(stopped, 200 * QUANTUM, 500 * QUANTUM) > HEARD
        # as a line that ends there: the same input up to it, and none after
        ended = await plays(empty, "ended", mix, HELD[:200 * QUANTUM], quanta=500)
        assert apart(stopped, ended, 0, 500) == 0


async def check_a_send_previewed_and_one_saved_are_heard_from_where_the_song_is_and_leave_the_tail():
    # The send moved in the Mix view and let go with nothing saved, and the same levels saved and taken away again, as
    # the instance that plays is told of each: the same sound, and what the effects hold goes on in both.
    async with project() as empty:
        await song(empty)
        performance = (await studio(empty))["playback"]["performance"]

        def moved(change):
            def steps(page, line, off):
                return [{"quanta": 100}, change(line, 2, 127), {"quanta": 100}, change(line, 3, 0), {"quanta": 100}]
            return steps

        def preview(line, generation, reverb):
            return {"send": {"type": "mix", "tracks": {}, "vocals": {str(VOCAL_A): {"reverb": reverb}} if reverb else {}}}

        def saved(line, generation, reverb):
            return {"send": {"type": "adopt", "generation": generation, "from": performance, "performance": performance,
                             "vocals": [{**line, "mix": sung_mix(reverb=reverb)}], "add": {}}}

        dry = await plays(empty, "unmoved", sung_mix(), HELD)
        previewed = await plays(empty, "previewed", sung_mix(), HELD, then=moved(preview))
        adopted = await plays(empty, "saved", sung_mix(), HELD, then=moved(saved))
        assert apart(previewed, dry, 0, 100) == 0 and apart(previewed, dry, 100, 200) > HEARD
        assert apart(previewed, dry, 200, 300) > HEARD  # no longer sent, and still ringing
        assert apart(previewed, adopted, 0, 300) == 0


async def check_the_tail_of_an_earlier_line_is_there_wherever_the_song_starts_and_in_the_ais_audio():
    """A render whose sound ends in bar 2, sent only to the delay, whose echoes come a second apart: bar 3 holds
    nothing but its echo. Play from bar 3, whose preparation goes through many slices, gives what Play from the
    beginning gives there, and so does the audio the AI is given and the WAV file; that audio says no line plays in it."""
    async with project() as empty:
        await install(empty)
        await start(empty, 3, bpm=120)
        await ask(empty, "create_track", track="Guide", instrument=73)
        await write(empty, "Guide", notes=[{"position": "2:1:0", "pitch": 60, "duration": "4n"}])
        await ask(empty, "set_effects", delay={"type": "delay1", "time": 115, "feedback": 40})
        _, values = await sung_line(empty, {"reverb": 0, "delay": 127})
        store = empty["store"]
        guide = store.state["tracks"]["Guide"]["id"]
        assert keep_mutes(empty["ws"], store, monotonic() + 60, store.state["revision"], [{"track": guide, "muted": True}]) is not None

        def from_tick(tick):
            return lambda page: [{"send": {"type": "mute", "origins": page.song["muted"]}}, page.prepare(1, tick, lines_of(page.song)),
                                 {"supply": True}, {"until": "ended", "limit": 3000}]

        _, _, whole = await scene(empty, "tail-whole", from_tick(0), vocals={"1": values})
        _, late, output = await scene(empty, "tail-from-bar-3", from_tick(2 * BAR), vocals={"1": values})
        first, frames = 2 * 2 * RATE, 2 * RATE  # bar 3's first frame, and a bar's
        began = reply(late, 1, "playing")["quantum"]
        assert began > 0  # its preparation took more than one slice
        third, started = whole[2 * first:2 * (first + frames)], output[2 * began * QUANTUM:2 * (began * QUANTUM + frames)]
        assert len(third) == len(started) == 2 * frames and peak(third, 0, frames) > HEARD
        assert max(abs(a - b) for a, b in zip(third, started)) < HEARD / 100

        said, audio = given(await tool(empty, "listen", {"bars": "3"}))
        assert (said["sung"], said["vocals"]) == ([], [{"track": "lead", "line": "rendered", "render": 1}])
        assert given(await tool(empty, "listen", {"bars": "2-3"}))[0]["sung"] == ["lead"]
        saved = await ask(empty, "export_wav", bars="3", tracks=["lead"])
        assert (saved["tracks"], saved["muted"], saved["excluded"], saved["sung"]) == (["lead"], ["Guide"], ["Guide"], [])
        assert Path(saved["path"]).read_bytes() == audio
        for heard in (pcm(audio), pcm(await download(empty, "song.wav"))[2 * first:2 * (first + frames)]):
            assert len(heard) == 2 * frames
            assert all(abs(h - round(max(-1.0, min(1.0, x)) * 32767)) <= 1 for h, x in zip(heard, third))
