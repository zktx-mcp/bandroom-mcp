"""The common audio output: the song as an AI listens to it, and the finished song's WAV file.

The common audio output is the song as the studio's own song processor plays it from the song's beginning
(``engine.common_audio``), with the sung lines the song plays and without what the person switched off, as at Play.
Each is made only when someone asks, from one read of the work and one run of the processor (``_made``):

- the song bars an AI asks for with the MCP tool ``listen``, given in that call's answer only (``Output``), with the
  work it was made from (``bandroom.works``: its id) and what it was made of, so an answer about another work is told
  apart. A vocal track switched on with no render is not sung there, and its line says so. Bandroom keeps no
  listening audio and no record of the outputs it gave: there is nothing to list or play again, and a passage is heard
  again by asking for it again. Bandroom knows only what it put in an answer: whether the AI's app received it, passed
  it on, and whether the AI heard it are not known here.
- the finished song (``song_wav``): the whole song as one WAV file, which the person downloads in the studio
  (``/api/song.wav``: the browser saves it where they choose) or an MCP call puts in the project (``export_wav``:
  a WAV named after the work, put in place as the MIDI file is, ``core.exports.install``). It is refused while a vocal track
  switched on has no render, naming each one (``core.vocals.unready``: the tracks the studio's Play waits for);
  nothing is rendered or switched off for it.

No call's time limit cuts either: the processor's run has a bound that grows with what it renders
(``engine.common_audio``), and the work's reads take the studio's (``engine.TIMEOUT_S``).
"""

from __future__ import annotations

import io
import sys
import wave
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any

from bandroom.core.events import EventStore
from bandroom.core.exports import CALL_SECONDS, export_name, install
from bandroom.core.layout import bars_text
from bandroom.core.state import track_names_by_id
from bandroom.core.views import heard_bars
from bandroom.core.vocals import muted, not_ready, placed, unready, vocals
from bandroom.engine import RATE, TIMEOUT_S, common_audio, held, performance, render_samples, work_read
from bandroom.export.smf import sending
from bandroom.workspace import Workspace

CHANNELS = 2
SAMPLE_BYTES = 2  # PCM, 16 bits
FULL_SCALE = 32767  # a sample of 1.0 (the engine's full scale), as a 16-bit sample

# What Bandroom can say of an output in every answer that carries one.
GIVEN = ("Bandroom put this audio in this answer to your app. Whether your app received it and passed it on, and whether "
         "you heard it, are not known to Bandroom: say only what you actually heard.")
# What a new project says of the audio an AI asks for (``bandroom-mcp init``).
NOTICE = ("When an AI asks to listen, Bandroom gives it the audio of the bars it asks for, and its app may pass that audio on "
          "to the model provider.")


def wav_bytes(samples: bytes, rate: int) -> bytes:
    """Interleaved stereo 32-bit float samples as a 16-bit PCM WAV file: each sample held within -1 to 1, times
    ``FULL_SCALE``, rounded to the nearest whole number (ties to even)."""
    floats = array("f")
    floats.frombytes(samples)
    pcm = array("h", (round(max(-1.0, min(1.0, x)) * FULL_SCALE) for x in floats))
    if sys.byteorder == "big":
        pcm.byteswap()  # WAV samples are little-endian
    out = io.BytesIO()
    with wave.open(out, mode="wb") as w:
        w.setnchannels(CHANNELS)
        w.setsampwidth(SAMPLE_BYTES)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


@dataclass(frozen=True)
class Output:
    """A common audio output made for one ``listen`` call from the song of the work ``store`` reads, and not yet
    given: what its answer says of it, and its WAV bytes. ``release`` gives it."""

    store: EventStore
    said: dict[str, Any]
    wav: bytes

    def release(self, answer: Callable[[], Any]) -> Any:
        """Give the output: make the answer with the audio (``answer``) only while the project folder still holds the
        project it was made in (``EventStore.project_here``: PROJECT_REPLACED otherwise), checked as the answer is made,
        on every path an answer can take (``mcp_tools.Calls.answer``), so no audio of one project is given for a folder
        that holds another now. Another work of the same project put in place meanwhile is told by the answer (its
        ``work``, and the news of the replacement). Nothing of it is kept."""
        self.store.project_here()
        return answer()


