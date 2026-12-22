"""Letting an AI listen: the person's listening permission for this project, and the common audio outputs Bandroom
releases for an AI.

The common audio output is the song as the studio's own song processor plays it from the song's beginning
(``engine.common_audio``), with the sung lines the song plays and without what the person switched off, as at Play,
cut to the song bars an AI asks for. An AI asks with the MCP tool ``listen``; each output is
released by putting its record in the project, and the call's answer carries its audio. Its output number (``output_id``)
names it within the project for good, and its record names its bytes by SHA-256, so the person can play the very same
bytes in the studio. Bandroom knows only what it released and put in an answer: whether the AI's app received it, passed
it on, and whether the AI heard it are not known here.

```
.bandroom/listening/
  permission.json      the person's listening permission: {"allowed": true or false, "project": [device, inode]}
  last_output.json     the last output number used: {"output_id": N}; a number is never used twice
  outputs/NNNNNN.json  one released output: its output id, revision, bars, seconds, SHA-256, ...
  audio/<sha256>.wav   the bytes of the outputs that name that SHA-256
```

The project is the event log the caller has open (``EventStore.log_file``): the one its song is read from. Every
listening file is read and written only through ``_path``, for that project: in the folder that holds that very log
now, at that very path, never through a link to another place. A folder that holds another log now (projects moved or
swapped while the log was open) is refused, so neither a permission nor an output of one project is taken for another.

What is there is what reading it finds, by one rule (``_observed``): only a read that finds no file or folder by that
name says that none is there. One that cannot be made (no access, a failing disk) is LISTENING_FAILED, and is never
taken as absent, empty or off.

Only the person changes the permission, in the studio, for the project the page shows; no tool does. A change the
folder does not take, like any other listening write, is LISTENING_FAILED (``_storing``). It holds for the project it was given in, so a
copy of the folder, or a new project made where an old one was, does not inherit it. What is known of it is what was
read (``_saved_permission``): on, off (also when never given, or given in another project), or that it cannot be read,
which is said as such and never as off. An output is released only when its answer is made and the permission is read
to be on at that moment: both happen under the lock the person's change takes too (``folder_lock``), so a permission
withdrawn before that releases no output. The outputs already released stay in the project.

What no longer holds what Bandroom kept, or is gone, is an error for whatever needs it (OUTPUT_CHANGED), and is left as
it is: Bandroom neither repairs it nor puts something else in its place. Which record is an output's is read by one rule
(``_record``), what the audio folder holds for a SHA-256 by another (``_kept_audio``), the next output number by a third
(``_next_id``).
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import sys
import wave
from array import array
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bandroom.core.events import EventStore, utc_now
from bandroom.core.layout import bars_text
from bandroom.core.state import track_names_by_id
from bandroom.core.views import heard_bars
from bandroom.core.vocals import muted, vocals
from bandroom.engine import RATE, common_audio, performance, render_samples, work_read
from bandroom.export.smf import sending
from bandroom.errors import BandroomError
from bandroom.jsonutil import decimal_whole, is_whole, json_text
from bandroom.workspace import Workspace, drop, folder_lock, put_new, read_json, staged_bytes, write_json

CHANNELS = 2
SAMPLE_BYTES = 2  # PCM, 16 bits
FULL_SCALE = 32767  # a sample of 1.0 (the engine's full scale), as a 16-bit sample
SHA256 = re.compile(r"[0-9a-f]{64}")
PERMISSION, LAST, OUTPUTS, AUDIO = "permission.json", "last_output.json", "outputs", "audio"
NONE = object()  # what ``_observed`` gives for a file or folder that is not there

# What Bandroom can say of an output in every answer that carries one.
GIVEN = ("Bandroom put this audio in this answer to your app. Whether your app received it and passed it on, and whether "
         "you heard it, are not known to Bandroom: say only what you actually heard.")


def _project(ws: Workspace, store: EventStore) -> list[int]:
    """The project: the event log ``store`` has open, by device and inode, which must be the log this folder holds now
    (``EventStore.project_at``, PROJECT_REPLACED when it is not): nothing is read or decided for another project's
    folder. A log that cannot be looked up is not taken as either: LISTENING_FAILED."""
    try:
        return store.project_at(ws.db_path, where="listening")
    except OSError as exc:
        raise BandroomError(
            "LISTENING_FAILED", "This folder's event log cannot be looked up", where="listening",
            hint="Nothing was read or released. Tell the person what the message says; ask again once the project folder can be read.",
        ) from exc


def _path(ws: Workspace, store: EventStore, *parts: str) -> Path:
    """A listening file or folder (``.bandroom/listening/<parts>``) of the project ``store`` has open (``_project``), at
    that very path in the project folder: every listening file is read and written only here. A link on the way (the
    ``.bandroom`` or listening folder, a subfolder, the file itself) would send a read or a change somewhere else,
    outside the project or onto another of its files; it is refused (LISTENING_LINKED) and left as it is."""
    _project(ws, store)
    here = ws.root.resolve().joinpath(ws.dot.name, "listening", *parts)
    if here.resolve() != here:
        raise BandroomError(
            "LISTENING_LINKED", f".bandroom/listening/{'/'.join(parts)} is linked to another place", where="listening",
            hint="Something under .bandroom/listening was replaced by a link outside Bandroom, which leaves it as it is and reads or "
                 "changes nothing through it. Tell the person: AI listening works again once it is the folder or file itself.",
        )
    return here


def listening_folder(ws: Workspace, store: EventStore) -> Path:
    return _path(ws, store)


def _observed(ws: Workspace, store: EventStore, what: str, read: Callable[[Path], Any], *parts: str) -> Any:
    """What the listening file or folder ``parts`` holds, as ``read`` reads it at its path (``_path``): the one rule for
    what is there. ``NONE`` only when the read itself finds nothing by that name. A read that cannot be made is not
    taken as absent or empty: LISTENING_FAILED, saying what (``what``) and why. Whether what was read is what Bandroom
    kept is the caller's to judge."""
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


