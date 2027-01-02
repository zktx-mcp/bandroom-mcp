"""File intake. The project gate covers copying through publication. Only the private copy is decoded."""

from __future__ import annotations

import hashlib
import io
import logging
import secrets
import sys
from pathlib import PurePosixPath
from typing import Any

from bandroom import host
from bandroom.core.answers import ANSWER_BYTES, answer_size, write_answer
from bandroom.core.events import EventStore
from bandroom.core.rules import require_unlocked
from bandroom.core.state import MIDI_IMPORTED
from bandroom.core.tracks import instrument_item
from bandroom.dsl.parse import PPQ, parse_duration, position_ticks
from bandroom.errors import BandroomError, require
from bandroom.jsonutil import base64_text
from bandroom.export.tempo import time_map
from bandroom.midi.arrange import arrange_parts, source_layout
from bandroom.midi.read import read_midi
from bandroom.midi.score import first_program, score
from bandroom.soundfont import chunks, general_midi, read_lists, request_sounds, soundfont_digest, soundfont_folder
from bandroom.workspace import Workspace, discard, gate, staged_bytes


def _unpack(data):
    """Core supplies the SMF bytes, original bank and offset. Retain the other RIFF chunks in file order."""
    try:
        info, content = host.engine_read("rmidi", {}, data)
    except host.HostError as exc:
        logging.getLogger(__name__).error("Core could not open the RMIDI file", exc_info=exc)
        raise BandroomError("BAD_MIDI", "Could not open the RMIDI file.", where="path", hint="Check its MIDI data and embedded bank.") from exc
    size = info["size"]
    bank = content[size:]
    extra = []
    stream = io.BytesIO(data)
    stream.seek(12)
    for kind, length, at in chunks(stream, 8 + int.from_bytes(data[4:8], "little"), len(data), "RMIDI"):
        if at == 20 and kind == b"data":
            continue
        raw = data[at - 8:at + length]
        if bank and raw == bank:
            extra.append(None)  # slot for the pinned bank, without storing the bank twice
        elif kind == b"LIST" and raw[8:12] == b"INFO":
            stream.seek(at + 4)
            extra.append([base64_text(data[pos - 8:pos + size + size % 2])
                          for _, size, pos in chunks(stream, at + length, len(data), "RMIDI INFO")])
        else:
            extra.append(base64_text(data[at - 8:at + length + length % 2]))
    return content[:size], bank, info["offset"], extra


def _summary(change, first, step):
    """Use the score's own positions, with the indicated grid as a measurement even when quantization is off."""
    layout = source_layout(change)
    tracks = change["tracks"]
    require(1 <= first <= max(len(tracks), 1), "BAD_ARGUMENT", "first must identify a preview row.", where="first")
    result = {"format": change["midi_file"]["format"], "division": change["midi_file"]["division"],
              "bar_count": layout.total_bars, "tempo": time_map(change, layout).bpm(0),
              "grid_ticks": step, "track_count": len(tracks), "tracks": []}
    grids = layout.grids
    for number, track in enumerate(tracks[first - 1:], first):
        notes = [(grids[c["section"]], n) for c in track["clips"] for n in c["notes"]]
        pitches = [n["pitch"] for _, n in notes]
        off = sum(bool(position_ticks(n["position"], grid) % step) for grid, n in notes)
        row = {"number": number, "track": track["track"], "file_track": track["file_track"],
               "channel": None if track.get("file_metadata") else track["channel"], "port": None if track.get("file_metadata") else track["port"], "notes": len(notes),
               "range": [min(pitches), max(pitches)] if notes else None,
               "off_grid": off / len(notes) if notes else 0,
               "instrument": first_program(track)}
        result["tracks"].append(row)
        page = {**result, "next": number + 1} if number < len(tracks) else result
        if answer_size(page) > ANSWER_BYTES:
            if len(result["tracks"]) == 1:
                del row["track"]  # the part number still selects this row without shortening its name
            else:
                result["tracks"].pop()
                result["next"] = number
                break
    return result


def _resource(ws, bank, offset, staged):
    """Reuse an identical bank even under another resource name. Keep imported banks out of default ordering."""
    digest = hashlib.sha256(bank).hexdigest()
    folder = soundfont_folder(ws)
    root = ws.resources_dir
    failure = folder.unread(root)
    if failure:
        raise failure
    for name, path in folder.paths.items():
        found = host.lstat(path)
        if found and found.kind == "file" and found.size == len(bank) and soundfont_digest(ws, folder, name) == digest:
            listed = folder.lists[path]
            if listed.error:
                raise listed.error
            return name, digest, read_lists(path, bank, offset=offset)[1] if offset else listed.sounds
    suffix = ".dls" if bank[8:12] == b"DLS " else ".sf2"
    name = f"imported/{digest}{suffix}"
    target = root / name
    _, sounds = read_lists(target, bank, offset=offset)
    _folder(root)
    _folder(target.parent)
    staged[target] = staged_bytes(target.parent, target.name, bank)
    return name, digest, sounds


def _folder(path):
    here = host.lstat(path)
    if here is None:
        host.make_dir(path)
    else:
        require(here.kind == "dir", "IMPORT_FAILED", "The import destination must be a project folder.", where="path")