async def _made(ws: Workspace, store: EventStore, bars: str | None) -> tuple[dict[str, Any], bytes]:
    """The common audio output over the song bars ``bars`` ("9" or "9-12"; None: the whole song, the finished song's)
    of the song of the work ``store`` reads: from the first bar's start to the last bar's end on the song's time map, as
    the studio's song processor plays the song from its beginning. What it says of it, and its WAV bytes.

    It is the song as the person hears it at Play: with the render each vocal track keeps (``core.vocals``: whatever
    changed since it was made; none is made here), mixed in the song processor with that track's mix, and without the
    tracks the person switched off, instrument and vocal (a vocal track switched off gives nothing, so its samples are
    not read). Both are of one read of the work (``engine.work_read``) and of the state of that work at the revision it
    was read at; a work that cannot be read refuses the output, so a mute not known is never taken as none. The samples
    of each render it plays are read after, by the render's id: one another render of its track took the place of
    meanwhile refuses the output (NO_SUCH_RENDER), never mixed as another's. What it says of them is what was applied:
    the work, the tracks switched off, every vocal track's line as the song has it with the render it plays and what it
    needs, and apart from those, the vocal tracks whose render itself played in these frames (``sung``, as the
    processor's own mix recorded it: not switched off, a gain above zero, samples there that are not silent; what the
    song's effects still sound of a line that ended before them names no track). That says what the output was given,
    not what anyone hears of it. A track not switched off with notes that need a sound whose soundfont cannot be
    played refuses the output, naming it (``Performance.withheld``); switched off, it needs nothing. So does such a
    sound while the engine has not told whose notes need it, unless every instrument track is off. The whole song is
    also refused while a vocal track switched on has no render (``core.vocals.not_ready``), as Play waits for it; the
    bars an AI asks for leave such a track out, and say its line."""
    deadline = monotonic() + TIMEOUT_S  # for the work's reads, as the studio's
    work = work_read(ws, store, deadline)
    assert store.work is not None
    file = store.work.file
    with store.expecting(work.work):  # every read of it of that one work, or WORK_REPLACED
        state = store.state_of(work.revision)
        heard = heard_bars(state, bars)
        played = performance(ws, state)
        parts = vocals(state, sending(state), work)
        off = muted(state, work)
        rows = [(part, part.current) for part in parts if part.current is not None and part.id not in off]
        data = render_samples(ws, store, deadline, [row["id"] for _, row in rows])
    if played.lacking:  # sounds whose soundfont cannot be played: whose notes need them is the synthesizer's to say
        needs = (await held(ws, state, played, deadline=deadline)).needs
        if (why := played.withheld(off, needs)) is not None:
            raise why
    if bars is None and (waiting := unready(parts, off)):
        raise not_ready(waiting)
    sung = [({**{key: at[key] for key in ("id", "sha256", "seconds", "rate", "samples")}, "track": part.id, "mix": part.mix},
             data[row["id"]][1]) for part, row in rows for at in [placed(row)]]
    frames, samples, mixed = await common_audio(ws, played, heard["start"], heard["end"], sung=sung, mute={"origins": off})
    wav = wav_bytes(samples, RATE)
    names = track_names_by_id(state)
    said = {
        "work": work.work, "file": file,
        "revision": played.revision,
        "bars": bars_text(heard["from_bar"], heard["to_bar"]),
        "seconds": [round(heard["start"], 3), round(heard["end"], 3)],
        "frames": frames,
        "rate": RATE,
        "channels": CHANNELS,
        "format": "audio/wav, 16-bit PCM",
        "bytes": len(wav),
        "performance": played.id,
        "muted": [names[track] for track in off],  # every track switched off, instrument and vocal, in track order
        "vocals": [{"track": part.name, "line": part.line, **({"render": part.current["id"]} if part.current else {}),
                    **({"needs": list(part.needs)} if part.needs else {})} for part in parts],
        "sung": [part.name for part in parts if part.current and part.id in mixed],  # in the song's order, as the mix recorded them
    }
    return said, wav


async def common_output(ws: Workspace, store: EventStore, bars: str) -> Output:
    """The song bars ``bars`` an AI asks for (the tool ``listen``), for its answer only (``Output``)."""
    said, wav = await _made(ws, store, bars)
    return Output(store, said, wav)


async def song_wav(ws: Workspace, store: EventStore) -> tuple[dict[str, Any], bytes]:
    """The finished song: the whole song's WAV file and what it says of it (``_made``), the same bytes for the studio's
    download and for ``export_wav``."""
    return await _made(ws, store, None)


async def export_wav(ws: Workspace, store: EventStore) -> dict[str, Any]:
    """The finished song's WAV file (``song_wav``) put in the project at a WAV named after the work (``core.exports.install``): a
    file already there is replaced only when the person confirms it, asked once the file is made, so making it takes
    none of their time to answer; and only while the work it was made of is still the active one. Its path, what it
    says of it, and what was left over after it was written (``warnings``)."""
    said, wav = await song_wav(ws, store)
    entry, left = await install(ws, store, ws.exports_dir / export_name(said["file"], "wav"), wav, said["revision"], monotonic() + CALL_SECONDS, work=said["work"], file=said["file"])
    return {"path": str(entry), **said, "warnings": left}
