"""Letting an AI listen: the person's listening permission for this project, and the common audio output an AI is
given.

The common audio output is the song as the studio's own song processor plays it from the song's beginning
(``engine.common_audio``), with the sung lines the song plays and without what the person switched off, as at Play,
cut to the song bars an AI asks for. An AI asks with the MCP tool ``listen``, and the audio goes in that call's answer
only, with the work it was made from (``bandroom.works``: its id) and what it was made of, so an answer about another
work is told apart. Bandroom keeps no listening audio and no record of the outputs it gave: there is nothing to list or
play again, and a passage is heard again by asking for it again. Bandroom knows only what it put in an answer: whether
the AI's app received it, passed it on, and whether the AI heard it are not known here.

```
.bandroom/listening/
  permission.json      the person's listening permission: {"allowed": true or false, "project": [device, inode]}
```

The permission belongs to the project, not to a work: the project is its ``.bandroom`` folder (``Workspace.project``),
which stays the same while works are backed up, restored or replaced. The listening file is read and written only
through ``_path``, for that project: in the folder that holds that very project now, at that very path, never through
a link to another place. A folder that holds another project now (projects moved or swapped while one was open) is
refused (PROJECT_REPLACED), so the permission of one project is never taken for another.

What is there is what reading it finds, by one rule (``_observed``): only a read that finds no file or folder by that
name says that none is there. One that cannot be made (no access, a failing disk) is LISTENING_FAILED, and is never
taken as absent, empty or off.

Only the person changes the permission: in the studio, for the project the page shows, and by making a new project,
which starts with it on (``bandroom init``, which says so); no tool does. A change the folder does not take is
LISTENING_FAILED (``_storing``). It holds for the project it was given in, so a copy of the folder, or a new project
made where an old one was, does not inherit it, and restoring a work does not change it. What is known of it is what
was read (``_saved_permission``): on, off (also when never given, or given in another project), or that it cannot be
read, which is said as such and never as off. An output's answer is made only when the permission is read to be on at
that moment, inside the project's gate, which the person's change takes too (``workspace.gate``), so a permission
withdrawn before that gives no audio.
"""

from __future__ import annotations

import io
import sys
import wave
from array import array
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from bandroom import host
from bandroom.core.events import EventStore
from bandroom.core.layout import bars_text
from bandroom.core.state import track_names_by_id
from bandroom.core.views import heard_bars
from bandroom.core.vocals import muted, placed, vocals
from bandroom.engine import RATE, common_audio, performance, render_samples, work_read
from bandroom.export.smf import sending
from bandroom.errors import BandroomError
from bandroom.workspace import BANDROOM_DIR, Workspace, gate, read_json, resolved, write_json

CHANNELS = 2
SAMPLE_BYTES = 2  # PCM, 16 bits
FULL_SCALE = 32767  # a sample of 1.0 (the engine's full scale), as a 16-bit sample
PERMISSION = "permission.json"
NONE = object()  # what ``_observed`` gives for a file that is not there

# What Bandroom can say of an output in every answer that carries one.
GIVEN = ("Bandroom put this audio in this answer to your app. Whether your app received it and passed it on, and whether "
         "you heard it, are not known to Bandroom: say only what you actually heard.")
# What a new project says of the permission it starts with (``bandroom init``).
STARTS_ON = ("AI listening is on in this new project: when an AI asks to listen, Bandroom gives it the audio of the bars it asks "
             "for, and its app may pass that audio on to the model provider. Turn it off in the studio's AI listening window.")


def _project(ws: Workspace, store: EventStore | None) -> list[int]:
    """The project: its ``.bandroom`` folder, by device and inode, as ``ws`` was found with it, which must be the one
    this folder holds now (``workspace.project_here``: PROJECT_REPLACED when it is not): nothing is read or decided
    for another project's folder. A folder that cannot be looked up is not taken as either: LISTENING_FAILED."""
    try:
        if store is not None:
            store.project_here()
        else:
            from bandroom.workspace import project_here

            project_here(ws)
    except OSError as exc:
        raise BandroomError(
            "LISTENING_FAILED", "This folder's project cannot be looked up", where="listening",
            hint="Nothing was read or given. Tell the person what the message says; ask again once the project folder can be read.",
        ) from exc
    assert ws.project is not None
    return [int(ws.project[0]), int(ws.project[1])]


