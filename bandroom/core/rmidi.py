"""Assign the numbers of a self-contained performance, then check each actual file.

The sender can move the selectors of an instrument use, never those of raw messages or
resets. A header is a single SF2 address. It can serve many deliveries, and one source
can require several headers. The receiver, not address equality, decides which header
each part actually selected and what changing a number did to that performance.
"""

from __future__ import annotations

import sys
import traceback
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from time import monotonic
from typing import Any

from bandroom.core.held import CHOSEN_KIT
from bandroom.core.sounds import DRUM_BANK
from bandroom.core.state import library_body, patch_numbers, track_names_by_id, written_patch
from bandroom.engine import FileCheck, Performance, file_check, performance
from bandroom.errors import BandroomError
from bandroom.export.smf import InstrumentUse, Patch, export_bytes
from bandroom.midi.numbers import DATA_BYTES
from bandroom.workspace import Workspace

Address = tuple[int, int]  # SF2 program and bank word
Moves = dict[InstrumentUse, Patch]


@dataclass(frozen=True)
class RequiredSound:
    """A selected source header or the committed source of a drum key, with its origin."""
    source: int
    index: int
    part: int
    use: InstrumentUse | None
    request: Patch
    cause: str
    chosen: bool = False  # the drum kit its use chose, in a system whose bank numbers do not name it


def _selections(played: Performance, evidence: dict[str, Any]) -> list[RequiredSound]:
    """Join by delivery and part before any grouped display projection."""
    deliveries = dict(evidence["deliveries"])
    observed = set()
    selections = []
    for row in evidence["rows"]:
        index, part = row["index"], row["part"]
        observed.add((index, part))
        use = played.schedule[index].use if index >= 0 else None
        if row["source"] is None:
            raise BandroomError("NOT_AVAILABLE", f"No sound was selected at tick {max(0, row['tick'])} on receiver part {part} (counting from zero).",
                                where="rmidi", hint="Check the soundfont and requested instrument.")
        if isinstance(row["source"], int):
            selections.append(RequiredSound(row["source"], index, part, use, written_patch(row["request"]), row["cause"], row["test"] == CHOSEN_KIT))
    # A user set is committed inside the receiver. Its label has no file. The actual
    # key resolution names the source header that must travel with the fixed mapping.
    for row in evidence["material"]:
        if isinstance(row.get("source"), int):
            source = row["source"]
            selections.append(RequiredSound(source, row["index"], row["part"], None, written_patch(evidence["sources"][source]), "drum mapping"))
    for index, message in enumerate(played.schedule):
        if message.use is None or message.data[0] >> 4 != 0xC:
            continue
        # An empty list is a known delivery to no part. It calls for no copy.
        if index not in deliveries or any((index, part) not in observed for part in deliveries[index]):
            raise BandroomError("NOT_AVAILABLE", f"Unknown instrument selection at tick {message.tick}.", where="rmidi")
    if evidence["missing"] or not selections:
        raise BandroomError("NOT_AVAILABLE", "The receiver could not identify every required sound.", where="rmidi")
    return selections


def _addresses(sound: dict[str, Any], selected: RequiredSound) -> tuple[Address, ...]:
    """Candidate words, not a prediction of a receiver's fallback or variation rules."""
    program, bank, lsb = selected.request
    native = sound["program"], DRUM_BANK if sound["drums"] else sound["bank"]
    if sound["drums"]:
        # a chosen kit can also stand at the drum bank the receiver itself asked for (channel 10 in XG)
        asked = ((program, bank),) if selected.chosen and bank else ()
        return tuple(dict.fromkeys((native, (program, DRUM_BANK), *asked)))
    choices = [native, (program, bank)]
    if lsb:
        choices.append((program, lsb))
    return tuple(dict.fromkeys(choices))


Claim = tuple[RequiredSound, Patch | None]


@dataclass(frozen=True)
class Collision:
    word: Address
    first: Claim
    second: Claim


def _reserve(occupied: dict[Address, Claim], word: Address, claim: Claim) -> Collision | None:
    owner = occupied.setdefault(word, claim)
    if owner[0].source != claim[0].source:
        return Collision(word, owner, claim)
    return None