def _saved_permission(ws: Workspace, store: EventStore) -> bool:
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
        hint="Nothing was released. Tell the person: choosing On or Off in the studio's AI listening window keeps it anew.",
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
    """The one rule for a listening change that the folder does not take (making a folder, taking its lock, writing a
    file): LISTENING_FAILED, saying what was not done and why, never an unexpected failure. What happens to what was
    already done is the caller's (``hint``)."""
    try:
        yield
    except OSError as exc:
        raise BandroomError("LISTENING_FAILED", f"{what}: {exc.strerror or exc}", where="listening", hint=hint) from exc


def set_allowed(ws: Workspace, store: EventStore, value: Any, shown: Any) -> dict[str, Any]:
    """The person lets an AI listen in the project ``store`` has open, or stops it (the studio's only, as the person),
    for the project the page shows (``shown``, the project the page's song came with): a page showing another project
    changes nothing (PROJECT_REPLACED). Takes effect for every output not yet released, under the lock every release
    takes. The answer is the permission as read back once it is kept, and nothing else; one that cannot be read back is
    an error, not a setting, and one that cannot be kept (``_storing``) changes nothing."""
    if not isinstance(value, bool):
        raise BandroomError("BAD_ARGUMENT", "allowed must be true or false", where="allowed")
    project = _project(ws, store)
    store.shown_here(shown, hint="AI listening was not changed. Reload the studio page, check the song it shows, and choose there.")
    with _storing("AI listening could not be changed", "AI listening was not changed. Tell the person what the message says; "
                  "they can choose again once the project folder can be written."):
        folder = _path(ws, store)
        folder.mkdir(parents=True, exist_ok=True)
        with folder_lock(folder):
            write_json(_path(ws, store, PERMISSION), {"allowed": value, "project": project})
            return {"allowed": _saved_permission(ws, store)}