def _path(ws: Workspace, store: EventStore | None, *parts: str) -> PurePosixPath:
    """The listening folder or file (``.bandroom/listening/<parts>``) of the project ``ws`` is (``_project``), at that
    very path in the project folder: it is read and written only here. A link on the way (the ``.bandroom`` or
    listening folder, the file itself) would send a read or a change somewhere else, outside the project or onto
    another of its files; it is refused (LISTENING_LINKED) and left as it is. A path that cannot be looked up (no search
    permission in a folder on the way, a failing disk) is not taken as either: LISTENING_FAILED, as every read and
    write of it would be."""
    _project(ws, store)
    name = f".bandroom/listening/{'/'.join(parts)}"
    try:
        here = PurePosixPath(resolved(ws.root)).joinpath(BANDROOM_DIR, "listening", *parts)
        found = resolved(here)
    except OSError as exc:
        raise BandroomError(
            "LISTENING_FAILED", f"{name} cannot be looked up: {exc.strerror or exc}", where="listening",
            hint="Bandroom read and changed nothing for it. Tell the person what the message says; this works again once the "
                 "project folder can be read (its permissions, its disk).",
        ) from exc
    if found != str(here):
        raise BandroomError(
            "LISTENING_LINKED", f"{name} is linked to another place", where="listening",
            hint="Something under .bandroom/listening was replaced by a link outside Bandroom, which leaves it as it is and reads or "
                 "changes nothing through it. Tell the person: AI listening works again once it is the folder or file itself.",
        )
    return here


def _observed(ws: Workspace, store: EventStore | None, what: str, read: Callable[[PurePosixPath], Any], *parts: str) -> Any:
    """What the listening file ``parts`` holds, as ``read`` reads it at its path (``_path``): the one rule for what is
    there. ``NONE`` only when the read itself finds nothing by that name. A read that cannot be made is not taken as
    absent or empty: LISTENING_FAILED, saying what (``what``) and why. Whether what was read is what Bandroom kept is
    the caller's to judge."""
    path = _path(ws, store, *parts)
    try:
        return read(path)
    except FileNotFoundError:
        return NONE
    except OSError as exc:
        raise BandroomError(
            "LISTENING_FAILED", f"{what} cannot be read: {exc.strerror or exc}", where="listening",
            hint="Bandroom changed nothing for it. Tell the person what the message says; this works again once the project "
                 "folder can be read (its permissions, its disk).",
        ) from exc


def _saved_permission(ws: Workspace, store: EventStore | None) -> bool:
    """The permission as it is kept for this project: true or false as read; false also when none was ever given here,
    or the one kept was given in another project (a copied folder, an earlier project in this folder). A permission
    that cannot be read, or is not of the shape Bandroom keeps (``allowed`` true or false, ``project`` a device and an
    inode), is not taken as either: LISTENING_FAILED (or the refusal of ``_path``) says so."""
    try:
        kept = _observed(ws, store, "The listening permission kept in this project", read_json, PERMISSION)
    except ValueError as exc:
        raise _unreadable() from exc
    if kept is NONE:
        return False
    project = kept.get("project") if isinstance(kept, dict) else None
    if not (isinstance(kept, dict) and isinstance(kept.get("allowed"), bool) and isinstance(project, list) and len(project) == 2
            and all(type(n) is int for n in project)):
        raise _unreadable()
    return kept["allowed"] and project == _project(ws, store)


def _unreadable() -> BandroomError:
    return BandroomError(
        "LISTENING_FAILED", "The listening permission kept in this project cannot be read", where="listening",
        hint="Nothing was given. Tell the person: choosing On or Off in the studio's AI listening window keeps it anew.",
    )


def not_allowed() -> BandroomError:
    return BandroomError(
        "LISTENING_NOT_ALLOWED", "The person has not let an AI listen in this project", where="listening",
        hint="Ask the person whether they want to let you listen: they can turn on AI listening in the studio. Do not ask again if they decline.",
    )


def _require_allowed(ws: Workspace, store: EventStore) -> None:
    if not _saved_permission(ws, store):
        raise not_allowed()


@contextmanager
def _storing(what: str, hint: str) -> Iterator[None]:
    """The one rule for a listening step the folder does not take (making a folder, taking its gate, writing a file):
    LISTENING_FAILED, saying what was not done and why, never an unexpected failure. What happens to what was already
    done is the caller's (``hint``)."""
    try:
        yield
    except OSError as exc:
        raise BandroomError("LISTENING_FAILED", f"{what}: {exc.strerror or exc}", where="listening", hint=hint) from exc


def _keep(ws: Workspace, store: EventStore | None, value: bool) -> dict[str, Any]:
    """The permission ``value`` kept for the project, inside its gate, read back."""
    project = _project(ws, store)
    with _storing("AI listening could not be changed", "AI listening was not changed. Tell the person what the message says; "
                  "they can choose again once the project folder can be written."):
        with gate(ws):
            host.make_dir(_path(ws, store), parents=True)
            write_json(_path(ws, store, PERMISSION), {"allowed": value, "project": project})
            return {"allowed": _saved_permission(ws, store)}


def set_allowed(ws: Workspace, store: EventStore, value: Any, shown: Any) -> dict[str, Any]:
    """The person lets an AI listen in the project ``store`` reads, or stops it (the studio's only, as the person),
    for the project the page shows (``shown``, the project and work the page's song came with): a page showing another
    project or work changes nothing (PROJECT_REPLACED, WORK_REPLACED). Takes effect for every answer not yet made,
    inside the gate every answer with audio takes. The answer is the permission as read back once it is kept, and
    nothing else; one that cannot be read back is an error, not a setting, and one that cannot be kept (``_storing``)
    changes nothing."""
    if not isinstance(value, bool):
        raise BandroomError("BAD_ARGUMENT", "allowed must be true or false", where="allowed")
    _project(ws, store)
    store.shown_here(shown, hint="AI listening was not changed. Reload the studio page, check the song it shows, and choose there.")
    return _keep(ws, store, value)