def _headers(rows: list[RequiredSound], sources: list[dict[str, Any]], moved: Patch | None,
             occupied: dict[Address, Claim], deadline: float, blocked: list[Collision]) -> Iterator[None]:
    """Keep the claimant with each occupied word. Record one actual failed reservation
    for disclosure if the search ends without a match. A branch does not prove impossibility.
    """
    demands = {}
    for s in rows:
        sound = sources[s.source]
        # A kit moves by program alone. Where its use moves to another bank, it can stay where it was.
        if moved and (moved[0] != s.request[0] or not sound["drum_kit"]):
            options = ((moved[0], DRUM_BANK if sound["drums"] else moved[1]),)
        else:
            options = _addresses(sound, s)
        demands.setdefault((s.source, options), (s, moved))

    def reserve(word: Address, claim: Claim) -> bool:
        collision = _reserve(occupied, word, claim)
        if collision and not blocked:
            blocked.append(collision)
        return collision is None

    reserved = []
    flexible = []
    for (_, options), claim in demands.items():
        if len(options) > 1:
            flexible.append((claim, options))
            continue
        word, = options
        if not reserve(word, claim):
            break
        if occupied[word] is claim:
            reserved.append(word)
    else:
        def assign(n: int) -> Iterator[None]:
            if monotonic() >= deadline:
                raise TimeoutError
            if n == len(flexible):
                yield
                return
            claim, options = flexible[n]
            for word in options:
                if reserve(word, claim):
                    yield from assign(n + 1)
                    if occupied[word] is claim:
                        del occupied[word]

        yield from assign(0)
    for word in reserved:
        del occupied[word]


def _placements(selections: list[RequiredSound], sources: list[dict[str, Any]], written: Moves,
                competing: set[int], deadline: float, blocked: list[Collision]) -> Iterator[tuple[Moves, dict[Address, int]]]:
    """Start with unchanged selectors. Only a competing sound can move. Try both
    sides at each available number before going on to further numbers.
    """
    by_use: dict[InstrumentUse, list[RequiredSound]] = defaultdict(list)
    for s in selections:
        if s.use:
            by_use[s.use].append(s)
    movable: dict[tuple[Patch, bool, tuple[int, ...]], list[InstrumentUse]] = defaultdict(list)
    for use, rows in by_use.items():
        # Every part that receives the use gets the same numbers. A melody among them keeps its
        # program, so the use can move to another bank for a melody that competes, never for a kit.
        ids = tuple(sorted({s.source for s in rows}))
        melodies = [i for i in ids if not sources[i]["drum_kit"]]
        if competing.intersection(melodies or ids):
            movable[written[use], not melodies, ids].append(use)
    eligible = {u for uses in movable.values() for u in uses}
    fixed = [s for s in selections if s.use not in eligible]
    occupied: dict[Address, Claim] = {}
    moves: Moves = {}

    def search(groups, split: bool):
        demands = [[s for u in uses for s in by_use[u]] for _, uses in groups]
        # A group forced to one word competes with every other source
        # requiring that word. Even before considering flexible selectors,
        # all but one distinct source must move to distinct free numbers.
        forced: dict[Address, set[int]] = defaultdict(set)
        for (((program, bank, _), kit, _), _), rows in zip(groups, demands):
            word = program, DRUM_BANK if kit else bank
            choices = {(s.source, _addresses(sources[s.source], s)) for s in rows}
            if len(choices) == 1:
                (source, options), = choices
                if options == (word,):
                    forced[word].add(source)
        minimum = sum(len(ids) - 1 for ids in forced.values())

        def place(n: int, left: int, limit: int, largest: int):
            if monotonic() >= deadline:
                raise TimeoutError
            if left > len(groups) - n:
                return
            if n == len(groups):
                if largest != limit:
                    return
                if split and all(len({moves.get(u) for u in uses}) == 1 for uses in movable.values()):
                    return
                yield moves.copy(), occupied.copy()
                return
            ((program, bank, lsb), kit, _), uses = groups[n]
            if left < len(groups) - n:
                for _ in _headers(demands[n], sources, None, occupied, deadline, blocked):
                    yield from place(n + 1, left, limit, largest)
            if not left:
                return
            for num in DATA_BYTES:
                if num > limit:
                    break
                if num == (program if kit else bank):
                    continue
                patch = (num, bank, lsb) if kit else (program, num, lsb)
                for _ in _headers(demands[n], sources, patch, occupied, deadline, blocked):
                    moves.update(dict.fromkeys(uses, patch))
                    yield from place(n + 1, left - 1, limit, max(largest, num))
                    for use in uses:
                        del moves[use]

        for count in range(max(1, minimum), len(groups) + 1):
            for limit in DATA_BYTES:
                if any(len(ids) - 1 > limit + 1 - ((p if b == DRUM_BANK else b) <= limit)
                       for (p, b), ids in forced.items()):
                    continue
                for _ in _headers(fixed, sources, None, occupied, deadline, blocked):
                    yield from place(0, count, limit, -1)

    # Alias choices for distinct requests can produce the same set of headers.
    # Do not rebuild or check an identical file twice.
    seen = set()

    def candidates():
        for _ in _headers(selections, sources, None, occupied, deadline, blocked):
            yield {}, occupied.copy()
        if not movable:
            return
        yield from search(list(movable.items()), False)
        if any(len(uses) > 1 for uses in movable.values()):
            # A later use of the same sound can have different tuning or controller history.
            yield from search([(key, [u]) for key, uses in movable.items() for u in uses], True)

    for chosen, reservations in candidates():
        headers = {word: s.source for word, (s, _) in reservations.items()}
        key = frozenset(chosen.items()), frozenset(headers.items())
        if key not in seen:
            seen.add(key)
            yield chosen, headers