def _ids(ws: Workspace, store: EventStore) -> list[int]:
    """The numbers of the output records the outputs folder lists (``_id_of``): none only when there is no such
    folder. A name no release gives is no output's, and is left as it is."""
    names = _observed(ws, store, "The folder of released outputs (.bandroom/listening/outputs)", os.listdir, OUTPUTS)
    if names is NONE:
        return []
    return sorted(number for name in names if (number := _id_of(name)) is not None)


def _entry_name(output_id: int) -> str:
    """The name a release gives an output's record (``Output.release``)."""
    return f"{output_id:06d}.json"


def _id_of(name: str) -> int | None:
    """The output number whose record a release names ``name`` (``_entry_name``), or None: only that very name, never
    another way of writing the number (``1.json``, other digits, more zeros). Output numbers start at 1."""
    number = decimal_whole(name.removesuffix(".json")) if name.endswith(".json") else None
    return number if number is not None and number >= 1 and _entry_name(number) == name else None


def _changed(what: str) -> BandroomError:
    """OUTPUT_CHANGED: what an output was kept as no longer holds what its release kept, or is gone."""
    return BandroomError(
        "OUTPUT_CHANGED", what, where="listening",
        hint="A file under .bandroom/listening no longer holds what Bandroom kept there, or is gone, and Bandroom leaves it as it "
             "is. Tell the person: putting the file back as it was lets this work again.",
    )


def _record(ws: Workspace, store: EventStore, output_id: int) -> dict[str, Any]:
    """Output ``output_id``'s record, as its release kept it: NO_SUCH_OUTPUT when there is none by that number,
    OUTPUT_CHANGED when the one there is not that output's, and LISTENING_FAILED when it cannot be read."""
    try:
        entry = _observed(ws, store, f"The record of output {output_id}", read_json, OUTPUTS, _entry_name(output_id))
    except ValueError as exc:
        raise _changed(f"The record of output {output_id} is not the one Bandroom kept: it is not JSON") from exc
    if entry is NONE:
        raise BandroomError("NO_SUCH_OUTPUT", f"No record of output {output_id} is in this project", where="output_id")
    if not isinstance(entry, dict) or not is_whole(entry.get("output_id")) or entry["output_id"] != output_id:
        raise _changed(f"The record of output {output_id} is not the one Bandroom kept")
    return entry


def listening(ws: Workspace, store: EventStore) -> dict[str, Any]:
    """Every output released in this project, newest first: what the studio lists. A record that cannot be read is
    listed by its number with why, and the others stay playable; outputs that cannot be listed are an error, not none."""
    rows = []
    for output_id in reversed(_ids(ws, store)):
        try:
            rows.append(_record(ws, store, output_id))
        except BandroomError as exc:
            rows.append({"output_id": output_id, "error": f"Output {output_id} cannot be played: {exc.message}."})
    return {"outputs": rows}


def status(ws: Workspace, store: EventStore) -> dict[str, Any]:
    """What the studio's status check names: the permission as read (null when it cannot be, with ``why``) and the
    newest output's number (null before the first, or when the outputs cannot be listed: the list says which). The
    status names the project both belong to."""
    try:
        permission: dict[str, Any] = {"allowed": _saved_permission(ws, store)}
    except BandroomError as exc:
        permission = {"allowed": None, "why": exc.message}
    try:
        ids = _ids(ws, store)
    except BandroomError:
        ids = []
    return {**permission, "latest": ids[-1] if ids else None}