def import_file(ws: Workspace, store: EventStore, author: str, path: str, *, preview: bool, first: int,
                tracks: list[int] | None, sections: list[dict] | None, quantize: str | None,
                tempo: str | None, meter: str | None, key: str | None, transcription_origin: str | None = None) -> dict[str, Any]:
    source = ws.root / PurePosixPath(path)
    require(source.suffix.lower() in (".mid", ".midi", ".rmi"), "BAD_MIDI", "Give a MIDI or RMIDI file.", where="path")
    require(preview or first == 1, "BAD_ARGUMENT", "first is a preview page.", where="first")
    step = parse_duration(quantize, where="quantize") if quantize else PPQ // 4
    require(step > 0, "BAD_ARGUMENT", "Choose a positive note length.", where="quantize")
    saved = ws.imports_dir / (secrets.token_hex(16) + source.suffix)
    staged, published = {}, []

    def publish():
        for target, temporary in staged.items():
            host.link(temporary, target)
            published.append(str(target.relative_to(ws.root)))

    answer = None
    with gate(ws):
        state = store.state  # check the queued work before any copy
        if not preview:
            require_unlocked(state)
        if transcription_origin is not None:
            require(not preview and state["structure"] and sections is None and quantize is None
                    and "file" not in (tempo, meter, key), "BAD_ARGUMENT",
                    "Use transcription_origin only to place a draft in an existing arrangement, without sections, quantize or file maps.",
                    where="transcription_origin")
            tempo = meter = key = "song"
        try:
            found = host.lstat(source)
            require(found is not None and found.kind == "file", "IMPORT_FAILED", "The named MIDI file is missing or is not a regular file.", where="path")
            _folder(saved.parent)
            staged[saved] = staged_bytes(saved.parent, saved.name, host.read_bytes(source, nofollow=True))
            data = host.read_bytes(staged[saved], nofollow=True)
            digest = hashlib.sha256(data).hexdigest()
            embedded, offset, extra = None, 0, []
            if data.startswith(b"RIFF"):
                data, embedded, offset, extra = _unpack(data)
            change = score(read_midi(data), overlay=bool(state["structure"]), meter=meter, selected=None if preview else tracks)
            if preview:
                answer = _summary(change, first, step)
                return answer
            change.update(file=saved.name, original=source.name, sha256=digest, sections=sections,
                          quantize=step if quantize else None, tempo=tempo, meter=meter, key=key)
            if transcription_origin is not None:
                change["transcription_origin"] = transcription_origin
            if extra:
                change["midi_file"]["chunks"] = extra

            def decide(state):
                arrange_parts(state, change, tracks)
                offered = request_sounds(ws)
                if embedded:
                    name, sha, listed = _resource(ws, embedded, offset, staged)
                    change["soundfont"] = name
                    change["midi_file"]["embedded"] = sha

                def sounds(wanted):
                    if embedded and wanted == name:
                        return name, listed, sha, general_midi(ws, sha) is True
                    try:
                        return offered(wanted)
                    except BandroomError as exc:
                        if not wanted or exc.code not in ("SOUNDFONT_MISSING", "BAD_SOUNDFONT", "NO_SOUNDFONT"):
                            raise
                        warning = "A named soundfont is unavailable. Its numbers are kept without substituting another soundfont."
                        if warning not in change.setdefault("warnings", []):
                            change["warnings"].append(warning)
                        return wanted, [], None, False

                def source_only(wanted):
                    # A bare program still needs the starting bank available to the receiver. A missing bank byte
                    # is not a request for the preset at zero, so do not name this program after that preset.
                    path, _, digest, _ = sounds(wanted)
                    return path, [], digest, False

                for part in change["tracks"]:
                    for choice in [part, *part.get("instrument_changes", [])]:
                        font = choice.pop("soundfont", None)
                        patch = choice["instrument"]
                        lookup = source_only if None in patch.values() else sounds
                        item = instrument_item(state, {k: v for k, v in patch.items() if v is not None}, lookup, name if embedded else font)
                        if embedded:
                            item["body"]["resource"]["bank_offset"] = offset
                        choice["instrument"] = item
                return change

            answer = write_answer(store.append(author, MIDI_IMPORTED, decide, publish=publish))
            return answer
        except (OSError, host.DbError, host.HostError) as exc:
            logging.getLogger(__name__).error("MIDI import failed", exc_info=exc)
            if published and len(published) < len(staged):
                raise BandroomError("IMPORT_FAILED", f"No song change was committed. Files retained: {', '.join(published)}.",
                                    where="path", hint="Check the remaining files and resource folder permissions before retrying.") from exc
            if published:
                raise BandroomError("IMPORT_UNCONFIRMED", f"Files placed: {', '.join(published)}. Could not confirm the song change.",
                                    where="path", hint="Check get_history and the files before retrying.") from exc
            raise BandroomError("IMPORT_FAILED", "Could not read or keep the MIDI file.", where="path",
                                hint="Check the file and project folder permissions.") from exc
        finally:
            failure = sys.exc_info()[1]
            for temporary in staged.values():
                try:
                    discard(temporary)
                except OSError as exc:
                    logging.getLogger(__name__).error("Could not remove an import staging file", exc_info=exc)
                    warning = f"Could not remove temporary file {PurePosixPath(str(temporary)).relative_to(ws.root)}."
                    if answer is not None:
                        answer.setdefault("warnings", []).append(warning)
                    elif isinstance(failure, BandroomError):
                        failure.message += " " + warning