async def _assess(check: FileCheck, state: dict[str, Any], played: Performance, evidence: dict[str, Any],
                  deadline: float) -> tuple[list[dict[str, Any]], bytes]:
    """The numbers changed (``moves``) in the first candidate the receiver matched, and that file."""
    sources = evidence["sources"]
    selections = _selections(played, evidence)
    if evidence.get("original"):
        answer = await check.check(played, None, [])
        if answer.get("matched"):
            return [], answer["data"]
        raise BandroomError("NOT_AVAILABLE", answer.get("changed") or answer.get("incomplete") or "Could not verify the original bank.", where="rmidi")
    written = {s.use: written_patch(library_body(state, s.use.instrument)) for s in selections if s.use}
    names = track_names_by_id(state)
    banks = {bank.id: bank.soundfont for bank in played.banks}

    def describe(s: RequiredSound) -> dict[str, Any]:
        msg = played.schedule[s.index] if s.index >= 0 else None
        sound = sources[s.source]
        return {"tick": msg.tick if msg else 0, "track": names.get(msg.origin) if msg else None,
                "part": s.part, "cause": s.cause if msg else "setup",
                "soundfont": banks[sound["bank_id"]], "sound": sound["name"],
                "from": patch_numbers(written[s.use] if s.use else s.request)}

    # There is one kit program space and one bank space per melodic program.
    spaces: dict[int | None, set[int]] = defaultdict(set)
    for s in selections:
        sound = sources[s.source]
        spaces[None if sound["drums"] else sound["program"]].add(s.source)
    for program, selected in spaces.items():
        if len(selected) > len(DATA_BYTES):
            what = "kit programs" if program is None else f"banks at program {program}"
            raise BandroomError("TOO_MANY_SOUNDS", f"The selected sounds need more {what} than the soundfont holds.",
                                where="rmidi", affected=[describe(s) for s in selections if s.source in selected])

    def conflict(hit: Collision, reason: str) -> BandroomError:
        affected = []
        for s, moved in (hit.first, hit.second):
            row = describe(s)
            if s.use is not None:
                row["cause"] = "instrument selection"
            elif s.index >= 0 and played.schedule[s.index].data[0] == 0xf0:
                row["cause"] = f"fixed system exclusive, {s.cause}"
            elif s.index >= 0:
                row["cause"] = f"fixed {s.cause}"
            if moved is not None:
                row["to"] = patch_numbers(moved)
            affected.append(row)
        program, bank = hit.word
        return BandroomError("RMIDI_CONFLICT", f"{reason} Soundfont program {program}, bank {bank}.",
                             where="rmidi", affected=affected,
                             hint="Use regular MIDI with the original soundfonts, or choose other sounds.")

    # Only a fixed selector with a single possible header forces that reservation
    # in every branch. Overlap alone decides which sources can compete for moves.
    claims: dict[Address, set[int]] = defaultdict(set)
    fixed: dict[Address, Claim] = {}
    for s in selections:
        options = _addresses(sources[s.source], s)
        for word in options:
            claims[word].add(s.source)
        if s.use is None and len(options) == 1:
            collision = _reserve(fixed, options[0], (s, None))
            if collision:
                raise conflict(collision, "Two fixed selections require different sounds at the same number.")
    competing = {i for ids in claims.values() if len(ids) > 1 for i in ids}

    # Chosen kits whose parts took bank 0, which asks for no kit in GM2 or XG: only the use says they are kits. What one
    # file played instead is the receiver's answer (``replaced``). That no other numbers change it is the engine's own
    # selection, not seen in each file (basic_soundbank/midi_patch.ts): ``select`` looks among pitched sounds alone for
    # such a request and else takes the file's first sound, and ``compare`` puts a kit at the drum bank after every other
    # sound. Each file holds every sound the song needs, so none plays two such kits, nor one that can stand at the drum
    # bank alone where a pitched sound took its place. The search ends there instead of trying every number in vain.
    unsaid = [s for s in selections if s.chosen and not s.request[1]]
    elsewhere = {source for (_, bank), ids in claims.items() if bank != DRUM_BANK for source in ids}

    def unplayed(kits: list[RequiredSound]) -> BandroomError:
        return BandroomError(
            "NOT_AVAILABLE", "From the file alone, Bandroom's synthesizer played other sounds than these drum kits. They were chosen by their program, without "
            "a bank; in XG and General MIDI 2 that asks it for no kit, and it finds one only as the first sound of the file. "
            "Each selection is listed once, with one of the parts it lost its kit on.", where="rmidi",
            affected=[describe(s) for s in {s.use: s for s in kits}.values()],
            hint="The studio, listen and the WAV file play them as chosen. Numbers with a drum bank (127 in XG, 120 in General MIDI 2) do ask for a kit, but by "
                 "number alone, which can give another file's kit: the performed read names the one selected. In GS a drum part asks for its kit without a bank. "
                 "Either changes the song: the person's choice unless they left it to the AI.")

    blocked: list[Collision] = []
    changed = incomplete = None
    lost: list[RequiredSound] | None = None  # the chosen kits the first file tried did not play; empty once one played them all
    for moves, headers in _placements(selections, sources, written, competing, deadline, blocked):
        copies = [{"program": program, "bank": bank, "source": source} for (program, bank), source in headers.items()]
        built = export_bytes(state, moves=moves) if moves else None
        answer = await check.check(played, built, copies)
        if answer.get("matched"):
            reported = [{**describe(s), "to": patch_numbers(moves[s.use])} for s in selections if s.use in moves]
            return reported, answer["data"]
        if "incomplete" in answer:
            incomplete = answer["incomplete"]
            continue
        changed = answer["changed"]
        instead = {(index, part): kit for index, part, kit in answer.get("replaced", [])}
        here = [s for s in unsaid if (s.index, s.part) in instead]
        if here and (len({s.source for s in unsaid}) > 1 or any(not instead[s.index, s.part] and s.source not in elsewhere for s in here)):
            raise unplayed(here)
        if lost is None or not here:
            lost = here

    if incomplete:
        raise BandroomError("NOT_AVAILABLE", incomplete, where="rmidi")
    if lost:
        raise unplayed(lost)
    if not blocked:
        raise BandroomError("NOT_AVAILABLE", changed or "The selected sounds could not be verified.", where="rmidi")
    reason = "No placement was verified. The sounds shown collided in one attempted placement."
    if changed:
        reason += f" A candidate also failed the receiver check: {changed}."
    raise conflict(blocked[0], reason)