def _next_id(ws: Workspace, store: EventStore) -> int:
    """The next output number, one past the last used (``last_output.json``), so no number names two outputs even when
    a record has been moved away. A missing last number while outputs are kept, or one that is not what Bandroom kept or
    is behind a kept record, is OUTPUT_CHANGED: it is not guessed again from what is left."""
    ids = _ids(ws, store)
    what = "The record of the last output number (last_output.json)"
    try:
        kept = _observed(ws, store, what, read_json, LAST)
    except ValueError as exc:
        raise _changed(f"{what} is not the one Bandroom kept") from exc
    if kept is NONE:
        audio = _observed(ws, store, "The folder of kept audio (.bandroom/listening/audio)", os.listdir, AUDIO)
        if ids or (audio is not NONE and audio):
            raise _changed(f"{what} is no longer in the project")
        return 1
    last = kept.get("output_id") if isinstance(kept, dict) else None
    if not isinstance(last, int) or isinstance(last, bool) or last < 0 or (ids and ids[-1] > last):
        raise _changed(f"{what} is not the one Bandroom kept")
    return last + 1


def _kept_audio(ws: Workspace, store: EventStore, sha256: Any) -> bytes | None:
    """What the audio folder holds for a SHA-256 (``audio/<sha256>.wav``): those very bytes, or None when no file is
    there by that name. A value that is not a SHA-256 (it names no file of this folder) or a file holding other bytes is
    OUTPUT_CHANGED, and one that cannot be read LISTENING_FAILED; nothing is written or removed for it."""
    if not (isinstance(sha256, str) and SHA256.fullmatch(sha256)):
        raise _changed(f"The audio named {sha256!r} is not one Bandroom keeps: that is not a SHA-256")
    name = f"{sha256}.wav"
    data = _observed(ws, store, f"The kept audio {name}", Path.read_bytes, AUDIO, name)
    if data is NONE:
        return None
    if hashlib.sha256(data).hexdigest() != sha256:
        raise _changed(f"The kept audio {name} no longer holds the bytes it was kept with")
    return data


def output_audio(ws: Workspace, store: EventStore, output_id: Any) -> tuple[dict[str, Any], bytes]:
    """A released output as it was released, by its number as the studio's page asks for it (text: ``decimal_whole``):
    its record (``_record``) and its WAV bytes, the ones its SHA-256 names (``_kept_audio``)."""
    number = decimal_whole(output_id) if isinstance(output_id, str) else None
    if number is None or number < 1:
        raise BandroomError("NO_SUCH_OUTPUT", f"No record of output {output_id!r} is in this project", where="output_id")
    entry = _record(ws, store, number)
    data = _kept_audio(ws, store, entry.get("sha256"))
    if data is None:
        raise _changed(f"The audio of output {number} ({entry['sha256']}.wav) is no longer in the project")
    return entry, data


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
    """A common audio output made for one call from the song of the log ``store`` has open, and not yet released: what
    its answer and its record say of it, and its WAV bytes. ``release`` releases it."""

    ws: Workspace
    store: EventStore
    said: dict[str, Any]
    wav: bytes

    def release(self, answer: Callable[[int], Any]) -> Any:
        """Release the output: under the lock the person's permission change takes, read the permission of the project
        it was made from, take the next output number and make the answer with it (``answer``), then keep that number
        as used, the bytes and the record, in that order. A number is kept as used once an answer was made with it,
        whether or not the output is then released, and is never used again; an answer that could not be made shows
        none. The bytes are kept once: those already kept for its SHA-256 serve it, and a file there that holds others
        refuses it (``_kept_audio``). Putting the record in place is the release; an output refused or not kept leaves
        no record and gives no answer with audio."""
        ws, store = self.ws, self.store
        with _storing("The common audio output could not be kept in the project",
                      "Nothing was released. Check that the project folder can be written, then ask again."):
            folder = _path(ws, store)
            for made in (_path(ws, store, OUTPUTS), _path(ws, store, AUDIO)):
                made.mkdir(parents=True, exist_ok=True)
            with folder_lock(folder):
                _require_allowed(ws, store)
                output_id = _next_id(ws, store)
                made_answer = answer(output_id)
                created: Path | None = None
                try:
                    write_json(_path(ws, store, LAST), {"output_id": output_id})
                    if _kept_audio(ws, store, self.said["sha256"]) is None:
                        created = _put(_path(ws, store, AUDIO), f"{self.said['sha256']}.wav", self.wav)
                    entry = {"output_id": output_id, **self.said, "released_at": utc_now()}
                    _put(_path(ws, store, OUTPUTS), _entry_name(output_id), json_text(entry, indent=2, ensure_ascii=False, end="\n").encode("utf-8"))
                except OSError:
                    if created is not None:
                        drop(created)  # new, and named by no record
                    raise
                return made_answer