def start_allowed(ws: Workspace) -> dict[str, Any]:
    """A new project's permission, on (``bandroom init``, as the person makes it: ``STARTS_ON`` says so). Kept as
    ``set_allowed`` keeps it."""
    return _keep(ws, None, True)


def status(ws: Workspace, store: EventStore) -> dict[str, Any]:
    """What the studio's status check names: the permission as read, or null when it cannot be, with ``why``. The
    status names the project it belongs to."""
    try:
        return {"allowed": _saved_permission(ws, store)}
    except BandroomError as exc:
        return {"allowed": None, "why": exc.message}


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
    """A common audio output made for one call from the song of the work ``store`` reads, and not yet given: what its
    answer says of it, and its WAV bytes. ``release`` gives it."""

    ws: Workspace
    store: EventStore
    said: dict[str, Any]
    wav: bytes

    def release(self, answer: Callable[[], Any]) -> Any:
        """Give the output: inside the project's gate, which the person's permission change takes too, read the
        permission of the project it was made from, and only while it is on make the answer with the audio
        (``answer``). Nothing of it is kept."""
        ws, store = self.ws, self.store
        with _storing("The common audio output could not be given", "Nothing was given. Ask again once the project folder can be read."):
            with gate(ws):
                _require_allowed(ws, store)
                return answer()


async def common_output(ws: Workspace, store: EventStore, bars: str, deadline: float) -> Output:
    """The common audio output over the song bars ``bars`` ("9" or "9-12") of the song of the work ``store`` reads: from
    the first bar's start to the last bar's end on the song's time map, as the studio's song processor plays the song
    from its beginning, made before ``deadline`` (the call's: ``exports.call_deadline``). Refused before anything is
    made without the person's permission for that project.

    It is the song as the person hears it at Play: with the render each lyrics part plays now (``core.vocals``: of the
    part as it is now, none for a part not rendered as it is now: a stale render is never played, and none is made
    here), mixed in the song processor with that part's mix, and without the tracks and lyrics parts the person
    switched off (a part switched off gives nothing, so its samples are not read). Both are of one read of the work
    (``engine.work_read``) and of the state of that work at the revision it was read at; a work that cannot be read
    refuses the output, so a mute not known is never taken as none. The samples of each render it plays are read after,
    by the render's id: one another render of its part took the place of meanwhile refuses the output
    (NO_SUCH_RENDER), never mixed as another's. What it says of them is what was applied: the work,
    the mutes by kind, every part's line as the song has it with the render it plays and what it needs, and apart from
    those, the parts whose render added something to these frames (``sung``, as the processor's own mix recorded it:
    not switched off, a gain above zero, samples there that are not silent). That says what the output was given, not
    what anyone hears of it. A track not switched off whose sound's soundfont cannot be played refuses the output,
    naming it (``Performance.withheld``); switched off, it needs nothing."""
    _require_allowed(ws, store)
    work = work_read(ws, store, deadline)
    with store.expecting(work.work):  # every read of it of that one work, or WORK_REPLACED
        state = store.state_of(work.revision)
        heard = heard_bars(state, bars)
        played = performance(ws, state)
        parts = vocals(state, sending(state), work)
        tracks, lyrics = muted(state, work)
        if (why := played.withheld(tracks)) is not None:  # a track switched on whose soundfont cannot be played
            raise why
        rows = [(part, part.current) for part in parts if part.current is not None and part.name not in lyrics]
        data = render_samples(ws, store, deadline, [row["id"] for _, row in rows])
    sung = [({**{key: at[key] for key in ("id", "sha256", "seconds", "rate", "samples")}, "lyrics": part.name, "volume": part.mix["volume"],
              "pan": part.mix["pan"]}, data[row["id"]][1]) for part, row in rows for at in [placed(row)]]
    frames, samples, mixed = await common_audio(ws, played, heard["start"], heard["end"], deadline, sung=sung, mute={"origins": tracks, "lyrics": lyrics})
    wav = wav_bytes(samples, RATE)
    names = track_names_by_id(state)
    said = {
        "work": work.work,
        "revision": played.revision,
        "bars": bars_text(heard["from_bar"], heard["to_bar"]),
        "seconds": [round(heard["start"], 3), round(heard["end"], 3)],
        "frames": frames,
        "rate": RATE,
        "channels": CHANNELS,
        "format": "audio/wav, 16-bit PCM",
        "bytes": len(wav),
        "performance": played.id,
        "muted": {"tracks": [names[track] for track in tracks], "lyrics": lyrics},
        "vocals": [{"lyrics": part.name, "line": part.line, **({"render": part.current["id"]} if part.current else {}),
                    **({"needs": list(part.needs)} if part.needs else {})} for part in parts],
        "sung": [part.name for part in parts if part.current and part.name in mixed],  # in the song's order, as the mix recorded them
    }
    return Output(ws, store, said, wav)
