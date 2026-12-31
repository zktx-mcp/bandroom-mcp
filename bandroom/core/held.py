"""What the engine held, and what the reads take from it: each value the synthesizer holds, over the song.

The held state's types are here, apart from the run that makes them (``bandroom.engine``), so the reads that use them
do no input or output. They are in the engine run's engine-neutral terms (``bandroom/engine/held.mjs``): nothing here
reads an engine's own objects.

Two records come from the engine, kept apart (``Held``): each selection a part makes, as the receiver records it at
the message that made it; and what the engine holds before the song's first message and after each group of messages
it was sent, the song's last group (its End of Track, at the song's end) included. This module names the values and
lists the ticks where each one changes. A value is there from the group after which the engine holds it: None before
that (from tick 0 when the engine does not start with it) and None again from the group after which it no longer holds
it. The engine's parts are its receivers: which parts receive a channel is the engine's too (each part's
receive channel, ``receivers``), and can change over the song or be none. Its channels are counted over all of its
parts, port by port as the song's messages go to them (``smf.Sending.offsets``). A part's controllers are named as clips
name them (``curve_name``) and given on the 0-127 scale with the low byte as a fraction; its pitch wheel is given as a bend
in semitones; both are rounded to three decimal places before the changes are found, so two values that round alike
are one value here and a change between them is not listed (a wheel step is under 0.001 semitone at a bend range under
8.192 semitones). A key's own bend is given while it is not the channel's. How far controllers move the sound, the
effects whose settings depend on their type, the keys tuned and the GS user drum sets have the names the song sets them
by; a part's other parameters, its drum keys' settings, the other effects and the generators messages moved keep the
engine's own names and values. The synthesizer's own settings are given as the song starts (``Held.synthesizer``), and
each the song changes on its bars as a series too, by the song's name for it after ``SYNTHESIZER``. Controllers
that choose what a later message changes (bank select, data entry, parameter numbers) and channel mode messages hold
no value of their own and are left out (``RESERVED``). A part's sound is what its last recorded selection gave: the
preset it chose, with the soundfont it came from; that it found none, with the numbers it was asked for; or nothing
before the engine records a selection for the part (``HeldSeries.sound``). A selection is what a new attack on the part
starts with, not what a sounding voice uses.

The engine is run without making samples: what is read is what the receiver decided and holds, never which notes
sound, which voices play, which preset a sounding voice uses or whether anything is heard (``LIMIT``).
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from functools import lru_cache, partial
from typing import Any

from bandroom.dsl.automation import RESERVED, curve_name
from bandroom.dsl.clip_fields import BEND, CONTROLLER, KEY_BEND, KEY_PRESSURE, PRESSURE
from bandroom.export.effect_types import GS_INSERTION, TYPED_BLOCKS, XG_CHORUS, XG_INSERTIONS, XG_REVERB, XG_VARIATION, type_numbered
from bandroom.export.effects import ENGINE_FIELDS, FIELDS, PART_NUMBER, TARGETS
from bandroom.export.mix import MIX_LEVELS
from bandroom.export.system_exclusive import CONTROL_DESTINATIONS, CONTROL_SOURCES, PART_SETTINGS
from bandroom.jsonutil import canonical_json
from bandroom.midi.numbers import EXPRESSION
from bandroom.spans import value_at

Point = tuple[int, Any]  # (tick, value): the value held after the messages of that tick, a span of ``bandroom.spans``

# A soundfont's role in a performance: the default soundfont, or another one an instrument use names.
DEFAULT = "default"
ALTERNATE = "alternate"

# The test of a selection (``Selection.test``) that took the drum kit its use chose in GM2 or XG, where the numbers a
# part received do not name it (``engine.Performance.kit``): a player of those numbers alone may select another sound.
CHOSEN_KIT = "chosenKit"

BANK_FIELDS = ("id", "soundfont", "sha256", "role", "name")  # what a bank is described by, in order
BANK_ID = {"id": "bank_id"}  # the name a bank's id has where it stands beside a soundfont's or a sound's own fields

# What the reads always show of a part, held or not: its mix levels and expression, by their controllers' order
# (volume, pan, expression, reverb, chorus, delay).
TRACK_ALWAYS = tuple(curve_name(CONTROLLER, number, drums=False) for number in sorted({*MIX_LEVELS.values(), EXPRESSION}))
# Which effects the synthesizer runs in the system it plays in: its GS ones or its XG ones ("gs", "xg": how each
# effect's name starts), or none while its own effects setting is off ("off"). The others keep their settings and
# process nothing. It says nothing of which of them a track reaches, or of what is heard.
EFFECTS_RUN = "effects run"
# Which of the song's effects each send (a mix level of an instrument or a vocal track) reaches, by the send: the effect
# by the name the song sets it by, or NOTHING while it reaches none: the effects are off, the song's gain for the send is
# 0, or the third send has no XG variation effect connected as a system one. It is of the song: whether a track sends
# anything, or goes through an insertion effect instead, is the track's.
SEND_REACHES = {send: f"{send} send reaches" for send in ("reverb", "chorus", "delay")}
NOTHING = "nothing"
# What the reads always show of the song, by the start of each name: the system, which effects run in it, what each send
# reaches, the GS reverb, chorus, delay and equalizer settings, and the type of each effect that has types.
SONG_ALWAYS = ("system", EFFECTS_RUN, *SEND_REACHES.values(), "gsReverb ", "gsChorus ", "gsDelay ", "gsEq ", *(f"{block} type" for block in TYPED_BLOCKS))
# Which part each XG effect that plays on one plays on: shown wherever it does, though no message put it there. The engine
# starts them on the part number XG means none by, and runs them on the part of that index when it has one.
PLAYS_ON = {f"{block} part" for block in TARGETS}
NO_TARGET = "off"  # its value while it plays on none
# The name a part's bend range is shown by.
BEND_RANGE = "bend range"
# How the name of each of the synthesizer's own settings starts, the song's and a part's, before the song's name for it.
SYNTHESIZER = "synthesizer "

# What the held values are, and are not, said to be: the reads carry this with them.
LIMIT = ("What the synthesizer decided and holds after each group of messages, read without making sound: which notes "
         "sound, which voices play, which preset a sounding voice uses (a voice keeps the one it started with through a "
         "later selection, also when a later note takes it over) and whether anything is heard are not observed.")


@dataclass(frozen=True)
class Bank:
    """A soundfont as a performance loads it: its path inside ``resources/``, its content and its role there."""

    soundfont: str
    sha256: str
    role: str  # DEFAULT or ALTERNATE
    name: str = field(default="", compare=False)  # the soundfont's own name, to show

    bank_offset: int = 0

    @property
    def id(self) -> str:
        """The bank as the synthesizer holds it and a use binds it: by its path and content (``bank_id``)."""
        return bank_id(self.soundfont, self.sha256, self.bank_offset)

    def describe(self, fields: tuple[str, ...] = BANK_FIELDS, names: dict[str, str] | None = None) -> dict[str, Any]:
        """The bank as an answer gives it: the ``fields`` chosen, in that order, each under its own name unless
        ``names`` gives it another."""
        return {(names or {}).get(name, name): getattr(self, name) for name in fields} | ({"bank_offset": self.bank_offset} if self.bank_offset else {})


def bank_id(soundfont: str, sha256: str, offset: int = 0) -> str:
    """A soundfont's bank as a synthesizer holds it, the one place a bank's id is made: path, content and
    any nonzero offset applied when loading the bank."""
    return f"{soundfont}@{sha256}" + (f"+{offset}" if offset else "")


def sound_mark(soundfont: str, sha256: str, name: str, program: int, bank: int, drums: bool) -> str:
    """The picker's file locator for a selected preset. Here drums means the file's drum bank. A kit the
    synthesizer recognizes in another bank still needs that bank number."""
    return canonical_json([soundfont, sha256, name, program, drums, None if drums else bank])


@dataclass(frozen=True)
class Selection:
    """A selection a part made, as the receiver recorded it where it made it: the schedule message whose delivery made
    it (``index``; -1 for one made before the song's first message) and that message's tick (-1 then), the part, what
    made it select (``cause``, the engine's word for it, such as "program" or "reset"), and the preset it chose by its
    numbers and its bank's id (``sound``: name, program, bank, bank_lsb, drums, drum_kit, bank_id), None when it chose
    none. A preset's ``drums`` is where its soundfont files it (the drum bank: how it is found in the file, what a
    copy or the sound picker looks it up by); ``drum_kit`` is whether the engine takes it as a drum kit, which the
    reads give as its drum status. Its grounds, as recorded: the numbers it was asked for (``request``: program, bank,
    bank_lsb, drums), the ``system`` it selected in, the bank id its source names (``binding``, None for none), and
    the first ``test`` of the search that selected the preset, its ``term`` and ``ground`` (each None when none did).
    ``lacking``: the sound it was asked for that cannot be played, by its number in ``Held.lacking`` (None for none): the
    preset is then the synthesizer's own choice in its place."""

    index: int
    tick: int
    part: int
    cause: str
    sound: dict[str, Any] | None
    request: dict[str, Any]
    system: str
    binding: str | None
    test: str | None
    term: str | None
    ground: str | None
    lacking: int | None = None


@dataclass(frozen=True)
class KeySource:
    """Where a key of a GS user drum set was taken from as a note played it, as the receiver decided it as the note
    started: given at the first such note, and at each where it is another than before, for each track, part and key
    apart. The schedule message that started it and its tick, the track (its id), the part, the set (its program, 64 or
    65), the key the part received (``struck``), the set's key that is (``key``: another where the part shifts its
    keys), the preset that key's sound is of (``source``, as a ``Selection``'s ``sound``; None when it had none), the key
    of that preset, and whether the preset had a zone for the note (``zones``). It is no sound heard, and a key no note
    has played has none: what the set's keys are set to is among the song-wide values."""

    index: int
    tick: int
    track: int
    part: int
    program: int
    struck: int
    key: int
    source: dict[str, Any] | None
    source_key: int
    zones: bool


@dataclass(frozen=True)
class Held:
    """What the engine recorded and held over one studio performance."""

    revision: int  # the song's revision the performance was built from
    performance: str | None  # the identity of the performance the engine ran, as it read its banks; None when none
    banks: tuple[Bank, ...] = ()
    # (song-wide state, part states by index) before the song's first message: what the engine starts with
    start: tuple[dict[str, Any], dict[int, dict[str, Any]]] | None = None
    # (tick, song-wide state, part states by index) after each group, in time order, the song's end last; each state in
    # the engine run's terms
    groups: list[tuple[int, dict[str, Any], dict[int, dict[str, Any]]]] = field(default_factory=list)
    selections: tuple[Selection, ...] = ()  # every selection a part made, in the order made
    unavailable: dict[str, Any] | None = None  # why there is no held state: code, message, hint
    # why the performance itself cannot be played, found while this read loaded its soundfonts (one is missing, cannot
    # be read or changed): the same reason as ``unavailable``, which refuses the playback of the answer it is read
    # for. None when the soundfonts were as the performance names them, and when only the run could not be made or
    # finish (no Node, the engine failed or ran out of time): that leaves the performance playable.
    refused: dict[str, Any] | None = None
    # the sounds that cannot be played, each with the track that selects it, as the performance tells them
    # (``Performance.lacking``: track, track_id, soundfont, code, message): what the synthesizer selects in their place is
    # no sound of the song's (``HeldSeries.sound``)
    lacking: tuple[dict[str, Any], ...] = ()
    # whose notes need which of them, as (its number in ``lacking``, the track's id): as the synthesizer decided each note.
    # None without a run, which alone tells it: a track that selects a sound may have no note that needs it, and
    # another's may
    needs: frozenset[tuple[int, int]] | None = None
    # the synthesizer's own settings as the engine holds them before the first message: {song, parts by index} by the
    # song's names for them (``export/synthesizer.py``); a part's None follows the song's. One the song changes on its
    # bars is a series besides (``SYNTHESIZER``). None when there is no held state.
    synthesizer: dict[str, Any] | None = None
    key_sources: tuple[KeySource, ...] = ()  # in the order struck
    soundfont_differences: tuple[dict[str, Any], ...] = ()  # explicit uses with a different or unconfirmed selection, by delivery

    def lacking_of(self, track_id: int) -> list[dict[str, Any]]:
        """The sounds that cannot be played which the track ``track_id`` selects or its notes need, each with whether its
        notes do (``needed``): with any that is, the track cannot be played. Without a run ``needed`` is None, not known,
        and only what the track selects is told. Empty when there is none."""
        needs = self.needs or ()
        return [{**entry, "needed": None if self.needs is None else (n, track_id) in needs} for n, entry in enumerate(self.lacking)
                if entry["track_id"] == track_id or (n, track_id) in needs]


@dataclass(frozen=True)
class HeldSeries:
    """One performance's held values as series (``bandroom.spans``): for each value, spans over the whole song, from
    tick 0 with what the engine holds after the song's first group (None where it holds none), then at every tick it
    changes; what the engine starts with, before the song's first message; and the song's end, where its last group is."""

    held: Held
    song: dict[str, list[Point]]
    parts: dict[int, dict[str, list[Point]]]
    selections: dict[int, list[Point]]  # each part's last selection (``Selection``) at each tick, None before one
    reception: dict[int, list[Point]]  # the channel each part receives (-1 for none)
    song_start: dict[str, Any]
    part_start: dict[int, dict[str, Any]]
    end: int  # the tick of the song's last group: its end

    def bank(self, bank_id: str | None) -> Bank | None:
        """The bank of the performance with this id."""
        return next((bank for bank in self.held.banks if bank.id == bank_id), None)

    def sound(self, selection: Selection | None, *, marked: bool = False) -> dict[str, Any]:
        """Both reads give the selected preset or a null sound with its reason. Only a recorded miss can
        identify the unsuccessful request. A sound whose soundfont cannot be played is null too, with why, whatever the
        synthesizer selected in its place. Only a preset of a listed bank can carry the picker's mark.
        The kit role and the file's drum bank are independent. Neither identifies a sounding voice."""
        if selection is None:
            return {"sound": None, "sound_reason": {"code": "not_recorded"}}
        if selection.lacking is not None:
            lacked = self.held.lacking[selection.lacking]
            return {"sound": None, "sound_reason": {key: lacked[key] for key in ("code", "message", "soundfont")}}
        chosen = selection.sound
        if chosen is None:
            asked = selection.request
            requested = {key: asked[key] for key in ("program", "bank", "bank_lsb")}
            requested["drum_bank"] = asked["drums"]
            return {"sound": None, "sound_reason": {"code": "no_preset", "requested": requested}}
        return {"sound": self._preset(chosen, marked=marked)}

    def key_sources(self, track: int) -> list[dict[str, Any]]:
        """Where the keys of the GS user drum sets a track (its id) played were taken from (``KeySource``), in the order
        played: {tick, part, program, struck, key, sound (None: none), source_key, zones}."""
        return [
            {"tick": made.tick, "part": made.part, "program": made.program, "struck": made.struck, "key": made.key,
             "sound": made.source and self._preset(made.source), "source_key": made.source_key, "zones": made.zones}
            for made in self.held.key_sources if made.track == track
        ]

    def _preset(self, chosen: dict[str, Any], *, marked: bool = False) -> dict[str, Any]:
        """A preset the engine chose, with the soundfont it came from when that is a listed bank."""
        out: dict[str, Any] = {key: chosen[key] for key in ("name", "program", "bank", "bank_lsb")}
        out["drums"] = chosen["drum_kit"]
        out["drum_bank"] = chosen["drums"]
        bank = self.bank(chosen.get("bank_id"))
        if bank is not None:  # the bank it came from, by its content: what the sound picker knows a list by
            out.update(bank.describe(("soundfont", "id"), BANK_ID))
            if marked:
                out["mark"] = sound_mark(bank.soundfont, bank.sha256, chosen["name"], chosen["program"], chosen["bank"], chosen["drums"])
        return out

    def sounds(self, part: int, *, marked: bool = False) -> list[Point]:
        """The selection result from tick 0 and wherever it changes, including changes to the reason alone."""
        out: list[Point] = []
        for tick, selection in self.selections.get(part, [(0, None)]):
            _put(out, tick, self.sound(selection, marked=marked))
        return out

    def sound_fields(self, part: int, within: list[Stretch]) -> dict[str, list[Point]]:
        """The same results as individual fields for the performed read. A new preset ends a prior reason."""
        return {name: owned(points, within) for name, points in _over_time({}, self.sounds(part)).items()}

    def receivers(self, channels: Collection[int]) -> list[Point]:
        """The parts that receive any of ``channels`` (each counted over all of the synthesizer's), from tick 0 and at
        every tick they change, as a tuple of part indexes (empty: no part receives one there)."""
        changes = sorted({tick for points in self.reception.values() for tick, _ in points})
        out: list[Point] = []
        for tick in changes:
            parts = tuple(part for part, points in sorted(self.reception.items()) if value_at(points, tick) in channels)
            if not out or out[-1][1] != parts:
                out.append((tick, parts))
        return out or [(0, ())]

    def shown(self, part: int | None = None, *, within: list[Stretch] | None = None) -> dict[str, list[Point]]:
        """The values that the reads show, the AI's and the studio's alike, of a part or of the whole song (``part``
        None): those always shown (a part's ``TRACK_ALWAYS``, the song's ``SONG_ALWAYS``), the part an effect plays on
        (``PLAYS_ON``), and every other value the song moves from where the engine starts, set once or changing.
        ``within``: a part's values as a track's, only in the stretches it receives the track's channel (``owned``), and
        a value is shown when it moves there."""
        always = (lambda name: name.startswith(SONG_ALWAYS)) if part is None else (lambda name: name in TRACK_ALWAYS)
        # an effect's part is told from "off", not from where the engine starts it
        return self._selected(part, lambda name, points, first: always(name) or _moves(points, NO_TARGET if name in PLAYS_ON else first), within)

    def moved(self, part: int | None = None) -> list[str]:
        """The values the song moves from where the engine starts, at any point: a part's, or the song-wide ones."""
        return list(self._selected(part, lambda _, points, first: _moves(points, first)))

    def _selected(self, part: int | None, keep: Callable[[str, list[Point], Any], bool], within: list[Stretch] | None = None) -> dict[str, list[Point]]:
        """The series of a part, or the song-wide ones (``part`` None), that ``keep`` takes, given each one's name,
        points (``within`` those stretches only) and the value the engine starts it with (None when it starts without
        it)."""
        points, start = (self.song, self.song_start) if part is None else (self.parts.get(part, {}), self.part_start.get(part, {}))
        out: dict[str, list[Point]] = {}
        for name, values in points.items():
            values = values if within is None else owned(values, within)
            if keep(name, values, start.get(name)):
                out[name] = values
        return out


Stretch = tuple[int, int]  # [start, end) ticks: where a part receives a track's channel (``bandroom.core.views.track_held``)


def owned(points: list[Point], stretches: list[Stretch]) -> list[Point]:
    """A part's series as a track's: within each stretch where the part receives the track's channel, the value held
    at the stretch's start (it is the track's from there, even when it is the value held before) and each change inside
    it; nothing outside them, where the part's values are its own and not the track's. Both reads take this one
    projection."""
    out: list[Point] = []
    for start, end in stretches:
        out.append((start, value_at(points, start)))
        out.extend(point for point in points if start < point[0] < end)
    return out


def _moves(points: list[Point], first: Any) -> bool:
    """Whether a series holds, at any point, another value than the one the engine starts it with."""
    return any(value != first for _, value in points)


_SERIES: dict[str, HeldSeries] = {}


def series(held: Held) -> HeldSeries:
    """The held values of a performance as series."""
    key = str(held.performance)
    kept = _SERIES.get(key)
    if kept is not None and kept.held.groups is held.groups:
        return kept
    first_song, first_parts = held.start or ({}, {})
    song_values = partial(_song_values, parts=len(first_parts))
    song_start = song_values(first_song) if first_song else {}
    song = _over_time(song_start, _rows([(tick, song) for tick, song, _ in held.groups], song_values))
    parts: dict[int, dict[str, list[Point]]] = {}
    selections: dict[int, list[Point]] = {}
    reception: dict[int, list[Point]] = {}
    part_start: dict[int, dict[str, Any]] = {}
    for index in sorted({*first_parts, *(i for _, _, states in held.groups for i in states)}):
        states = [(tick, states[index]) for tick, _, states in held.groups if index in states]
        first = first_parts.get(index)
        part_start[index] = _part_values(first) if first is not None else {}
        parts[index] = _over_time(part_start[index], _rows(states, _part_values))
        receives = {_RECEIVES: first["receives"]} if first is not None else {}
        reception[index] = _over_time(receives, _rows(states, lambda state: {_RECEIVES: state["receives"]})).get(_RECEIVES, [(0, None)])
        made: list[Point] = [(0, None)]
        for selection in held.selections:  # the last one made on each tick; one made before the first message at 0
            if selection.part == index:
                _put(made, max(selection.tick, 0), selection)
        selections[index] = made
    end = held.groups[-1][0] if held.groups else 0
    made_series = HeldSeries(held, song, parts, selections, reception, song_start, part_start, end)
    _SERIES.clear()  # one performance's series at a time: the one the song plays now
    _SERIES[key] = made_series
    return made_series


_RECEIVES = "receives"  # a part's receive channel: its reception (``HeldSeries.receivers``), not a value it shows


def _rows(states: list[tuple[int, Any]], values_of: Callable[[Any], dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Each group's values, from its state (a state the group left as it was is the row before's object: read once)."""
    out: list[tuple[int, dict[str, Any]]] = []
    last: Any = None
    for tick, state in states:
        out.append((tick, out[-1][1] if out and state is last else values_of(state)))
        last = state
    return out


def _over_time(start: dict[str, Any], rows: list[tuple[int, dict[str, Any]]]) -> dict[str, list[Point]]:
    """Each value as a series: from tick 0 with what the engine starts with (None for a value it starts without),
    then at the tick of each group after which it holds another value; None from the group after which it no longer
    holds it. A value a group gives on tick 0 is the one held at tick 0."""
    out: dict[str, list[Point]] = {name: [(0, value)] for name, value in start.items()}
    last = start
    for tick, values in rows:
        if values is last:
            continue
        for name, value in values.items():
            if name not in out:
                out[name] = [(0, None)]
            if value != last.get(name, _ABSENT):
                _put(out[name], tick, value)
        for name in last.keys() - values.keys():  # a value the part no longer holds (a drum key's, once it is not a drum part)
            _put(out[name], tick, None)
        last = values
    return out


_ABSENT = object()


def _put(points: list[Point], tick: int, value: Any) -> None:
    """A series' value from ``tick`` on: it replaces a value given on the same tick, and is no change where it is the
    value already held."""
    if points and points[-1][0] == tick:
        points.pop()
    if not points or points[-1][1] != value:
        points.append((tick, value))


def _number(value: Any) -> Any:
    return int(value) if isinstance(value, bool) else value


def _part_values(state: dict[str, Any]) -> dict[str, Any]:
    """A part's held values, its key values named as drum numbers while it is a drum part."""
    drums = state["rhythmic"]
    out: dict[str, Any] = {
        curve_name(CONTROLLER, number, drums=drums): round(value, 3) for number, value in enumerate(state["controllers"]) if number not in RESERVED
    }
    out[curve_name(BEND, None, drums=drums)] = round(state["bend"], 3)
    out[BEND_RANGE] = state["bend_range"]
    out[curve_name(PRESSURE, None, drums=drums)] = state["pressure"]
    for key, value in enumerate(state["key_pressures"]):
        out[curve_name(KEY_PRESSURE, key, drums=drums)] = value
    for key, value in enumerate(state.get("key_bends") or ()):  # a key's own bend, while it is not the channel's
        if (own := round(value, 3)) != out[curve_name(BEND, None, drums=drums)]:
            out[curve_name(KEY_BEND, key, drums=drums)] = own
    out.update({name: _number(value) for name, value in state["parameters"].items()})
    out.update({f"custom_vibrato {name}": round(value, 4) for name, value in state["custom_vibrato"].items()})
    out["scale_tuning"] = tuple(state["scale_tuning"])
    out.update(_matrix(tuple(state["matrix"]["depths"])))
    out["matrix system"] = state["matrix"]["system"]
    out.update({f"generator {name} moved by": value for name, value in (state.get("generator_offsets") or {}).items()})
    out.update({f"generator {name}": value for name, value in (state.get("generator_values") or {}).items()})
    for key, fields in enumerate(state.get("drum_keys") or ()):
        out.update({f"drum {key} {name}": _number(value) for name, value in fields.items()})
    out.update(_own_settings(state))
    return out


# What a part's own synthesizer setting is while it follows the song's: a value it holds, unlike None in a series.
SONGS = "the song's"


def _own_settings(state: dict[str, Any]) -> dict[str, Any]:
    """The synthesizer's own settings of a part or of the song, as it holds them, by the song's names for them."""
    return {f"{SYNTHESIZER}{name}": SONGS if value is None else _number(value) for name, value in state.get("synthesizer", {}).items()}


@lru_cache(maxsize=64)
def _matrix(depths: tuple[int, ...]) -> dict[str, Any]:
    """How far each controller moves each destination of the sound, by the names a track's part settings have and in
    their units, whichever system's message set it (GS and XG count alike). A bend's pitch is the bend range."""
    names = [f"{source}_to_{destination}" for source in CONTROL_SOURCES for destination in CONTROL_DESTINATIONS]
    return {f"matrix {name}": depth - PART_SETTINGS[name].offset for name, depth in zip(names, depths, strict=True) if name in PART_SETTINGS}


# The effects whose settings depend on their type, by the engine run's name for each block.
_TYPED = {"gsInsertion": GS_INSERTION, "xgReverb": XG_REVERB, "xgChorus": XG_CHORUS, "xgVariation": XG_VARIATION}
_NOT_SENT = 255  # the GS insertion effect's record of a parameter no message set since its type was chosen


def _sends_reach(song: dict[str, Any]) -> dict[str, str]:
    """What each send reaches (``SEND_REACHES``), from what the engine holds: which effects it runs, whether its XG
    variation effect is connected as an insertion one, and the song's gain for the send."""
    third = NOTHING if song["effects"]["xgVariation"]["insertionMode"] else XG_VARIATION
    reached = {
        "gs": {"reverb": ("reverb", "reverb_gain"), "chorus": ("chorus", "chorus_gain"), "delay": ("delay", "delay_gain")},
        "xg": {"reverb": (XG_REVERB, "reverb_gain"), "chorus": (XG_CHORUS, "chorus_gain"), "delay": (third, "variation_gain")},
    }.get(song["effects_run"], {})
    return {name: reached[send][0] if send in reached and song["synthesizer"][reached[send][1]] != 0 else NOTHING for send, name in SEND_REACHES.items()}


def _song_values(song: dict[str, Any], parts: int) -> dict[str, Any]:
    """The song-wide values held, on an engine of so many ``parts``."""
    out: dict[str, Any] = {"system": song["system"], EFFECTS_RUN: song["effects_run"], **_sends_reach(song)}
    out.update({f"master {name}": _number(value) for name, value in song["master"].items()})
    for block, fields in song["effects"].items():
        if block in _TYPED:
            out.update(_typed_values(_TYPED[block], fields, parts))
        elif isinstance(fields, list):
            for name, insertion in zip(XG_INSERTIONS, fields, strict=True):
                out.update(_typed_values(name, insertion, parts))
        else:
            out.update({f"{block} {name}": tuple(value) if isinstance(value, list) else _number(value) for name, value in fields.items()})
    for program, keys in song["tunings"].items():
        out.update({f"key_tuning {program} {key}": round(pitch, 4) for key, pitch in keys.items()})
    for number, kit in enumerate(song["user_drum_sets"], 1):
        for state, keys in kit.items():
            out.update({f"user_drum_set {number} {key} {state}": {name: fields[known] for name, known in _USER_KEY.items()} for key, fields in keys.items()})
    out.update(_own_settings(song))
    return out


def _typed_values(block: str, held: dict[str, Any], parts: int) -> dict[str, Any]:
    """What an effect with types holds, by the names and values the song sets it with: its type, the type that runs in
    its place where the engine has none for it ("type run"), the running type's parameters as its processor plays
    them, what it has whatever its type, and which of the engine's ``parts`` it plays on, by its index as the reads give
    the parts (``NO_TARGET`` for none). A type Bandroom has no name for is its number. Kept apart from these, what the
    GS insertion effect was only sent: a parameter's byte its processor did not take ("<name> received"; by its number,
    from 1, where the running type has no such setting), and the value each of its control sources last had."""
    kind, running = type_numbered(block, held["type"]), type_numbered(block, held["runs"])
    out: dict[str, Any] = {"type": kind.name if kind else held["type"]}
    if held["runs"] != held["type"]:
        out["type run"] = running.name if running else held["runs"]
    named = {parameter.slot: (name, parameter) for name, parameter in running.parameters.items()} if running else {}
    out.update({name: parameter.value(held["params"][slot]) for slot, (name, parameter) in named.items()})
    for slot, sent in enumerate(held.get("received", ())):
        if sent != _NOT_SENT and (slot not in named or sent != held["params"][slot]):
            out[f"{named[slot][0] if slot in named else f'parameter {slot + 1}'} received"] = sent
    out.update({f"control{number}_value": value for number, value in enumerate(held.get("controlValues", ()), 1)})
    for name, known in ENGINE_FIELDS[block].items():
        if name == "connection":  # the engine keeps it as whether it is an insertion's
            out[name] = "insertion" if held["insertionMode"] else "system"
        else:
            out[name] = FIELDS[block][name].value_of([int(held[known])])
    if block in TARGETS:
        # the variation effect connected as a system one plays on no part, whatever number it holds
        out["part"] = held[PART_NUMBER] if held.get("insertionMode", True) and held[PART_NUMBER] < parts else NO_TARGET
    return {f"{block} {name}": value for name, value in out.items()}


# The settings of a user drum set's key by the names an entry sets them with, each with the engine's name for it.
_USER_KEY = {
    "source_map": "sourceDrumSet", "source_program": "program", "source_key": "sourceNoteNumber", "pitch": "pitchCoarse", "level": "level", "pan": "pan",
    "to_reverb": "reverbSend", "to_chorus": "chorusSend", "to_delay": "variationSend", "assign_group": "assignGroup", "note_off": "rxNoteOff", "note_on": "rxNoteOn",
}  # fmt: skip