async def rmidi(ws: Workspace, state: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
    """Check the whole song for this download: what is said of it (the numbers changed in the file, ``moves``, and what
    the song asks of Bandroom's synthesizer that no such file carries, ``not_in_file``; or why there is none, ``error``),
    and the verified file, None when there is none. The check plays the song's messages and the file's, both on the
    synthesizer as it starts: it says nothing of what is not in the file."""
    said: dict[str, Any] = {"revision": state["revision"]}
    title = (state.get("song") or {}).get("title") or ws.root.name
    deadline = monotonic() + 120
    try:
        played = performance(ws, state)
        said["performance"] = played.id
        if not played.midi:
            raise BandroomError("MIDI_TIMING", "The score cannot be represented as a single MIDI file at its exact timing.", where="song",
                                hint="Check the timing with ordinary MIDI export.")
        if (why := played.withheld()) is not None:  # the file carries every track's soundfont, switched off or not
            raise why
        header = state["song"].get("midi_file", {})
        original = len(played.banks) == 1 and header.get("embedded") == played.banks[0].sha256
        options = {"original": original, "chunks": header["chunks"]} if header.get("chunks") else {}
        async with file_check(ws, played, title, deadline, **options) as (check, evidence):
            moves, file = await _assess(check, state, played, evidence, deadline)
        return {**said, "moves": moves, **({"not_in_file": list(played.not_in_file)} if played.not_in_file else {}), "title": title}, file
    except BandroomError as exc:
        return {**said, "error": exc.to_dict()}, None
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return {**said, "error": BandroomError("INTERNAL_ERROR", "The RMIDI check failed.", where="rmidi").to_dict()}, None