def _put(folder: Path, name: str, data: bytes) -> Path:
    """``data`` as a new file ``name`` in ``folder``, put in place whole, never over another (``put_new``): a link not
    made raises its own error."""
    put_new(staged_bytes(folder, name, data), folder / name)
    return folder / name


def common_output(ws: Workspace, store: EventStore, bars: str, agent: str, deadline: float) -> Output:
    """The common audio output over the song bars ``bars`` ("9" or "9-12") of the song in the log ``store`` has open,
    for ``agent``: from the first bar's start to the last bar's end on the song's time map, as the studio's song
    processor plays the song from its beginning, made before ``deadline`` (the call's: ``exports.call_deadline``).
    Refused before anything is made without the person's permission for that project.

    It is the song as the person hears it at Play: with the sung line each lyrics part plays now (``core.vocals``),
    mixed in the song processor with that part's mix, and without the tracks and lyrics parts the person switched off.
    Both are of one read of the work (``engine.work_read``) and of the state at the revision it was read at; a work that
    cannot be read refuses the output, so a mute not known is never taken as none. What it says of them is what was
    applied: the mutes by kind, every part's line as the song has it, and apart from those, the parts whose line added
    something to these frames (``sung``, as the processor's own mix recorded it: not switched off, a gain above zero,
    samples there that are not silent). That says what the output was given, not what anyone hears of it."""
    _require_allowed(ws, store)
    work = work_read(ws, store, deadline)
    state = store.state_of(work.revision)
    heard = heard_bars(state, bars)
    played = performance(ws, state)
    parts = vocals(state, sending(state), work)
    tracks, lyrics = muted(state, work)
    playing = [part for part in parts if part.current is not None]
    data = render_samples(ws, store, deadline, [part.current["id"] for part in playing])  # type: ignore[index]
    sung = [({"id": part.current["id"], "sha256": part.current["sha256"], "lyrics": part.name, "seconds": part.seconds,  # type: ignore[index]
              "rate": part.current["rate"], "samples": part.samples, "volume": part.mix["volume"], "pan": part.mix["pan"]},
             data[part.current["id"]]) for part in playing]  # type: ignore[index]
    frames, samples, mixed = common_audio(ws, played, heard["start"], heard["end"], deadline, sung=sung, mute={"origins": tracks, "lyrics": lyrics})
    wav = wav_bytes(samples, RATE)
    names = track_names_by_id(state)
    said = {
        "revision": played.revision,
        "bars": bars_text(heard["from_bar"], heard["to_bar"]),
        "seconds": [round(heard["start"], 3), round(heard["end"], 3)],
        "frames": frames,
        "rate": RATE,
        "channels": CHANNELS,
        "format": "audio/wav, 16-bit PCM",
        "sha256": hashlib.sha256(wav).hexdigest(),
        "bytes": len(wav),
        "performance": played.id,
        "muted": {"tracks": [names[track] for track in tracks], "lyrics": lyrics},
        "vocals": [{"lyrics": part.name, "line": part.line, **({"render": part.current["id"]} if part.current else {}),
                    **({"needs": list(part.needs)} if part.needs else {})} for part in parts],
        "sung": [part.name for part in playing if part.name in mixed],  # in the song's order, as the mix recorded them
        "agent": agent,
    }
    return Output(ws, store, said, wav)
