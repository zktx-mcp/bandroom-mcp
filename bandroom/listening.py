"""The common audio output for listening and WAV files.

The common audio output is the song as the studio's own song processor plays it from the song's beginning
(``engine.common_audio``), with the saved vocal recordings. An explicit track list selects exactly those tracks for
one WAV file. Without a list the person's saved mutes apply, as at Play.
Each is made only when someone asks, from one read of the work and one run of the processor (``_made``):

- the song bars an AI asks for with the MCP tool ``listen``, given in that call's answer only (``Output``), with the
  work it was made from (``bandroom.works``: its id) and what it was made of, so an answer about another work is told
  apart. A vocal track switched on with no render is not sung there, and its line says so. Bandroom keeps no
  listening audio and no record of the outputs it gave: there is nothing to list or play again, and a passage is heard
  again by asking for it again. Bandroom knows only what it put in an answer: whether the AI's app received it, passed
  it on, and whether the AI heard it are not known here.
- one WAV file (``song_wav``). The studio downloads the whole mix through the browser. On request ``export_wav``
  saves the whole mix or specified bars and tracks in the project. Both wait for every included vocal to have a
  render (``core.vocals.unready``, as at Play). Neither makes a render or changes a mute.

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
from bandroom.core.inputs import track_names
from bandroom.core.layout import bars_text
from bandroom.core.state import ordered_tracks, track_names_by_id, work_locked
from bandroom.core.views import heard_bars
from bandroom.core.vocals import muted, not_ready, placed, unready, vocals
from bandroom.engine import RATE, TIMEOUT_S, common_audio, held, performance, render_samples, work_read
from bandroom.errors import require
from bandroom.export.smf import sending
from bandroom.workspace import Workspace

CHANNELS = 2
SAMPLE_BYTES = 2  # PCM, 16 bits
FULL_SCALE = 32767  # a sample of 1.0 (the engine's full scale), as a 16-bit sample

# What Bandroom can say of an output in every answer that carries one.
GIVEN = ("Bandroom put this audio in this answer to your app. Whether your app received it and passed it on, and whether "
         "you heard it, are not known to Bandroom: say only what you actually heard.")
# What a new project says of the audio an AI asks for (``bandroom-mcp init``).
NOTICE = ("When an AI asks to listen, Bandroom gives it the audio of the song bars or source WAV excerpt it asks for, and its app may pass that audio on "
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
        """Recheck the source even when the notification cache could not be read."""
        self.store.require_work(self.said["work"], file=self.said["file"])
        return answer()


async def _made(ws: Workspace, store: EventStore, bars: str | None, *, for_file: bool,
                tracks: list[str] | None = None) -> tuple[dict[str, Any], bytes]:
    """Play from the beginning, keeping the requested bars. Only listening may omit an unrendered vocal.

    One work read supplies the revision, mutes and render IDs. A failed read or a replaced render stops the
    output. Exclude tracks at the processor's output from frame zero, preserving all shared MIDI controls.
    The same origins determine which sounds are required and which saved vocals to read and mix.
    """
    deadline = monotonic() + TIMEOUT_S  # for the work's reads, as the studio's
    work = work_read(ws, store, deadline)
    assert store.work is not None
    file = store.work.file
    with store.expecting(work.work):  # every read of it of that one work, or WORK_REPLACED
        state = store.state_of(work.revision)
        heard = heard_bars(state, bars)
        roster = ordered_tracks(state)
        saved = muted(state, work)
        if tracks is None:
            off = saved
            excluded = []
        else:
            selected = set(track_names(state, tracks, code="BAD_ARGUMENT"))
            require(bool(selected), "BAD_ARGUMENT", "Choose at least one track.", where="tracks")
            excluded = [track["id"] for name, track in roster if name not in selected]
            off = excluded
        played = performance(ws, state)
        parts = vocals(state, sending(state), work)
        rows = [(part, part.current) for part in parts if part.current is not None and part.id not in off]
        data = render_samples(ws, store, deadline, [row["id"] for _, row in rows])
    if played.lacking:  # sounds whose soundfont cannot be played: whose notes need them is the synthesizer's to say
        needs = (await held(ws, state, played, deadline=deadline)).needs
        if (why := played.withheld(off, needs)) is not None:
            raise why
    if for_file and (waiting := unready(parts, off)):
        raise not_ready(waiting, locked=work_locked(state))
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
        "muted": [names[track] for track in saved],
        "vocals": [{"track": part.name, "line": part.line, **({"render": part.current["id"]} if part.current else {}),
                    **({"needs": list(part.needs)} if part.needs else {})} for part in parts],
        "sung": [part.name for part in parts if part.current and part.id in mixed],  # in the song's order, as the mix recorded them
    }
    if for_file:
        said["tracks"] = [name for name, track in roster if track["id"] not in off]
        said["excluded"] = [names[track] for track in excluded]
    return said, wav


async def common_output(ws: Workspace, store: EventStore, bars: str) -> Output:
    """The song bars ``bars`` an AI asks for (the tool ``listen``), for its answer only (``Output``)."""
    said, wav = await _made(ws, store, bars, for_file=False)
    return Output(store, said, wav)


async def song_wav(ws: Workspace, store: EventStore, *, bars: str | None = None,
                   tracks: list[str] | None = None) -> tuple[dict[str, Any], bytes]:
    """One WAV file and its details. Studio and an unscoped MCP export use the whole mix."""
    return await _made(ws, store, bars, for_file=True, tracks=tracks)


async def export_wav(ws: Workspace, store: EventStore, *, bars: str | None, tracks: list[str] | None) -> dict[str, Any]:
    """The requested mix (``song_wav``) put in the project at a WAV named after the work (``core.exports.install``): a
    file already there is replaced only when the person confirms it, asked once the file is made, so making it takes
    none of their time to answer; and only while the work it was made of is still in place. Its path, what it
    says of it, and what was left over after it was written (``warnings``)."""
    said, wav = await song_wav(ws, store, bars=bars, tracks=tracks)
    entry, left = await install(ws, store, ws.exports_dir / export_name(said["file"], "wav"), wav, said["revision"], monotonic() + CALL_SECONDS, work=said["work"], file=said["file"])
    return {"path": str(entry), **said, "warnings": left}
