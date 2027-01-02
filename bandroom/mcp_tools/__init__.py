"""MCP tools. ``BandroomServer.call_tool`` admits each call to a known tool (``Admission``), identifies the caller
once per call, and ``Calls.answer`` finishes every answer, failure or not; the tool checks its input and calls core.

The protocol itself is the Node host's (``src/mcp.mts``): it hands each call here with its arguments as the client
wrote them, read by Python's JSON reader (``bandroom.server``), and sends back what ``call_tool`` answers. A tool is
registered with its title, description and signature (``BandroomServer.add_tool``): its JSON schema, how its argument values
are read and how a refusal names what an argument takes are one reading of that signature (``ToolArguments``,
``Takes``). A tool that waits on the host (an engine run, the person's answer, a studio page) is a coroutine, and so is
every call."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import json
import logging
import math
import types
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
from time import monotonic
from typing import Annotated, Any, Literal, Union, get_args, get_origin, get_type_hints

from bandroom import host, works
from bandroom.imports import import_file
from bandroom.core import tagging, tags, views
from bandroom.core.answers import answer_text, write_answer
from bandroom.core.checks import SHOWN, midi_checks
from bandroom.core.events import EventStore
from bandroom.core import history as song_history
from bandroom.core.exports import call_deadline, export_project
from bandroom.core.project import MAIN_APP
from bandroom.manuals import guide_path, manual as project_manual, overview
from bandroom.core.selection import load_selection
from bandroom.core.sounds import matching, sound_list
from bandroom.core.tool_input import check_argument_names, supplied
from bandroom.core.resources import voices_view
from bandroom.core import singing
from bandroom.core.events import utc_now
from bandroom.core.inputs import track_named
from bandroom.core.rules import require_sings, require_unlocked
from bandroom.core.vocals import CLAIM_SECONDS, CLAIMED, FINISHED, WITHDRAWN, Work, request_state
from bandroom.engine import ask_sing, checked, held as engine_held, observe_resources, performance, render_evidence, sing_step, sing_steps, sound_keys, work_read
from bandroom.engine import analysis, vocal
from bandroom.soundfont import request_sounds, set_general_midi, soundfont_digest, soundfont_folder, soundfont_sounds, soundfont_list
from bandroom.core.tracks import create_track as add_track
from bandroom.core.tracks import delete_track as remove_track
from bandroom.core.tracks import patch_midi as patch_items
from bandroom.core.tracks import set_track as change_track
from bandroom.core.expression import COLOR as COLOR_MIX, CURVES as EXPRESSION_LINES, LEVELS as EXPRESSION_LEVELS, SOUNDS as EXPRESSION_SOUNDS, TIMING, VIBRATO, Range
from bandroom.core.guide_expression import reads_held, resolved
from bandroom.core.layout import song_layout
from bandroom.core.lookup import BLOCKS, block_guide
from bandroom.core.lyrics import VOCAL_MIX
from bandroom.core.state import (
    CLIPS_WRITTEN, EFFECTS_SET, EXPRESSION_WRITTEN, INSTRUMENT, LYRICS_WRITTEN, NEW_SONG, SONG_INFO_SET, SONG_UNSETTABLE, STRUCTURE_SET, TRACK_UNSETTABLE, TUNING_SETTINGS,
    VOCAL, VOCAL_SETTINGS, agents, work_locked,
)
from bandroom.core.rules import CHANNEL_CONTROLLERS, MODE_MESSAGES, SEQUENCE_NUMBERS, SMPTE_RATES
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, MAX_BEND_RANGE
from bandroom.dsl.compile_notes import MIN_VELOCITY
from bandroom.dsl.parse import PPQ
from bandroom.errors import BandroomError, require
from bandroom.export.automation import TEXT_KINDS
from bandroom.export.effect_types import TYPED_BLOCKS
from bandroom.export.effects import FIELDS, SETTINGS
from bandroom.export.mix import MIX_LEVELS
from bandroom.export.system_exclusive import RESET_MESSAGES
from bandroom.jsonutil import base64_text, either, json_number
from bandroom import listening
from bandroom.listening import GIVEN, Output, common_output
from bandroom.midi.numbers import BYTE_MAX, CENTER_14_BIT, CENTER_7_BIT, CHANNELS, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTE_VALUES, PORTS
from bandroom.workspace import (
    COMMAND, MAIN_AGENT_ID, Workspace, keep_seen, last_seen, project_made_in, seen_revisions,
)

# How the tool sing waits for a studio page: how many times its request is decided again while the song moves on, how
# often it looks at the request, and how long before the call's deadline it stops looking.
SING_TRIES = 3
SING_POLL_S = 0.5
SING_RESERVE_S = 2.0
HELD_TRIES = 3  # how many times what the guide plays is read again for a write while the song moves on


class _SongMoved(Exception):
    """The song a write was decided from is not the one it would be recorded in."""


@dataclass(frozen=True)
class SongRead:
    """A join or summary can confirm the selected work, unless it is a reference read."""

    said: dict[str, Any]


class Calls:
    """Who makes each call to this server, and what every answer ends with. Every call is made as the main agent
    (``workspace.MAIN_AGENT_ID``): Bandroom does not tell AI apps apart. ``ws``: the folder this server was started in,
    with the project it holds (none when it held no project then: ``bandroom.server``)."""

    def __init__(self, store: EventStore, ws: Workspace) -> None:
        self.store, self.ws = store, ws
        self._calling: contextvars.ContextVar[tuple[str, float]] = contextvars.ContextVar("calling")
        self.analysis = analysis.Analysis(ws)
        self.target: works.WorkFile | None = None
        self.selection: Literal["automatic", "pending", "confirmed"] = "automatic"

    def identify(self) -> tuple[str | None, BandroomError | None]:
        """The calling agent, or why there is none: told after the call's name and arguments are checked, so a call
        that is wrong in itself is told that first. In a folder that held no project when this server was set up, no
        call is made: why there is none is told (``workspace.project_made_in``: none there yet, with the command that
        makes one, or another folder at its path now), and a project made in that folder since is opened for the next
        call (``bandroom.server``), never in the middle of one. The folder must still hold the project this server
        opened (``EventStore.project_here``): in a folder that holds another project now, no call is made
        (PROJECT_REPLACED)."""
        try:
            if self.ws.project is None:
                project_made_in(self.ws)
                raise BandroomError("NOT_A_PROJECT", f"The project in {self.ws.root} was made while this call was taken",
                                    where=str(self.ws.root), hint="Make the call again: it is then made in that project.")
            self.store.project_here()
            return MAIN_AGENT_ID, None
        except BandroomError as exc:
            return None, exc
        except Exception as exc:
            logging.getLogger(__name__).error("Identifying the caller failed", exc_info=exc)
            return None, _unexpected("Identifying the caller")

    @contextmanager
    def made_by(self, agent: str, deadline: float) -> Iterator[None]:
        entered = self._calling.set((agent, deadline))
        try:
            yield
        finally:
            self._calling.reset(entered)

    def caller(self) -> str:
        """The agent making the current call."""
        return self._calling.get()[0]

    def deadline(self) -> float:
        """When the engine's work for the current call must be done (``exports.call_deadline``)."""
        return self._calling.get()[1]

    def source(self) -> works.WorkFile:
        """Save and copy use the same checked target as song operations, including the sole-work case."""
        self.store.latest_revision()
        assert self.store.work is not None
        return self.store.work

    def context(self) -> str:
        """The initial queue shares the sole work binding. Explicit selection and confirmation each change its basis.
        Once bound, the file and identity in target are checked even while the selection remains automatic."""
        if self.selection == "automatic":
            return ""
        assert self.target is not None
        return self.target.id if self.selection == "confirmed" else "?" + self.target.id

    def answer(self, agent: str | None, body: dict[str, Any], *, is_error: bool = False, output: Output | None = None,
               work: works.WorkFile | None = None) -> dict[str, Any]:
        """News follows the work of this answer. Only a successfully made answer advances its cursor."""
        def made_of(told: dict[str, Any]) -> dict[str, Any]:
            if output is None:
                return _answer(told, is_error=is_error)
            return output.release(lambda: _answer({**told, "given": GIVEN}, audio=output.wav))

        if agent is None or work is None:
            return made_of(body)
        made = None
        telling = False
        try:
            with seen_revisions(self.ws) as seen, self.store.expecting(work.id, file=work.file):
                since = last_seen(seen, agent, work.id)
                state = self.store.state
                others = song_history.changes_by_others(self.store, agent, since, state) if since is not None else None
                telling = True
                made = made_of({**body, "changes_by_others": {**others, "file": work.file}} if others else body)
                keep_seen(self.ws, seen, agent, work.id, state["revision"])
        except Exception as exc:
            if telling and made is None:
                raise  # serializing or releasing the answer itself failed
            logging.getLogger(__name__).error("What %s has seen could not be read or kept", agent, exc_info=exc)
        return made if made is not None else made_of(body)


def register_tools(mcp: BandroomServer, store: EventStore, ws: Workspace) -> None:
    """The tools of the project ``ws`` holds, every call made as the main agent (``Calls``)."""

    calls = mcp.calls = Calls(store, ws)
    caller = calls.caller

    def tool(title: str, description: str, *, additive: bool = False) -> Callable[[Callable[..., Any]], Any]:
        def register(fn: Callable[..., Any]) -> Any:
            mcp.add_tool(fn, title=title, description=description, additive=additive)
            return fn

        return register

    @tool(
        "Check the work and your role",
        "Confirm who you are in this project (agent id and role) and get a short summary of the song, with its work "
        "(work: its file, id, creation time and origin). Call this first."
    )
    def join(file: str | None = None) -> SongRead:
        agent_id = caller()
        state = store.state
        assert store.work is not None  # the work this state was read from
        body = agents(state).get(agent_id, {})
        return SongRead({"project": ws.root.name, "work_locked": work_locked(state), "agent_id": agent_id, "role": body.get("role"), "song": views.song_brief(state, song_layout(state)), "work": store.work.to_dict()})

    @tool(
        "Read the song",
        "Read the song. detail='summary' (default): the opening tempo, key and time signature, the sections in order with the song bar each starts at, tracks in order (each instrument track's "
        "instrument, each vocal track's kind) and owners, agents and counts, with the project, file, work identity (work) and work_locked. "
        "After open_work, omit file to confirm the selection with join or this summary before editing. "
        "detail='song': song info including starting_values, section names, chords, effects and the library, every vocal track's lyrics with how its fit stands, "
        "and what the song keeps but does not play (not_played). "
        "detail='track': one track whole, with where its MIDI goes (port, channel) and which tracks share it (shares_channel), its style, mix, settings, the sections it plays and what it keeps but does not play; a vocal track's "
        "owner, mix and what sings it (needs track). "
        "detail='section': one section as written: its id (its own through any new name), bars, time signatures, tempo, key, transpose, marker, chords and clips (needs section). "
        "detail='notes': the notes of the clip of one track in one section that start on its bars and beats, as written (needs section and track). "
        "detail='clip': that clip exactly as written, with note lyrics, release velocities and automation, and the part of it kept but not played (not_played); "
        "edit it and send it back with write_clips (the kept part stays as it is). A section left out of the song keeps its clips, and they can be read here. "
        "detail='performed': what plays over song bars (needs bars, '9' or '9-12'): each bar's written address, transition, time signature, seconds, "
        "tempo and key, and what the synthesizer holds: the system, which effects it runs and how they are set, and each track's sound and values. The first bar gives every value, "
        "a later bar what changed; a value that moves inside a bar is [position, value] from the bar's start. Beside the bars: channels (every port and channel each track sends to, with the synthesizer's part it is), "
        "synthesizer_settings (the ones that hold over the whole song; one an entry changes is among the bars), "
        "soundfont_differences (requested and selected soundfonts where they differ, null for unconfirmed), "
        "user_drum_keys (where each struck key of a GS user drum set came from, by track) and lacking (sounds whose soundfont cannot be played, and whose notes need them: needed_by, null when the engine could not tell). With track, or conductor=true for the song's own MIDI track: written, the items written there, each with the target patch_midi takes, what it holds and where it plays, with the items around those bars "
        "and those kept but not played (out_of_song); sent, MIDI and meta events from that editing part or the song in file order, each with its source, and the file track ending shared by its parts; "
        "and beside, what only Bandroom's synthesizer takes there (get_guide('performed')). "
        "detail='lyrics': a vocal track whole (needs track): text, language, marks, what sings it as set_track takes it, owner, how its fit stands (state: current, stale or none) "
        "and its guide (the instrument track the fit follows), and, when current, each syllable with its notes and where it is sung; with a voice or "
        "vocoder, what is known of them in resources/ (resources); its mix; and its line, the studio's render of the whole track: rendered (it keeps one, "
        "and plays it whatever changed since: words, fit, voice, notes or tempo), none, or unreadable; the render it plays (current: its place, and given: the voice, "
        "vocoder (null for a Classic voicebank's), methods and color it was made with, the engine's remarks, each phoneme with its time and pitch as the engine's score had them, and "
        "the expression it was sung with and what the engine made of it, not what is heard, or given_unavailable: why that could not be read); the newest sing request and its last step (request); "
        "apart from what it needs before it can be rendered (needs: fit, voice, vocoder). expression: what is written now for each note sung, whatever the render was sung with, "
        "for notes not sung now (not_sung, with the key that takes it away), and what of it the voice does not take (not_taken). With bars, only the syllables, notes and phonemes that start in them. "
        "detail='melody': the notes an instrument track plays, with their velocities, numbered in the order it plays them over the whole song, with the melody identity a fit is "
        "written with and what the vocal tracks that follow it sing on them (needs track; get_guide('lyrics'))."
    )
    async def get_state(
        detail: Literal[tuple(_GET_STATE)] = "summary",  # type: ignore[valid-type]
        section: str | None = None,
        track: str | None = None,
        bars: str | None = None,
        conductor: bool | None = None,
        file: str | None = None,
    ) -> dict[str, Any] | SongRead:
        given = {"section": section, "track": track, "bars": bars, "conductor": conductor}
        view, takes, reads = _GET_STATE[detail]
        for name, value in given.items():
            if value is None and name in takes:
                raise BandroomError(
                    "BAD_ARGUMENT", f"detail='{detail}' needs {name}", where=name, hint=_NEEDED_HINTS.get(name, "Use a name from the song's sections or tracks.")
                )
            if value is not None and name not in (*takes, *_MAY_TAKE.get(detail, ())):
                others = ", ".join(f"detail='{d}'" for d, (_, its, _) in _GET_STATE.items() if name in (*its, *_MAY_TAKE.get(d, ())))
                raise BandroomError(
                    "BAD_ARGUMENT",
                    f"detail='{detail}' takes no {name}",
                    where=name,
                    hint=f"Leave {name} out, or use a detail that takes it: {others}.",
                )
        state = store.state  # one read: a performed read's held values are of this state's performance
        named = [given[name] for name in takes]
        if reads == _HELD:
            return view(state, await engine_held(ws, state, deadline=calls.deadline()), *named, track=track, conductor=bool(conductor))
        if reads == _RESOURCES:  # resources/ read only if the view needs it: a vocal track that names a voice or vocoder
            work: Work | BandroomError
            try:  # the work's rows are told with the state of the revision they were read at
                work = work_read(ws, store, calls.deadline())
                state = store.state_of(work.revision, work=work.work)
            except BandroomError as exc:  # a replaced folder too: the opened log's track, nothing of the folder's
                work = exc  # told as such, never as no line
            return view(state, *named, bars=bars, resources=functools.partial(observe_resources, ws, store, calls.deadline()), work=work,
                        evidence=functools.partial(render_evidence, ws, store, calls.deadline()))
        if detail == "summary":
            assert store.work is not None  # the work this state was read from
            return SongRead({**view(state), "project": ws.root.name, "work_locked": work_locked(state), "work": store.work.id, "file": store.work.file})
        return view(state, *named)

    @tool(
        "Edit song structure",
        "Edit the song's sections and their order. A section is a named run of bars the song plays once, with everything written in it: a passage that comes again is a section of its own, made as a copy. "
        "sections: rows with name and any of new_name, bars, written_bars, copy_of, copy_bars, copy_tracks, time_sig, time_sig_changes, metronome, bpm, key, tempo_map, key_changes, transpose, marker, chords or unset; only what a row gives changes. "
        "order: the whole playing order, section names, each once, new ones included. "
        "copy_of makes the new section from another as it was before the call: its form, chords, marks, clips and what the tracks and the song place there, and the words and expression vocal tracks sing there; "
        "time_sig_changes is the whole list of the bars that play; a change kept past them stays unless the list gives its bar anew (another time_sig, or null to take that one away). "
        "copy_bars ([5, 8]) takes a range of its bars, copy_tracks only those tracks. From then on the two are edited apart. A copy that would write in a track you may not write is refused whole; copy_tracks can leave it out. What is copied of a vocal track and not sung there is kept and told in warnings. "
        "bars is how much of the section plays, written_bars how much is written; lowering only bars keeps the rest, silent, and the tempo and curves of what still plays. "
        "Vocal tracks are fitted to a whole melody: changing the notes a guide plays, or their order, can leave a fit stale (lyrics_stale) and expression unsung (expression.not_sung counts it). "
        "If new time signatures would lose written positions, the error lists what and the time_sig_resolution choices that can run, if any. "
        "Extending an imported sequence fills out its short file_stop bar and keeps its track ends. Read the structure guide and use get_state detail='section' to read back edits. Main agent only."
    )
    def set_structure(
        sections: list[dict[str, Any]] | None = None,
        order: list[str] | None = None,
        time_sig_resolution: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        given = {"sections": sections, "order": order, "time_sig_resolution": time_sig_resolution}
        return write_answer(store.append(caller(), STRUCTURE_SET, supplied(given)))

    @tool(
        "Edit song info",
        "Change the song's title, bpm, key, time_sig or MIDI metadata. Give only what should change. "
        "bpm and key are fallbacks where sections supply no value. time_sig is the default for new sections. "
        "The reply shows how the song opens and starting_values shows the stored bpm, key and time_sig. "
        f"Also written into the MIDI file: copyright (text), sequence_number ({SEQUENCE_NUMBERS[0]}-{SEQUENCE_NUMBERS[1]}), smpte_offset (where the song starts on an SMPTE clock: "
        f"{{'frame_rate': {'|'.join(map(str, SMPTE_RATES))}, 'hours', 'minutes', 'seconds', 'frames', 'fractional_frames'}}), metronome (what the time signature events say of the click, {{'clocks_per_click': 24, 'notated_32nds_per_quarter': 8}}; a section may say its own), and the whole lists of "
        "markers, cue_points and texts, each [{'section': 'A', 'bar': 1, 'beat': 1, 'tick': 0, 'text': '...'}]. Everything in a list is placed in a section: its name and the bar counted in it; beat and tick are optional, and so is tick_order "
        "(a whole number, 0 when left out: of what is sent at one tick, lower goes first). The entries may come in any order; an empty list removes them; a section marker defaults to the section name, with marker to change its text or omit it using an empty string. "
        "system_exclusive: the whole list of what the song sends to the whole synthesizer, before the channel messages at its place: "
        f"{{'section': 'A', 'bar': 1, 'message': 'gs_reset'}} (a reset message, {either(tuple(RESET_MESSAGES))}: it chooses the system the synthesizer plays in and undoes what was sent before it, so put it first at the song's start); "
        "{'section': 'B', 'bar': 1, 'effects': {...}} (effects from there on, as set_effects takes them); 'synthesizer': {...} (Bandroom's own settings, as synthesizer below, from there on); 'master' (volume, balance and tuning of everything), "
        "'key_tuning' (the pitch of single keys of a program) or 'user_drum_set' (a drum kit put together key by key), each described by get_guide(block=its name); or "
        "'data': [65, 16, 66, ...] (the bytes between F0 and F7, the manufacturer ID first, each " f"{DATA_BYTE_MIN}-{DATA_BYTE_MAX}" "). An entry goes to MIDI port 1, or to the port it gives ('port': 2). An empty list removes them. "
        "sequencer_specific: the whole list of sequencer-specific meta events, [{'section': 'A', 'bar': 1, 'data': [0, 0, 65, ...]}] (a manufacturer ID first, each byte 0-" f"{BYTE_MAX}" "). "
        "file_events gives the whole list of raw meta events or file packets, including events at the section end. See get_guide('tools'). "
        f"channel_prefixes: the whole list of MIDI channel prefixes (FF 20), [{{'section': 'A', 'bar': 1, 'channel': 3}}] (1-{CHANNELS}, of port 1 unless 'port' names another): the texts and other events with no channel after one in the same MIDI track are about that channel, until a channel message or another prefix. "
        "track_end: where the file's first track, the song's own, ends, {'section': 'B', 'bar': 9}: any place, or a section's end (the bar after its last); left out, where the song ends. It is not how long the song plays. "
        "synthesizer: settings of Bandroom's own synthesizer that no MIDI message carries, for the whole song, such as {'gain': 0.8} (get_guide(block='synthesizer')); "
        "null for one returns it to the synthesizer's own. "
        "A whole list replaces its playing entries; entries listed in not_played stay. "
        f"unset: names of {either(SONG_UNSETTABLE)} to take away, or of a list to take away whole, what is kept included. Main agent only."
    )
    def set_song_info(
        title: str | None = None,
        key: str | None = None,
        time_sig: str | None = None,
        bpm: float | None = None,
        copyright: str | None = None,
        sequence_number: int | None = None,
        smpte_offset: dict[str, Any] | None = None,
        metronome: dict[str, int] | None = None,
        track_end: dict[str, Any] | None = None,
        markers: list[dict[str, Any]] | None = None,
        cue_points: list[dict[str, Any]] | None = None,
        texts: list[dict[str, Any]] | None = None,
        system_exclusive: list[dict[str, Any]] | None = None,
        sequencer_specific: list[dict[str, Any]] | None = None,
        channel_prefixes: list[dict[str, Any]] | None = None,
        file_events: list[dict[str, Any]] | None = None,
        synthesizer: dict[str, Any] | None = None,
        unset: list[str] | None = None,
    ) -> dict[str, Any]:
        given = {
            "title": title, "key": key, "time_sig": time_sig, "bpm": bpm,
            "copyright": copyright, "sequence_number": sequence_number, "smpte_offset": smpte_offset,
            "metronome": metronome, "track_end": track_end, "markers": markers, "cue_points": cue_points, "texts": texts, "system_exclusive": system_exclusive,
            "sequencer_specific": sequencer_specific, "channel_prefixes": channel_prefixes, "file_events": file_events, "synthesizer": synthesizer, "unset": unset,
        }
        return write_answer(store.append(caller(), SONG_INFO_SET, supplied(given)))

    @tool(
        "Change song effects",
        "Choose the effects the song starts with. Give only what should change. In every system but XG the synthesizer runs the Roland GS ones: "
        "reverb, chorus and delay (tracks, vocal ones too, send into them with their mix settings), eq, and gs_insertion for the tracks whose gs.efx is on. "
        "After an xg_on reset (set_song_info) it runs the Yamaha XG ones alone: xg_reverb, xg_chorus, xg_variation, xg_insertion1, xg_insertion2, xg_insertion3 and xg_insertion4; "
        "the delay send then goes to xg_variation, only while its connection is 'system'. "
        "What is set for the others stays set and is not heard. "
        f"reverb: {{'type': {_choices('reverb', 'type')}, 'time': {_span('reverb', 'time')} (length), 'level': {_span('reverb', 'level')}, "
        f"'character': {_span('reverb', 'character')}, 'damping': {_span('reverb', 'damping')} (higher is darker), {_spans('reverb', 'pre_delay', 'delay_feedback')}}}. "
        f"chorus: {{'type': {_choices('chorus', 'type')}, "
        f"{_spans('chorus', 'level', 'rate', 'depth', 'feedback', 'delay', 'to_reverb', 'to_delay')}, 'damping': {_span('chorus', 'damping')}}}. "
        f"delay: {{'type': {_choices('delay', 'type')}, 'time': {_span('delay', 'time')} (0.1 ms to 1 s), "
        f"{_spans('delay', 'left_ratio', 'right_ratio')} (24ths of time), {_spans('delay', 'center_level', 'left_level', 'right_level', 'level', 'to_reverb')}, "
        f"'feedback': {_span('delay', 'feedback')}, 'damping': {_span('delay', 'damping')}}}. eq: {{'low_frequency': {_choices('eq', 'low_frequency')}, 'low_gain': {_span('eq', 'low_gain')} (dB), "
        f"'high_frequency': {_choices('eq', 'high_frequency')}, 'high_gain': {_span('eq', 'high_gain')}}}; it shapes the tracks whose gs.eq is on (the default). "
        "A type of these brings its own values for every setting you have not set yourself; settings you set stay when the type changes. reverb type spessa1 is "
        "this synthesizer's own: no file carries that choice, only the settings beside it. "
        "gs_insertion and the xg_ effects take {'type': a name, 'parameters': {that type's own, by name}} and what the block has whatever its type: gs_insertion "
        f"{_fields('gs_insertion')}; xg_reverb {_fields('xg_reverb')}; xg_chorus {_fields('xg_chorus')}; xg_variation {_fields('xg_variation')}; "
        "xg_variation (connection 'insertion') and each xg_insertion also 'track', the name of the one track it plays on (naming it needs no ownership; null for none). "
        "get_guide(block='gs_insertion') lists a block's types and the values its settings take, get_guide(block, type) a type's parameters. "
        "A new type drops the parameters of the type before it (parameters_gone in the answer) and keeps the rest. "
        "null for a setting returns it to the type's own value. unset: names of effects to return whole to the synthesizer's own (a GS synthesizer starts with hall2, chorus3, delay1 and a flat eq; get_state detail='performed' shows the studio's); "
        "settings given for it in the same call are applied after it is unset. To change an effect during the song, place it: set_song_info(system_exclusive=[{'section': 'B', 'bar': 1, 'effects': {...}}]). Main agent only."
    )
    def set_effects(
        reverb: dict[str, Any] | None = None,
        chorus: dict[str, Any] | None = None,
        delay: dict[str, Any] | None = None,
        eq: dict[str, Any] | None = None,
        gs_insertion: dict[str, Any] | None = None,
        xg_reverb: dict[str, Any] | None = None,
        xg_chorus: dict[str, Any] | None = None,
        xg_variation: dict[str, Any] | None = None,
        xg_insertion1: dict[str, Any] | None = None,
        xg_insertion2: dict[str, Any] | None = None,
        xg_insertion3: dict[str, Any] | None = None,
        xg_insertion4: dict[str, Any] | None = None,
        unset: list[str] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "reverb": reverb, "chorus": chorus, "delay": delay, "eq": eq, "gs_insertion": gs_insertion, "xg_reverb": xg_reverb,
            "xg_chorus": xg_chorus, "xg_variation": xg_variation, "xg_insertion1": xg_insertion1, "xg_insertion2": xg_insertion2,
            "xg_insertion3": xg_insertion3, "xg_insertion4": xg_insertion4, "unset": unset,
        }
        return write_answer(store.append(caller(), EFFECTS_SET, payload))

    @tool(
        "Add a track",
        "Add a track. track: its name, any text but empty and not another track's; a short one such as Piano, Drums or Lead Vocal is easiest to call it by. "
        f"kind: '{INSTRUMENT}' (the default) or '{VOCAL}'. A vocal track sings words (write_lyrics) with a voice in the studio: it takes only mix "
        "and what sings it, voice, voice_color, vocoder, pronunciation and lexicons (as set_track takes them), and starts muted until the person switches it on. "
        "An instrument track needs instrument: a program number (" f"{DATA_BYTE_MIN}-{DATA_BYTE_MAX}" ") or, from a General MIDI soundfont such as Bandroom's own, its exact General MIDI name ('Acoustic Grand Piano', 'Electric Bass (finger)', 'Cello'; "
        "get_guide('instruments') lists them), 'drums' for the drum kit, a sound's name from get_sounds, or the numbers to send: "
        "{'program': 0, 'bank': 121, 'bank_lsb': 1} (bank select MSB and LSB), {'program': 25, 'drums': true} for a drum kit (an XG device wants "
        "a drum bank too, such as 127, which can change the kit heard here: get_guide('instruments')). "
        f"port (1-{PORTS}) and channel (1-{CHANNELS} of that port): where the track's MIDI goes, kept until set_track changes it. Give them to choose, also a channel another track uses: the two then share its sound and settings. "
        "Left out, it takes a free channel, port by port, a drum kit channel 10 first and other instruments never by themselves (with only channel given, port 1). "
        "setup_channels: further channels that get the track's instrument, mix and settings at the start too, [{'channel': 2}, {'channel': 3, 'port': 2}]; its notes, curves and entries go there by naming them (write_clips, set_track). "
        "instrument_at_start: false for a track that sends no instrument and no default mix at its start and plays what its channel has there (default true). get_guide('channel') has them all. "
        "style: free text on how the track should be played, kept with the track (it does not change the sound). "
        f"mix: the track's own mix settings, any of {_mix_names()}, each {DATA_BYTE_MIN}-{DATA_BYTE_MAX} (pan 0 left, {CENTER_7_BIT} center, {DATA_BYTE_MAX} right; "
        "reverb, chorus and delay are how much it sends into the song's effects); "
        f"left out, the instrument's default is used (a vocal track's: see set_track). bend_range: how far pitch bends reach, in semitones (default {DEFAULT_BEND_RANGE}, 0 to {MAX_BEND_RANGE}; a fraction is sent as cents). "
        f"fine_tuning (cents, {_tuning_span('fine_tuning')}), coarse_tuning (semitones, {_tuning_span('coarse_tuning')}) and modulation_depth_range (semitones, the vibrato depth "
        "asked for at full modulation; the synthesizer decides how far the pitch moves) tune the track's channel. "
        "gs, xg: settings a Roland GS or Yamaha XG synthesizer keeps for the track's part (get_guide('channel'); every one: get_guide(block='gs'), 'xg'), e.g. gs "
        "{'scale_tuning': [0, -10, ...], 'efx': true}; on a drum track also which drum map (gs 'drum_map') or drum setup (xg 'part_mode') it plays as, which tracks naming the same one share. "
        "synthesizer: the track's settings of Bandroom's own synthesizer that no MIDI message carries, such as {'key_shift': 12} (get_guide(block='synthesizer')). "
        "program_name, device_name, midi_instrument_name, file_author, track_end: as set_track takes them. "
        "soundfont: play the instrument from this soundfont (its path from get_sounds) instead of the default one; the instrument is then "
        "that soundfont's sound of that name, or its sound at that program. Main agent only.",
        additive=True,
    )
    def create_track(
        track: str,
        kind: Literal[INSTRUMENT, VOCAL] = INSTRUMENT,  # type: ignore[valid-type]
        instrument: int | str | dict[str, Any] | None = None,
        port: int | None = None,
        channel: int | None = None,
        setup_channels: list[dict[str, Any]] | None = None,
        instrument_at_start: bool | None = None,
        style: str = "",
        mix: dict[str, Any] | None = None,
        bend_range: int | float | None = None,
        fine_tuning: int | float | None = None,
        coarse_tuning: int | float | None = None,
        modulation_depth_range: int | float | None = None,
        gs: dict[str, Any] | None = None,
        xg: dict[str, Any] | None = None,
        synthesizer: dict[str, Any] | None = None,
        program_name: str | None = None,
        device_name: str | None = None,
        midi_instrument_name: str | None = None,
        file_author: str | None = None,
        track_end: dict[str, Any] | None = None,
        soundfont: str | None = None,
        voice: str | None = None,
        voice_color: str | None = None,
        vocoder: str | None = None,
        pronunciation: dict[str, dict[str, str]] | None = None,
        lexicons: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        made = add_track(
            store, caller(), track, instrument, style, kind=kind, port=port, channel=channel, setup_channels=setup_channels, instrument_at_start=instrument_at_start,
            mix=mix, bend_range=bend_range, fine_tuning=fine_tuning, coarse_tuning=coarse_tuning,
            modulation_depth_range=modulation_depth_range, gs=gs, xg=xg, synthesizer=synthesizer, program_name=program_name, device_name=device_name,
            midi_instrument_name=midi_instrument_name, file_author=file_author, track_end=track_end, soundfont=soundfont, voice=voice, voice_color=voice_color,
            vocoder=vocoder, pronunciation=pronunciation, lexicons=lexicons, sounds=request_sounds(ws),
        )
        return made

    @tool(
        "Write notes and automation",
        "Write notes: one clip per section on one track; a clip replaces that track's earlier clip for the section, except the notes and points it "
        "keeps on bars or beats the section does not have now (not_played), which stay. "
        "clips: [{'section': 'A', 'kind': 'notes', 'notes': [{'position': '1:1:0', 'pitch': 'C4', 'duration': '4n', 'velocity': 90}]}]. "
        f"position is bar:beat:tick from the section start ({PPQ} ticks per quarter note); duration is 4n/8n/16n, dotted 4n., triplet 8t, or ticks; "
        f"velocity {MIN_VELOCITY}-{DATA_BYTE_MAX}; optional release_velocity and lyric (a note lyric: text the MIDI file carries on that note; words a voice sings are write_lyrics'). A clip may also hold automation, each a list of curves: controllers, bend, pressure, "
        "key_pressure (per pitch), key_bend (per pitch: one key's own pitch curve, within the bend_range in force there, as bend; only Bandroom's synthesizer plays it, no MIDI file carries it) "
        "and parameters (NRPN values; 'fine': true on a curve sends the LSB with every value) (get_guide('automation')); unset: names of those fields to take away whole, kept points included. "
        "A note and a curve go to the track's channel, or to the one they name: 'channel': 2, with 'port' when it is another (a guitar's strings bent apart: a channel each, and a bend curve for each). "
        "Nothing is written if any clip is wrong; the error says where. "
        "Only the track's owner may write: a new track is the main agent's, and the person can lock it in the studio (owner human) and unlock it again. Read get_guide('tools') for the full format and get_guide('performance') for optional timing and dynamics techniques."
    )
    def write_clips(track: str, clips: list[dict[str, Any]]) -> dict[str, Any]:
        return write_answer(store.append(caller(), CLIPS_WRITTEN, {"track": track, "clips": clips}))

    @tool(
        "Edit parts of the MIDI",
        "Change, delete or copy written MIDI items where they are, and nothing else: notes, points of a clip's curves, entries of the lists a track or the song places in the sections, and tempo and key marks. "
        "edits: a list, made as one change, each one of {'change': target, 'set': {fields}}, {'delete': target} or {'copy': target, 'to': {'section': 'B', 'position': '1:1:0'}} ('track' in to for another track). "
        "A target names one item by where it is written: {'track': 'Piano', 'section': 'A', 'in': 'notes', 'position': '2:1:0', 'pitch': 'C4'}. in is notes, a curve field (controllers, bend, key_bend, pressure, key_pressure, parameters), "
        "a track's list (instrument_changes, mode_messages, channel_messages, texts, system_exclusive, sequencer_specific, channel_prefixes, file_events), or without track a list of the song (markers, cue_points, texts, system_exclusive, "
        "sequencer_specific, channel_prefixes, file_events, tempo_map, key_changes). position is bar:beat:tick in the section. Other fields say more of the item (pitch, controller, nrpn, port, channel); nth (from 1, as stored) picks one of several alike. "
        "get_state(detail='performed', bars, track) gives written items with targets, including kept items. check_midi gives the item target or setting behind each finding. "
        "Without position a target is a range: {'track': 'Piano', 'bars': '9-12'} (song bars) or 'section' with 'from' and 'to' (up to to), of the lists in names, one or a list of them (all when left out); it reaches the written items that play from a place in it, never what is kept but not played, nor a section's own bpm and key. "
        "Every target is found on the song before the call. set gives only the fields to change, as write_clips, set_track, set_song_info and set_structure take them (a point: position, value, shape, tick_order; a mark: bpm, ramp, key, or a cut ramp's from, to and ticks), null to take one away; "
        "a field that holds fields (settings, effects) keeps the ones not given ('settings': {} is all of the track's own settings again), one that holds a list is replaced whole. "
        "A value with a fraction in a parameters curve makes every point of that curve send the data entry LSB. "
        "To move a range, copy it and delete it in one call. A copy keeps what is at the destination; a note keeps its whole length and a curve's or a tempo's move cut by the range its own shape; copied points join the curve there with the same parameter and written port and channel, "
        "whose moves then run through them (joined names those curves), and a value set before the range is not copied. A copy with any part past the song's end is refused. passing counts matching curves and tempos moving through a deleted range between outside points after all edits. With a point or mark filter such as value or bpm, it counts only those that lost a matching item there. "
        "The answer counts the items really changed, deleted and copied. A position must pick one item. A range may pick many. The whole call fails if a target finds nothing, a field is unsupported or two changes or deletions name the same item. "
        "Whole sections, bars and time signatures are set_structure's; where a track ends is set_track's. Notes and curves: the track's owner; lists: as set_track and set_song_info. Read get_guide('editing')."
    )
    def patch_midi(edits: list[dict[str, Any]]) -> dict[str, Any]:
        return patch_items(store, caller(), edits, sounds=request_sounds(ws))

    @tool(
        "Check the MIDI",
        "Find what the song's MIDI does that may not be meant, without listening. Changes nothing. bars: song bars ('9' or '9-12'; default the whole song). track: one instrument track (default all, with the song's own messages). "
        "Each finding gives its place (at, bar:beat:tick over the song) and the item it comes from as a target patch_midi takes, or the setting that sends it, with the other items it involves. "
        "From the messages: undelivered packets, notes of one key that overlap, notes the song's end cuts, GS messages with a wrong checksum or a part address where no parameter of the SC-8850 starts, resets with something sent before them, and what General MIDI does not take. "
        "From a run of Bandroom's synthesizer: soundfont choices that differ or cannot be confirmed, notes that start no voice, why and on which part; notes ended before they are written to end; values that change while a note from an earlier section is held; "
        "key pressure no note takes; and data entry with no parameter selected, or for one selected elsewhere, with whether anything changed. "
        f"Each kind has its count and {SHOWN} findings, from number first on (default 1); next, where there are more, is the first to ask for then. checked and not_checked say which kinds were looked for; limit, what this cannot tell. "
        "These are facts, not faults: an overlap or a long pedal may be what the music wants, so nothing is changed for you. Read get_guide('editing')."
    )
    async def check_midi(track: str | None = None, bars: str | None = None, first: int = 1, file: str | None = None) -> dict[str, Any]:
        state = store.state
        told: dict[str, list[dict[str, Any]]] | BandroomError
        lacking: tuple[dict[str, Any], ...] = ()
        try:
            played = performance(ws, state)
            lacking = played.lacking
            told = await checked(ws, played, tuple(section.start_tick for section in song_layout(state).sections), deadline=calls.deadline())
        except BandroomError as exc:  # no run: what the messages say is still told, and why the rest is not
            told = exc
        return midi_checks(state, told, lacking, track=track, bars=bars, first=first)

    @tool(
        "Write or clear lyrics",
        "Write a vocal track's words (track: its name; create_track(kind='vocal') makes one), kept apart from the notes, written whole each time; "
        "give only the track (no text) to clear them: the track, its voice, mix and kept audio stay. "
        "text: the words as they are sung and shown, line ends included. language: a BCP 47 tag for the whole text (en, ja, ko). "
        "marks: ranges of the text with their own language or a pronunciation hint, [{'from': 6, 'to': 11, 'language': 'en', 'hint': '...'}]. "
        "fit: which notes of one instrument track (its guide) sing them, {'track': 'Lead', 'melody': the identity get_state(detail='melody', track) gives, "
        "'syllables': [[end, [note numbers]], ...]}: each syllable is the text from where the one before ended up to end, sung on those notes, "
        "the first its onset and the rest holding it ([] for text not sung). Notes not listed are not sung. Every place in the text counts its "
        "characters (code points) from 0. The guide is only read: its owner, lock and mute do not matter. "
        "A change to the melody leaves the lyrics as they are and their fit stale (write answers list lyrics_stale): read the melody again and write the fit again. "
        "Neither the words nor the fit change the audio the track keeps: it plays its last render until it is rendered again (sing). "
        "The track's expression (write_expression) stays with the notes it was written for: what was written for a note the new fit does not sing is kept, not sung, and named in the answer "
        "(expression.not_sung). What sings them and the track's mix are set_track's. Only the vocal track's owner writes its words. Read get_guide('lyrics')."
    )
    def write_lyrics(
        track: str,
        text: str | None = None,
        language: str | None = None,
        marks: list[dict[str, Any]] | None = None,
        fit: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        given = {"track": track, "text": text, "language": language, "marks": marks, "fit": fit}
        return write_answer(store.append(caller(), LYRICS_WRITTEN, supplied(given)))

    @tool(
        "Write a vocal track's expression",
        "Write how a vocal track sings its notes: level, pitch and voice, note by note. It is kept on the vocal track, apart from its words, voice and mix and from its guide "
        "(a later change to the guide changes none of it), and is heard once the track is rendered again (sing). "
        "notes: items taken in order, each naming notes and what to write for them. Notes are named by their numbers in get_state(detail='melody', track=the guide), with the "
        "identity it gives as melody, while the track's fit is current: {'notes': 7} or {'notes': [7, 9]} each note by itself, {'from': 5, 'to': 12} the notes sung from 5 to 12 as one "
        "passage, which one line runs over. A write changes the controls it gives on the notes it names and nothing else; null takes a control away, 'clear': true all of a note's "
        "before what the item writes. What was written for a note no longer sung is kept, not sung, and listed (get_state(detail='lyrics'): expression.not_sung); "
        "{'not_sung': 'all' or [its keys], 'clear': true} takes it away. replace=true takes the track's whole expression away first, to start over. "
        "Lines: one whole number for all of it; points [[place, value], ...], straight from one to the next, a place being ticks from the start of the first note named or 'bar:beat:tick' over the song; "
        "{'each': [one for each note named]}; or {'from_guide': {'source': 'expression', 'map': [[0, -240], [127, 0]]}}, what the guide plays there (get_guide('expression')). They are "
        f"{_ranges(EXPRESSION_LINES)}, and colors, {{'a voice color': a line}}, each {_reach(COLOR_MIX)}. dyn is the level in tenths of a decibel (-240 is silence), bend is cents added to the pitch sung; the others change the voice. "
        f"One number a note: {_ranges(EXPRESSION_LEVELS)}; accent is added to dyn (also 'each', and from_guide of 'velocity'), tuning is cents. "
        f"vibrato: {{'length': percent of the note up to its end, 0 for none, ...}} ({_ranges(VIBRATO)}). glide: [[ms from the note's start, cents from its pitch, shape], ...], null for the first one's cents "
        "being the pitch of the note before. fixed_pitch: cents from the note's own pitch, for all of it or from the first point up to the last: the pitch there whatever else moves it, the rest of the note and of earlier stretches as it was. "
        f"For every sound of the word a note begins: {_ranges(EXPRESSION_SOUNDS)}, dir (true or false), clr and clry (a voice color's name). sounds: single sounds of it, "
        "[{'index': 1, 'sound': 'a', ...}], as the kept render's given names them, with any of those and "
        f"{', '.join(TIMING)}. One item writes these for a passage, too: a note named after another one holds them as with_word, which counts only where a word begins on it, so a word's first note says them for all of the word. "
        "Which of these a voice takes is told with it (expression in get_voices and in get_state(detail='lyrics')'s resources); one it does not take is kept as written, and a render "
        "of a note written with it is refused, saying why, unless its value asks for what the voice does without it. Only the vocal track's owner writes its expression. Read get_guide('expression')."
    )
    async def write_expression(
        track: str,
        melody: str | None = None,
        notes: list[dict[str, Any]] | None = None,
        replace: bool | None = None,
    ) -> dict[str, Any]:
        agent, given = caller(), supplied({"track": track, "melody": melody, "notes": notes, "replace": replace})
        # The track the name given is of now, by its id: what is written is that one's, whatever each is called by then.
        target = require_sings(store.state, agent, track)[1]["id"]
        from_held = reads_held(given)
        for _ in range(HELD_TRIES):
            held = await engine_held(ws, store.state, deadline=calls.deadline()) if from_held else None

            def values(current: dict[str, Any]) -> dict[str, Any]:
                if held is not None and held.revision != current["revision"]:
                    raise _SongMoved
                name, _ = require_sings(current, agent, track_named(current, target))
                return resolved(current, held, name, {**given, "track": name})

            try:
                return write_answer(store.append(agent, EXPRESSION_WRITTEN, values))
            except _SongMoved:  # what was read is of the song before: read again, of the song as it is now
                continue
        raise BandroomError("WORK_CONFLICT", "The song kept changing while what the guide plays was being read", hint="Nothing was written. Write again.")

    @tool(
        "Edit track settings",
        "Change a track: give only what should change. instrument: as in create_track (a program number, a General MIDI name, a sound's name, "
        "or numbers such as {'program': 0, 'bank_lsb': 1}; drum tracks stay drum kits). "
        f"port (1-{PORTS}), channel (1-{CHANNELS}), setup_channels (the whole list, empty for none) and instrument_at_start: where the track's MIDI goes and what it sets up at its start, as in create_track; "
        "what names no port or channel of its own follows the track's. style: free text on how the track should be played. "
        f"mix: any of {_mix_names()}, each {DATA_BYTE_MIN}-{DATA_BYTE_MAX} (pan 0 left, {CENTER_7_BIT} center, {DATA_BYTE_MAX} right); null for a setting returns it to the instrument's default. "
        f"bend_range: how far pitch bends reach, in semitones (0 to {MAX_BEND_RANGE}); unset it and the track sends none. fine_tuning (cents), coarse_tuning (semitones) and modulation_depth_range (semitones): "
        "the channel's tuning. gs, xg, synthesizer: as in create_track; null for a setting returns it to the synthesizer's own. new_name: a new name for the track (any text but empty). "
        "instrument_changes: the whole list of positions where the track switches instrument during the song, "
        "e.g. [{'section': 'B', 'bar': 1, 'instrument': 'String Ensemble 1'}, {'section': 'B', 'bar': 5, 'beat': 3, 'instrument': 'Mellow Grand Piano'}] (each placed as in set_song_info's lists: section, bar counted in it, optional beat, tick and tick_order); "
        "the track's instrument plays from the song's start on, an empty list removes them. soundfont: where instrument comes from (see create_track); "
        "a change may also name its own 'soundfont', program_name and midi_instrument_name. "
        "mode_messages: the whole list of channel mode messages, e.g. [{'section': 'A', 'bar': 1, 'message': 'mono_on'}, {'section': 'B', 'bar': 1, 'message': 'all_notes_off'}] "
        f"({_mode_names()}). "
        "channel_messages: the whole list of single channel messages sent exactly as written, for what no other field writes, each entry one of 'controller' "
        f"({', '.join(map(str, CHANNEL_CONTROLLERS))}: bank select, data entry and parameter numbers) with 'value' {DATA_BYTE_MIN}-{DATA_BYTE_MAX}, 'program' {DATA_BYTE_MIN}-{DATA_BYTE_MAX}, or 'pitch_bend' "
        f"(-{CENTER_14_BIT} to {CENTER_14_BIT - 1}, the wheel's own number), e.g. {{'section': 'A', 'bar': 2, 'controller': 101, 'value': 0}} (get_guide('channel')). "
        "program_name, device_name, midi_instrument_name, file_author: names written into the MIDI file at the track's start: of its program, of the device it is meant for, "
        "of its instrument (in place of the instrument's own name), and the text saying who wrote it ('' leaves that text out). "
        "texts: the whole list of text events on the track, [{'section': 'B', 'bar': 1, 'text': '...'}], each with an optional kind: "
        f"{either(tuple(TEXT_KINDS))} (an empty list removes them). "
        "track_end: where the track ends in the MIDI file (its End of Track), {'section': 'B', 'bar': 9, 'beat': 1}: any place, so silence after its last note can be longer or shorter than the song's, or a section's end (the bar after its last); "
        "it cannot come before the track's last event, cuts no sound and changes no other track; left out, the track ends where the song does. "
        "system_exclusive and sequencer_specific: the whole lists, as in set_song_info, on the track's own MIDI track; there system_exclusive takes 'message', 'data', "
        "{'section': 'B', 'bar': 1, 'settings': {...}} (from there on, what it gives and no other of bend_range, fine_tuning, coarse_tuning, modulation_depth_range, gs, xg, "
        "octave_tuning (12 values in cents, C first) and synthesizer; gs or xg 'pan': 'random' gives each note its own place; {} sends the track's own "
        "again: get_guide('channel')) and, on a drum track, 'drum_keys' (settings of single keys of the drum map or drum setup it plays as: "
        "get_guide(block='drum_keys')). file_events holds raw meta events, file packets and unmatched or closing channel messages (get_guide('tools')). channel_prefixes: as in set_song_info, on the track's own MIDI track, of the track's port unless 'port' names another. "
        "An entry of instrument_changes, mode_messages, channel_messages or system_exclusive 'settings' goes to the track's channel, or to the one it names with 'channel' and 'port'; "
        "any other system_exclusive entry goes to the track's port or the 'port' it names. "
        "A whole list replaces its playing entries; entries listed in not_played stay. "
        f"unset: names of {either(TRACK_UNSETTABLE)} to take away, or of a list to take away whole, what is kept included. "
        "The notes stay as they are. "
        f"A vocal track takes only new_name, mix (as above; its defaults: {', '.join(f'{name} {level}' for name, level in VOCAL_MIX.items())}; "
        "no part of what is rendered, for the whole song: no curve moves it) and what sings it: voice, the voicebank, and vocoder, each by its folder's path inside the "
        "project's resources/ folder as get_voices lists them (kept as given, whether or not it is there; a DiffSinger voicebank is sung with a vocoder, and none is chosen unless you give one; "
        "a Classic UTAU one is sung without); "
        "voice_color: one of the voicebank's voice_colors (its first when left out); pronunciation: by language tag, the singing engine's method that says the "
        "language, one for the voicebank's type, and the pronunciation data the method reads, a file or a folder inside resources/ ({'en': {'method': '...', 'data': '...'}}, as get_voices lists the methods); "
        "lexicons: pronunciation lexicons the project supplies, by language tag, each a file's path inside resources/ ({'en': 'lexicons/en.dict'}), "
        "looked up before the method. pronunciation and lexicons are each written whole; a method left out is the voicebank's own or the only one there is for "
        "the language, and no file is guessed; "
        f"unset: any of {either(VOCAL_SETTINGS)}. "
        "None of these changes the audio it keeps. "
        "Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
    )
    def set_track(
        track: str,
        instrument: int | str | dict[str, Any] | None = None,
        port: int | None = None,
        channel: int | None = None,
        setup_channels: list[dict[str, Any]] | None = None,
        instrument_at_start: bool | None = None,
        style: str | None = None,
        mix: dict[str, Any] | None = None,
        bend_range: int | float | None = None,
        fine_tuning: int | float | None = None,
        coarse_tuning: int | float | None = None,
        modulation_depth_range: int | float | None = None,
        gs: dict[str, Any] | None = None,
        xg: dict[str, Any] | None = None,
        synthesizer: dict[str, Any] | None = None,
        new_name: str | None = None,
        instrument_changes: list[dict[str, Any]] | None = None,
        mode_messages: list[dict[str, Any]] | None = None,
        channel_messages: list[dict[str, Any]] | None = None,
        soundfont: str | None = None,
        program_name: str | None = None,
        device_name: str | None = None,
        midi_instrument_name: str | None = None,
        file_author: str | None = None,
        track_end: dict[str, Any] | None = None,
        texts: list[dict[str, Any]] | None = None,
        system_exclusive: list[dict[str, Any]] | None = None,
        sequencer_specific: list[dict[str, Any]] | None = None,
        channel_prefixes: list[dict[str, Any]] | None = None,
        file_events: list[dict[str, Any]] | None = None,
        unset: list[str] | None = None,
        voice: str | None = None,
        voice_color: str | None = None,
        vocoder: str | None = None,
        pronunciation: dict[str, dict[str, str]] | None = None,
        lexicons: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return change_track(
            store, caller(), track, instrument=instrument, port=port, channel=channel, setup_channels=setup_channels, instrument_at_start=instrument_at_start,
            channel_prefixes=channel_prefixes, file_events=file_events, style=style, mix=mix, bend_range=bend_range, fine_tuning=fine_tuning,
            coarse_tuning=coarse_tuning, modulation_depth_range=modulation_depth_range, gs=gs, xg=xg, synthesizer=synthesizer, new_name=new_name,
            instrument_changes=instrument_changes, mode_messages=mode_messages, channel_messages=channel_messages, soundfont=soundfont, program_name=program_name,
            device_name=device_name, midi_instrument_name=midi_instrument_name, file_author=file_author, track_end=track_end, texts=texts, system_exclusive=system_exclusive, sequencer_specific=sequencer_specific, unset=unset,
            voice=voice, voice_color=voice_color, vocoder=vocoder, pronunciation=pronunciation, lexicons=lexicons, sounds=request_sounds(ws),
        )

    @tool(
        "Delete a track",
        "Delete a track: an instrument track with all its clips, a vocal track with its words and the audio it keeps. A vocal track that "
        "followed a deleted instrument track keeps its words and audio; its fit is stale. "
        "Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
    )
    def delete_track(track: str) -> dict[str, Any]:
        return remove_track(store, caller(), track)

    @tool(
        "Browse soundfonts and sounds",
        "List the soundfonts in the project's resources/ folder (subfolders too) "
        "and the sounds one of them offers, by its own names: one at a program number, variations of it "
        "(another sound at the same program number, chosen with a bank) and drum kits. The default one, which a sound chosen without naming one is taken from, "
        "is the first by name directly in resources/, listed first and marked default; with soundfonts only in subfolders there is none. "
        "general_midi on a soundfont: whether the project has it as a General MIDI one (Bandroom's own is, null: not decided, which counts as not). Only in one that is do General MIDI names "
        f"choose its {DATA_BYTE_VALUES} programs and supply a default mix by General MIDI family when instrument_at_start is true on a non-imported track; the file itself does not say, so set_soundfont keeps what the person says. "
        "A track keeps the soundfont its sound was taken from, by path and content (its instrument's resource): files added, renamed or put in its "
        "place later never change it. If that file is missing or replaced, the person can restore it, have the sound chosen again (set_track), or mute "
        "all tracks listed in needed_by to hear the rest. A WAV export with explicit tracks includes them even if muted. "
        "Other tracks on the same channel can need the sound. If needed_by is null, ask again first. "
        "soundfont: which one (its path; default: the default one). "
        "Without program or search: the sound at each program number, which programs have variations, and the drum kits. program: every sound at that "
        "program number. search: sounds whose name contains the text. general_midi beside a sound is the General MIDI name of its program, only in a General MIDI soundfont. "
        "keys=true, with either: the keys at which each of those sounds has a zone (from, to; a kit's by number), "
        "with velocities where only some have one. A zone names a sample but does not prove that it plays. They are the keys the synthesizer looks up, after the track's transposition, tuning and velocity sense, and do not say how a key sounds; check_midi tells which written notes start nothing. Give a sound's exact name as the instrument in create_track or set_track, "
        "with soundfont when it is not the default one; a drum kit only on a drum track."
    )
    async def get_sounds(soundfont: str | None = None, program: int | None = None, search: str | None = None, keys: bool = False) -> dict[str, Any]:
        require(not keys or program is not None or bool(search), "BAD_ARGUMENT", "keys are given for the sounds of a program or a search", where="keys", hint="Give program or search too.")
        folder = soundfont_folder(ws)  # one look at resources/ for the sounds and the list
        name, listed = soundfont_sounds(ws, soundfont, folder)
        fonts = soundfont_list(ws, folder)
        told = await sound_keys(ws, name, soundfont_digest(ws, folder, name), matching(listed, program, search), deadline=calls.deadline()) if keys else None
        marked = next(font["general_midi"] for font in fonts if font["soundfont"] == name) is True
        return {"soundfonts": fonts, "soundfont": name, **sound_list(listed, general_midi=marked, program=program, search=search, keys=told)}

    @tool(
        "Say what a soundfont is",
        "Keep what the person says of a soundfont in resources/: whether it is a General MIDI one, whose programs 0-127 are the General MIDI instruments and whose kits have the General MIDI drum keys. "
        "soundfont: its path (default: the default one). general_midi: true or false. The person decides it and you write it down: the file has nothing that tells, and its sounds' names only suggest it (get_sounds), so show them those and ask. "
        "It is kept for this project and for that file's content, wherever the file is put. Sounds chosen from then on follow it, by name and in the mix a track starts with; tracks keep the sound, name and mix they have "
        "until their instrument is chosen again (set_track). Main agent only."
    )
    def set_soundfont(general_midi: bool, soundfont: str | None = None) -> dict[str, Any]:
        _main_only(caller(), "say what a soundfont is")
        return set_general_midi(ws, soundfont, general_midi)

    @tool(
        "List voicebanks and vocoders",
        "List the voicebanks and vocoders in the project's resources/ folder (subfolders too), each by its folder's path there, as a vocal track "
        "takes them for voice and vocoder (create_track, set_track). A voicebank is a folder with a character.txt, of one type (type): 'utau', a Classic UTAU one, sung from its recordings "
        "with no vocoder; or 'diffsinger', whose dsconfig.yaml declares an acoustic model, sung with a vocoder, a folder with a vocoder.yaml. "
        "Each voicebank gives whether its character.txt is there (character: 'file', or why not; the singing engine takes none without it), the voice_colors it names, and which controls of write_expression it takes, as far as its files say "
        "(expression: taken, not_taken and not_known, with why). A DiffSinger one also gives whether its acoustic model file is there (acoustic) and the languages its files name, each list by "
        "where it is written: language_ids (its language table) and dictionaries, with num_lang, use_lang_id and the vocoder its config names "
        "(vocoder_name) as written; its own vocoder (bundled_vocoder); and matching_vocoders, those the engine takes its output to and whose models are there. "
        "A setting a config leaves out holds the engine's own value and is named in settings_defaulted. "
        "None of this says how well a language is sung. pronunciation_methods: the engine's ways to say a language (set_track's "
        "pronunciation), each for one type of voicebank (voice), with the pronunciation data it reads (data; null for none), which the project supplies "
        "under any name: a file, by the name OpenUtau gives it, or for a Chinese method the folder of csharp-pinyin's dictionaries, dict/mandarin or dict/cantonese, "
        "needed for lyrics in Chinese characters only; and the dictionary it reads in a DiffSinger voicebank's dsdur folder (dsdict.yaml when that one is not there). "
        "engine: the singing engine; engine_ready: whether it can sing on this computer now. Only a new render needs it. "
        "When offered, download_offer identifies this computer's missing archive for download_singing_engine. Explain engine_unavailable "
        "on request or when needed. Wait for the person's download consent, even if they asked to sing. "
        "Saved renders need no engine, and it changes no mute: a vocal track switched on without a render still waits for one, or for the person's mute, before Play. problems: what could not be read, and what was not looked into "
        "(a link is never followed). Read get_guide('lyrics')."
    )
    def get_voices() -> dict[str, Any]:
        observed = observe_resources(ws, store, calls.deadline())
        found, engine = voices_view(observed), observed["engine"]  # what the project holds is told without an engine too
        ready = vocal.readiness()
        if engine is None:
            return {**found, "engine": None, **ready}
        methods = [{"method": m["name"], "voice": m["voice"], "language": m["language"], "data": m["pack"], "dictionary": m["dictionary"]} for m in engine["methods"]]
        return {**found, "engine": engine["build"], **ready, "pronunciation_methods": methods}

    @tool(
        "Download the singing engine",
        "Main agent only. Start one background download from Bandroom's GitHub release into this user's cache. "
        "Read get_voices first and explain engine_unavailable including the missing build, purpose, size and terms. "
        "Only with the person's explicit consent in conversation to this download, pass download_offer as consent. "
        "A request to sing alone is insufficient. If they chose Download OpenUtau in Studio, do not ask or call again. "
        "No Studio or work needed. Returns current readiness. Recheck get_voices for completion or a lost reply. "
        "A retry needs fresh consent. Never renders or changes mutes. See get_guide('singing').",
        additive=True,
    )
    def download_singing_engine(consent: str) -> dict[str, Any]:
        _main_only(caller(), "download the singing engine")
        return vocal.download_singing_engine(consent)

    @tool(
        "Add a tag",
        "Put a tag on part of the song, or on the whole song, with a first memo under it when you give text. from_bar/to_bar "
        "(bars over the whole song, as get_selection gives them) say where; omit both for the whole song. tag: its name, which the "
        "studio shows as a memo's title (#name), such as bass_hook: letters, digits, _ or -, no spaces, not one already used (made from the first "
        "section or song when left out). text: optional, the first memo, free text of any length but not blank; write #name to point at another tag "
        "and @agent_id to call an agent. Without text the tag has no memos yet. status: 'open' or 'done', belongs to that memo, so give it only with "
        "text, when the memo asks for something. Tags and memos are not part of the music: they are not in the MIDI file. "
        "Read get_guide('tags').",
        additive=True,
    )
    def create_tag(
        text: str | None = None,
        tag: str | None = None,
        from_bar: int | None = None,
        to_bar: int | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        return tagging.create_tag(store, caller(), text=text, tag=tag, from_bar=from_bar, to_bar=to_bar, status=status)

    @tool(
        "Rename or move a tag",
        "Change a tag you made: new_name, or where it is (from_bar, to_bar; whole_song=true to take it off the bars). "
        "The person may change any tag; an agent only its own (NOT_AUTHOR). Ask before moving or renaming when intent is unclear, "
        "including when your tag holds a person’s memo. Let the person decide before reassigning a lost location."
    )
    def set_tag(
        tag: str,
        new_name: str | None = None,
        from_bar: int | None = None,
        to_bar: int | None = None,
        whole_song: bool = False,
    ) -> dict[str, Any]:
        return tagging.set_tag(store, caller(), tag, new_name=new_name, from_bar=from_bar, to_bar=to_bar, whole_song=whole_song)

    @tool(
        "Delete a tag and its memos",
        "Delete a tag you made, with its memos. It keeps its name and restore_tag brings it back. "
        "Not one holding a memo the person wrote, deleted or not (NOT_AUTHOR): ask the person. The person may delete any tag. "
        "If the location is lost or unclear, let the person decide before deletion."
    )
    def delete_tag(tag: str) -> dict[str, Any]:
        return tagging.delete_tag(store, caller(), tag)

    @tool("Restore a tag and its memos", "Bring back a deleted tag with its memos.", additive=True)
    def restore_tag(tag: str) -> dict[str, Any]:
        return tagging.restore_tag(store, caller(), tag)

    @tool(
        "Add or edit a memo",
        "Write a memo (text) under a tag. Without memo: a new memo (a direct reply to the first if one exists); anyone may reply. "
        "With memo (its number): change a memo whose text you wrote; once the person rewrites it, only they change it (NOT_AUTHOR), so reply. "
        "status: 'open' or 'done'. Write #name to point at a tag and @agent_id to call an agent."
    )
    def write_memo(tag: str, text: str, memo: int | None = None, status: str | None = None) -> dict[str, Any]:
        return tagging.write_memo(store, caller(), tag, text, memo=memo, status=status)

    @tool("Delete a memo", "Delete a memo whose text you wrote: tag and memo (its number). restore_memo brings it back. The person may delete any memo. If the location is lost or unclear, ask before deleting.")
    def delete_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.delete_memo(store, caller(), tag, memo)

    @tool("Restore a memo", "Bring back a deleted memo: tag and memo (its number).", additive=True)
    def restore_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.restore_memo(store, caller(), tag, memo)

    @tool(
        "Read tags and memos",
        "Read tags and their memos. Without tag: the live tags; author: those with something by that author; "
        "deleted=true includes deleted tags and memos. tag: that one tag by its name, deleted or not (marked deleted; author does not apply; "
        "its deleted memos only with deleted=true). Location is null for the whole song. Otherwise ranges lists the surviving "
        "song bars and missing explains any losses. Read get_guide('tags') for placement and permissions."
    )
    def get_tags(tag: str | None = None, author: str | None = None, deleted: bool = False, file: str | None = None) -> dict[str, Any]:
        state = store.state
        if tag is not None:
            name, _ = tags.tag_of(state, tag, deleted_ok=True)
            return {"tags": [tags.view(state, name, with_deleted=deleted)]}
        return {"tags": tags.listing(state, song_layout(state), author=author, with_deleted=deleted)}

    @tool(
        "Read the Studio selection",
        "Read what the person selected in the studio: tracks and bars. "
        "Call this when they say 'this part', 'here' or 'the selected part'. "
        "Returns selection=null when nothing is selected."
    )
    def get_selection(file: str | None = None) -> dict[str, Any]:
        state = store.state  # one read: the selection is described from the work it was made in, as it is now
        assert store.work is not None
        selection = load_selection(ws, state, store.work.id)
        if selection is None:
            return {
                "selection": None,
                "hint": "Nothing is selected. Ask the person to use Select bars or Shift+drag on Studio lanes, or to name them (for example Piano@9-16).",
            }
        return {"selection": selection}

    @tool(
        "Read song history",
        "List the latest changes to the song, newest first: revision, author (your agent id, 'human' for the person, 'system' for the main agent's registration when the project was created), type and target. "
        f"Every change stays recorded; the song is changed by new writes only. limit: how many to list (default {song_history.HISTORY_PAGE}; 0 lists all). "
        "before: list only changes before that revision, to read on from where a page or changes_by_others left off. "
        "A memo by someone else that calls you has mentions_you. A change to a tag or memo has tag (its name now) when renamed since, and deleted when deleted since."
    )
    def get_history(limit: int = song_history.HISTORY_PAGE, before: int | None = None, file: str | None = None) -> dict[str, Any]:
        return song_history.history(store, limit, before, reader=caller())

    @tool(
        "Read the composing guide",
        "Read the composing guide for tool instructions, musical controls and optional performance techniques. "
        "Omit topic for the overview and the list of topics. "
        "Read it at startup for project manuals and before writing music. With manual alone, preview the installed proposal and get its offer ID "
        "for update_manual. Read the active manual at its project path through the host. "
        "block, in place of topic: every setting of one block of the synthesizer, with the values it takes and the systems it runs in: "
        f"{', '.join(BLOCKS)}. type, with a block that lists types: that type's parameters, with their defaults, what they do and what their numbers stand for (scale)."
    )
    def get_guide(topic: str | None = None, block: str | None = None, type: str | None = None, manual: str | None = None) -> dict[str, Any]:
        if manual is not None:
            require(topic is None and block is None and type is None, "BAD_ARGUMENT", "Give manual alone", where="manual")
            return project_manual(ws, manual)
        if block is None:
            require(type is None, "BAD_ARGUMENT", "type is one of a block's types: give block too", where="type", hint=f"Blocks with types: {', '.join(TYPED_BLOCKS)}.")
            page = guide(topic)
            if page["topic"] == GUIDE_INDEX:
                page.update(overview(ws))
            return page
        require(topic is None, "BAD_ARGUMENT", "Give a topic or a block, not both", where="topic")
        return block_guide(block, type)

    @tool(
        "Record a project manual choice",
        "Main agent only. Give manual and offer from get_guide(manual=...). Explain the proposal and any local edits or deletion first. "
        "Use decision='adopt' only with the person's approval to install that text, including explicit consent to replace or restore a local copy. "
        "Use decision='defer' for their refusal. No answer means no call. The project guide ('project') is a separate choice. "
        "Affects all works' guidance without editing a song, personal skills or presets."
    )
    def update_manual(manual: str, offer: str, decision: Literal["adopt", "defer"]) -> dict[str, Any]:
        _main_only(caller(), "update a project manual")
        return project_manual(ws, manual, offer=offer, decision=decision)

    @tool(
        "Check local WAV transcription",
        "Check the engine and model, supported window hops and missing components. "
        "Separately, run is the active or latest transcription on this connection, null before the first. "
        "Match its id and check state (running, succeeded with draft or failed with error). Check later without busy polling. "
        "Explain engine_unavailable including the entire offer before asking for consent. See get_guide('transcription')."
    )
    def get_transcription() -> dict[str, Any]:
        return {**analysis.readiness("transcription"), "run": calls.analysis.runs.get("transcription"), "window_hop_sec": list(analysis.HOPS),
                "input": "Project WAV", "output": "MIDI draft. Check missing notes, instrument grouping and dynamics. File tempo is not measured."}

    @tool(
        "Download transcription components",
        "Main agent only. Only with the person's explicit consent to this download in conversation, pass the exact download_offer "
        "from get_transcription as consent. Explain the missing components, purpose, total size and terms first. "
        "A transcription request is insufficient. Skip if already approved in Studio. Check get_transcription after starting, "
        "failure or a lost reply. Retry only with fresh consent.",
        additive=True,
    )
    def download_transcription(consent: str) -> dict[str, Any]:
        _main_only(caller(), "download transcription components")
        return analysis.download("transcription", consent)

    @tool(
        "Transcribe a local WAV to a MIDI draft",
        "On request, give a project WAV path. window_hop_sec is 2 by default or 4 for fewer analysis windows. "
        "Start local background analysis and return the running id. Keep this connection open and continue other work. "
        "Check get_transcription for that id's outcome or a lost reply. Success saves a new MIDI draft in exports/. "
        "No score edit, upload or download. Preview with import_midi before authorized import. See get_guide('transcription').",
        additive=True,
    )
    def transcribe(path: str, window_hop_sec: Literal[analysis.HOPS] = analysis.HOPS[0]) -> dict[str, Any]:
        _main_only(caller(), "transcribe a recording")
        return {"run": calls.analysis.start("transcription", path, window_hop_sec)}

    @tool(
        "Check local stem separation",
        "Check the engine and missing components separately from this connection's active or latest separation run. "
        "Match the id and check state (running, succeeded with stems or failed with error). Check later without busy polling. "
        "Explain the entire offer before asking for consent. See get_guide('transcription')."
    )
    def get_separation() -> dict[str, Any]:
        return {**analysis.readiness("separation"), "run": calls.analysis.runs.get("separation"),
                "input": "Mono or stereo project WAV", "output": "Estimated parts as float32 WAVs",
                "rate": analysis.STEM_RATE, "stems": list(analysis.STEMS)}

    @tool(
        "Download separation components",
        "Main agent only. Explain the missing components, purpose, total size and terms. With the person's explicit "
        "consent in conversation pass the exact download_offer from get_separation. Skip if approved in Studio. "
        "Consent for transcription is separate. Check get_separation before any retry, which needs fresh consent.",
        additive=True,
    )
    def download_separation(consent: str) -> dict[str, Any]:
        _main_only(caller(), "download separation components")
        return analysis.download("separation", consent)

    @tool(
        "Separate a recording into four WAV files",
        "Main agent only. Give a project WAV path to separate vocals, drums, bass and other "
        "instruments into WAV files in exports/ on request. Keep this connection open during background analysis. Check get_separation for this run id or a lost reply. "
        "No download, upload, transcription or score change. Use listen_source or transcribe only for chosen files.",
        additive=True,
    )
    def separate_stems(path: str) -> dict[str, Any]:
        _main_only(caller(), "separate a recording")
        return {"run": calls.analysis.start("separation", path)}

    @tool(
        "Request a source WAV excerpt",
        "Only within the person's delegation, give a project WAV path and start and end seconds. "
        "Explain first that your app may send the excerpt to its model provider. Returns only the requested audio after JSON, "
        "separate from the work. Use listen for the corresponding song bars. Say what you actually heard."
    )
    def listen_source(path: str, start: float, end: float) -> Output:
        return analysis.excerpt(ws, store, path, start, end)

    @tool(
        "Import a MIDI file",
        "Import the MIDI file the person named as editable tracks. Give its path. The original stays intact. "
        "Use preview=true for written program and bank bytes (null if unspecified) and note counts without changing the song, first for the next page. "
        "Before writing compare selected ports and channels against track details, including setup and other channels. "
        "Explain shared controls and section transposition. Ask first if the effect is unclear. See get_guide('tools'). "
        "Omit tracks for the whole file or give preview part numbers to keep only those parts with shared metadata and adopted maps. sections gives the new song's section names and lengths in bars. "
        "On a tempo, meter or written key difference, specify tempo, meter or key as song or file. A file map replaces instructions only in the imported span. "
        "quantize is a note length such as 16n, off by default. "
        "Only to align a transcription draft to an existing arrangement, set transcription_origin to the song bar:beat:tick of source zero. "
        "This keeps song maps and rounds elapsed-time positions to whole score ticks. Omit for preview and ordinary import. "
        "Imported tracks are locked until the person unlocks them in Studio."
    )
    def import_midi(path: str, preview: bool = False, first: int = 1, tracks: list[int] | None = None,
                    sections: list[dict[str, Any]] | None = None, quantize: str | None = None,
                    tempo: Literal["song", "file"] | None = None, meter: Literal["song", "file"] | None = None,
                    key: Literal["song", "file"] | None = None, transcription_origin: str | None = None) -> dict[str, Any]:
        _main_only(caller(), "import MIDI")
        return import_file(ws, store, caller(), path, preview=preview, first=first, tracks=tracks,
                           sections=sections, quantize=quantize, tempo=tempo, meter=meter, key=key, transcription_origin=transcription_origin)

    @tool(
        "Save a MIDI file",
        "Export MIDI when the person asks for a file. Give tracks to include only those instrument tracks with the song timing. Without at_revision, writes the latest state to exports/ under the work’s name with .mid. "
        "With at_revision, writes the song as it was after that revision to the same name in exports/at-NNNNNN/. The answer's revision is the one the file holds. "
        "not_in_file: what the song sets that no MIDI message carries (key_bend curves, synthesizer settings, the reverb type spessa1), so other players play the file without it. "
        "A file already there is replaced only when the person chooses Replace in a dialog on this computer; otherwise it stays as it was and the answer is EXPORT_FAILED."
    )
    async def export_midi(at_revision: int | None = None, tracks: list[str] | None = None) -> dict[str, Any]:
        return await export_project(store, ws, at_revision=at_revision, tracks=tracks)

    @tool(
        "Save the mix as a WAV file",
        "Only on request, save one 48 kHz stereo 16-bit PCM WAV. Default is the whole mix. Give song bars ('9' or '9-12'), "
        "tracks (a nonempty list of instrument or vocal names), or both. Use get_selection for a Studio selection and pass only the requested scope. "
        "With tracks, include exactly those tracks even if muted. Omit tracks to apply saved mutes, including for a bar range. "
        "Shared controls and effects still apply. Every included vocal needs a recording (VOCALS_NOT_RENDERED). "
        "Export never renders or changes mutes. "
        "Explain the scope first. All mixes use the same exports/ path named after the work. Only the person's Replace in the local dialog "
        "allows replacement. Check and report the returned path, work, revision, bars, included tracks, excluded tracks "
        "outside the selection and all saved mutes (muted). No audio attachment. See get_guide('listening')."
    )
    async def export_wav(bars: str | None = None, tracks: list[str] | None = None) -> dict[str, Any]:
        return await listening.export_wav(ws, store, bars=bars, tracks=tracks)

    @tool(
        "List works",
        "List direct work filenames in this project, including unreadable entries, and this connection’s target. "
        f"Does not open a work. {works.CONFIRM_TARGET}"
    )
    def get_works() -> dict[str, Any]:
        return works.get_works(ws, calls.target)

    @tool(
        "List save points",
        "Read save points for one work without switching. Give file from get_works or omit it for the selected work. "
        "Each point has a name, saved time, revision and id. Names may repeat."
    )
    def get_save_points(file: str | None = None) -> dict[str, Any]:
        target = calls.target if file is None else None
        return works.get_save_points(ws, target.file if target else file, expect=target.id if target else None)

    @tool(
        "Open a work",
        "Only on request, select file (a .bandroom filename from get_works) on this connection only. "
        f"{works.CONFIRM_TARGET} Main agent only."
    )
    def open_work(file: str) -> dict[str, Any]:
        _main_only(caller(), "open a work")
        chosen = works.open_work(ws, file)
        if chosen != calls.target:
            calls.target, calls.selection = chosen, "pending"
        return {"work": chosen.to_dict(), "hint": works.CONFIRM_TARGET}

    @tool(
        "Create a work",
        "On request, make an empty song in a new file (a .bandroom filename). Only the first work opens automatically. "
        f"Give title (default the filename stem), key, bpm and time_sig (defaults {NEW_SONG['key']}, {NEW_SONG['bpm']}, {NEW_SONG['time_sig']}). "
        "Carry a draft’s intent in conversation. Main agent only.",
        additive=True,
    )
    def create_work(file: str, title: str | None = None, key: str = NEW_SONG["key"], bpm: float = NEW_SONG["bpm"],
                    time_sig: str = NEW_SONG["time_sig"]) -> dict[str, Any]:
        _main_only(caller(), "create a work")
        song = {"title": title or file.removesuffix(works.WORK_SUFFIX), "key": key, "bpm": json_number(bpm), "time_sig": time_sig, "main_app": MAIN_APP}
        created = works.new_work(ws, file, song, target=calls.target)
        if created is not None and calls.target is None:
            calls.target, calls.selection = created, "confirmed"
        return {"created": file, "target": calls.target.file if calls.target else None}

    @tool(
        "Mark a save point",
        "On request, mark the unlocked work’s current revision with name, time, mutes and resource comparison facts. "
        "This keeps no vocal recordings and creates no separate backup. Main agent only.",
        additive=True,
    )
    def save_point(name: str) -> dict[str, Any]:
        _main_only(caller(), "mark a save point")
        return works.save_point(ws, name, target=calls.source())

    @tool(
        "Copy a work",
        "On request, copy the selected work to a new file (a .bandroom filename) without switching. Omit save_point for a whole "
        "copy including work lock, recordings and points. Give save_point (id from get_save_points) for an independent arrangement with history "
        "through that point and its mutes, without recordings or points. Locks apply in both. Main agent only.",
        additive=True,
    )
    def copy_work(file: str, save_point: str | None = None) -> dict[str, Any]:
        _main_only(caller(), "copy a work")
        return works.copy_work(ws, file, save_point, target=calls.source())

    @tool(
        "Request audio of song bars",
        "Listen to song bars ('9' or '9-12'). The answer gives the common audio output: the song as the studio plays it "
        "from its beginning, with the render each vocal track keeps and without the tracks switched off, cut to those bars, "
        "as WAV audio after the JSON, which names the work it is of (work), its revision, bars and seconds, the tracks switched off (muted), how "
        "each vocal track's line stands (vocals: one switched on with no render is left out and nothing is rendered for it here; work without it, "
        "ask with sing when rendering is within what the person asked of you, or ask the person) and which renders added something to this audio's mix (sung: not whether they can be heard in it). "
        "A render plays as it was made: words, fit or notes changed since are not in it until the track is rendered again. "
        "The audio is in this answer only: Bandroom keeps no copy, so to hear bars again, listen again. Bandroom cannot tell whether your app "
        "passed the audio on or whether you heard it: report only what you actually heard (get_guide('listening'))."
    )
    async def listen(bars: str, file: str | None = None) -> Output:
        return await common_output(ws, store, bars)

    @tool(
        "Request a vocal track render",
        "Have the studio render a vocal track (track: its name) whole, as the person's Sing does: an open Studio tab for this unlocked work takes your request "
        f"within {CLAIM_SECONDS} seconds and the studio renders the whole track as it was when you asked, with its voice and, for a DiffSinger one, its vocoder, rests silent; "
        "editing or listening never renders. Each request renders again, the same words included, and the new render "
        "takes the place of the one the track kept. You may ask for a vocal track you own; the instrument track it follows is only read (its owner, "
        "lock and mute do not matter). The song is checked first: a track with no current fit or voice, or a sung word with neither a language nor a "
        "hint, is refused (CANNOT_SING), and nothing is asked. Rendering also requires whole ticks for sung note boundaries, tempo changes used and expression point offsets. Nothing is asked either while the singing engine is not ready on this computer (SINGING_ENGINE_NOT_READY says why and what to do). What the voicebank and the singing engine can do is found as it is rendered: words they "
        "cannot say, a note too short for its sounds, a DiffSinger voice with no vocoder named, a missing file, dictionary, method or color, or expression written for a note "
        "it sings that the voice does not take fail the request, its outcome's message says which, and the render the track keeps stays. "
        "A request to render asks for no change of the song. "
        "When no page takes it, it is withdrawn and nothing is rendered "
        "(SING_NOT_CLAIMED). When a voice, vocoder, pronunciation data or lexicon the track was rendered with has other files now, "
        "or the singing engine is another version, nothing is rendered: only the person confirms that, in the studio (outcome confirmation_needed). The answer "
        "says how your request stands (request: its last step, claimed or finished with its outcome, and since when; claimed says a page took it, not "
        "that it is still at it): the track may still be rendering when the call answers. Later, get_state(detail='lyrics', track) gives the newest "
        "request of the track (request: yours only while you read the same work and the request id is yours) and what the render it keeps now was made with (current: given: "
        "its voice and vocoder, which the track may name otherwise since, its color, and the engine's remarks, such as sounds cut short for want of time), "
        "which the person's Sing may have made after yours. "
        "No audio is given: listen to "
        "hear it; a vocal track switched on with no render is left out of what you hear, and listen says so "
        "(get_guide('lyrics'))."
    )
    async def sing(track: str) -> dict[str, Any]:
        agent, deadline = caller(), calls.deadline()
        target = None  # the track found by the name given, by its id: asked again, it is the same track whatever it is called now
        for _ in range(SING_TRIES):  # checked, then asked of the song as it was checked, and kept only while it still is
            state = store.state
            require_unlocked(state)
            name, found = require_sings(state, agent, track if target is None else track_named(state, target))
            target = found["id"]
            line = singing.line(state, name)  # what the song cannot have sung is refused before it is asked
            why = vocal.unready()  # and what no page could render now, which no page is asked for
            if why is not None:
                raise BandroomError(why.code, why.message, where=why.where, hint=f"Nothing was asked. {why.hint}")
            number = ask_sing(ws, store, deadline, state["revision"], {"track": line.track, "input": line.input, "agent": agent, "made": utc_now()})
            if number is not None:
                break
        else:
            raise BandroomError("WORK_CONFLICT", "The song kept changing while the sing request was being checked and kept", hint="Nothing was asked. Ask again.")
        withdrawn = False
        try:  # the request is kept: whatever fails from here, it is told with it
            told = sing_steps(ws, store, deadline, number)
            until = min(monotonic() + CLAIM_SECONDS, deadline - SING_RESERVE_S)
            while not told["steps"] and monotonic() < until:
                await asyncio.sleep(SING_POLL_S)
                told = sing_steps(ws, store, deadline, number)
            if not told["steps"]:
                try:
                    sing_step(ws, store, deadline, number, WITHDRAWN, {"outcome": "not_claimed"}, utc_now(), unless=(CLAIMED, WITHDRAWN))
                    withdrawn = True
                except BandroomError as exc:
                    if exc.code != "SING_REQUEST_TAKEN":
                        raise
                    told = sing_steps(ws, store, deadline, number)  # a page claimed it as it was being withdrawn
            while not withdrawn and FINISHED not in told["steps"] and monotonic() < deadline - SING_RESERVE_S:  # how it ends, while the call may wait
                await asyncio.sleep(SING_POLL_S)
                told = sing_steps(ws, store, deadline, number)
        except BandroomError as exc:
            if exc.code == "NO_SUCH_REQUEST":
                raise BandroomError(
                    exc.code, f"Sing request {number} for {name} is no longer available in this work", where="track",
                    hint="Read the song again before asking again. Check the work, track and current recording.",
                ) from exc
            # A request is of the work it was asked in, by an id of that work alone: with that work gone, no read gives it
            gone = exc.code in ("WORK_REPLACED", "PROJECT_REPLACED", "NO_WORK")
            follow = "" if gone else (f"A studio page may still take it and render: get_state(detail='lyrics', track='{name}') gives the newest request "
                                      f"of the track, this one while its id is {number}. ")
            raise BandroomError(
                exc.code, f"Sing request {number} for {name} was kept; then: {exc.message}", where=exc.where, hint=f"{follow}{exc.hint or ''}".strip(),
            ) from exc
        if withdrawn:
            raise BandroomError(
                "SING_NOT_CLAIMED", f"Sing request {number} for {name} was kept, then withdrawn: no Studio tab for this work took it "
                f"within {CLAIM_SECONDS} seconds. Nothing will be rendered for it.", where="track",
                hint="Start the studio as this project's AGENTS.md says (studio, run with the command line the server's instructions give) "
                     "and open this work in the app’s embedded browser. Keep its tab open, then ask again.",
            )
        return {"track": name, "request": request_state({**told["request"], "steps": told["steps"]}),
                "hint": "get_state(detail='lyrics', track) gives the "
                        f"newest request of the track, this one only in this work when its id is {number}, and the render the track keeps now, "
                        "which may be a later one than this request's."}


def _reach(within: Range) -> str:
    """The values from a lowest to a highest, as a tool's description writes them: 0-127, or -64 to 63 across zero."""
    low, high = within
    return f"{low} to {high}" if low < 0 else f"{low}-{high}"


def _ranges(controls: dict[str, Range]) -> str:
    """Controls of expression with the values each takes, as a tool's description writes them: dyn -240 to 120, ..."""
    return ", ".join(f"{name} {_reach(within)}" for name, within in controls.items())


def _span(effect: str, setting: str) -> str:
    """The values an effect setting takes (``_reach``)."""
    parameter = SETTINGS[effect][setting]
    return _reach((parameter.low, parameter.high))


def _spans(effect: str, *settings: str) -> str:
    """Effect settings with the values each takes (``_span``), as a tool's description writes them: settings side by
    side that take the same values are named before them together ('level', 'rate': 0-127)."""
    return ", ".join(", ".join(f"'{s}'" for s in named) + f": {span}" for span, named in groupby(settings, key=lambda s: _span(effect, s)))


def _choices(effect: str, setting: str) -> str:
    """The choices of an effect setting, as a tool's description writes them: room1|room2|..."""
    return "|".join(map(str, SETTINGS[effect][setting].choices))


def _names(table: Iterable[str]) -> str:
    """The names of a table's settings, as a tool's description writes them: {'volume','pan',...}."""
    return "{" + ",".join(f"'{name}'" for name in table) + "}"


def _fields(effect: str) -> str:
    """What a typed effect has whatever its type (``_names``)."""
    return _names(FIELDS[effect])


def _mix_names() -> str:
    """A track's mix settings (``_names``)."""
    return _names(MIX_LEVELS)


def _mode_names() -> str:
    """The channel mode messages a track may send, as a tool's description writes them."""
    takes = {"mono_on": " with optional channels", "local_control": " with on (true or false)"}
    return ", ".join(name + takes.get(name, "") for name in MODE_MESSAGES)


def _tuning_span(setting: str) -> str:
    """The values a track's tuning setting takes, as a tool's description writes them: -100 to 100."""
    low, high, _ = TUNING_SETTINGS[setting]
    return f"{low} to {high}"


GUIDE_INDEX = "index"


def guide_topics() -> list[str]:
    return sorted(name[:-3] for name, _ in host.list_dir(guide_path("composing")) if name.endswith(".md") and name != f"{GUIDE_INDEX}.md")


def guide(topic: str | None) -> dict[str, Any]:
    """One page of the composing guide. No topic gives the overview."""
    topics = guide_topics()
    name = topic or GUIDE_INDEX
    if name != GUIDE_INDEX and name not in topics:
        raise BandroomError("UNKNOWN_TOPIC", f"There is no guide topic {topic!r}", where="topic", hint=f"Topics: {', '.join(topics)}.")
    text = host.read_text(guide_path("composing", f"{name}.md"))
    return {"topic": name, "topics": topics, "text": text}


def _main_only(agent: str, action: str) -> None:
    """Only the main agent manages works, save points and project settings (NOT_MAIN, as the write rules refuse a change
    that is the main agent's): known by its id (``workspace.MAIN_AGENT_ID``), since there may be no work to read its
    role from."""
    require(agent == MAIN_AGENT_ID, "NOT_MAIN", f"{agent} may not {action}", hint="Ask the main agent to do this.")


_HELD, _RESOURCES = "held", "resources"
# Each level of get_state: its view, what it is read with beside detail (passed to the view in this order), and what
# else the view reads, if anything: the engine's held state (``_HELD``, passed before them), or resources/ and the work
# (``_RESOURCES``: ``resources`` and ``evidence``, readers the view calls only when it needs them, and ``work``).
_GET_STATE: dict[str, tuple[Callable[..., dict[str, Any]], tuple[str, ...], str | None]] = {
    "summary": (views.summary, (), None),
    "song": (views.song_view, (), None),
    "track": (views.track_view, ("track",), None),
    "section": (views.section_view, ("section",), None),
    "notes": (views.notes_view, ("section", "track"), None),
    "clip": (views.clip_view, ("section", "track"), None),
    "performed": (views.performed_view, ("bars",), _HELD),
    "lyrics": (views.lyrics_view, ("track",), _RESOURCES),
    "melody": (views.melody_view, ("track",), None),
}
# What a level takes too, and answers without: the notes of a vocal track in some bars alone; the MIDI track of the file
# whose events a performed read gives beside what is held.
_MAY_TAKE = {"lyrics": ("bars",), "performed": ("track", "conductor")}
# What to give when a detail needs an argument left out, beside a section's or a track's name.
_NEEDED_HINTS = {
    "bars": "Give song bars, such as bars='9' or bars='9-12'.",
}


def _answer(body: dict[str, Any], *, is_error: bool = False, audio: bytes | None = None) -> dict[str, Any]:
    """Every answer of a tool, failure or not (an MCP CallToolResult, as JSON): the body as compact JSON text, so every
    client gives the agent the same thing once (the size of a text answer is the size of this text). An answer that
    gives audio has its WAV bytes after the text, as an audio item (base64, audio/wav), and nothing
    else."""
    content: list[dict[str, Any]] = [{"type": "text", "text": answer_text(body)}]
    if audio is not None:
        content.append({"type": "audio", "data": base64_text(audio), "mimeType": "audio/wav"})
    return {"content": content, "isError": is_error}


_SCALARS = {str: "string", int: "integer", float: "number", bool: "boolean"}  # a declared scalar, by its JSON type
_SAID = {"integer": "a whole number", "number": "a number", "string": "text", "boolean": "true or false", "object": "an object", "array": "a list"}


class Takes:
    """What one argument takes, read once from its declared type (``Takes.of``): its JSON schema (``schema``), whether
    a value is taken as it is (``takes``), which JSON kinds of value it takes (``kinds``) and how a refusal names what
    it takes (``said``) are all this one reading. It reads only what tools declare: ``Any``, ``None``, ``str``,
    ``int``, ``float``, ``bool``, a ``Literal`` of their values, ``list[T]``, ``dict[str, T]`` and unions of these
    (``Annotated`` as its type); any other declared type is refused as the tool is registered."""

    def __init__(self, kind: str, items: tuple[Takes, ...] = (), choices: tuple[Any, ...] = ()) -> None:
        self.kind = kind  # union, choice, array, object, any, null, or a scalar's JSON type
        self.items = items  # a union's options; an array's items or an object's values (one)
        self.choices = choices

    @classmethod
    def of(cls, annotation: Any) -> Takes:
        origin, args = get_origin(annotation), get_args(annotation)
        if origin is Annotated:
            return cls.of(args[0])
        if origin is Union or origin is types.UnionType:
            return cls("union", tuple(cls.of(option) for option in args))
        if origin is Literal:
            return cls("choice", choices=args)
        if origin is list and len(args) == 1:
            return cls("array", (cls.of(args[0]),))
        if origin is dict and len(args) == 2 and args[0] is str:
            return cls("object", (cls.of(args[1]),))
        if annotation is Any:
            return cls("any")
        if annotation is None or annotation is type(None):
            return cls("null")
        if annotation in _SCALARS:
            return cls(_SCALARS[annotation])
        raise TypeError(f"A tool argument cannot be declared as {annotation!r}")

    @property
    def schema(self) -> dict[str, Any]:
        """Its JSON schema, as a tool's input schema gives it."""
        if self.kind == "union":
            return {"anyOf": [option.schema for option in self.items]}
        if self.kind == "choice":
            kinds = {type(choice) for choice in self.choices}
            named = _SCALARS.get(next(iter(kinds))) if len(kinds) == 1 else None
            return {"enum": list(self.choices), **({"type": named} if named else {})}
        if self.kind == "array":
            return {"items": self.items[0].schema, "type": "array"}
        if self.kind == "object":
            return {"additionalProperties": True if self.items[0].kind == "any" else self.items[0].schema, "type": "object"}
        if self.kind == "any":
            return {}
        return {"type": self.kind}

    def takes(self, value: Any) -> bool:
        """Whether ``value`` is taken as it is: a whole number only as a whole number (not true, not 73.0), a number as
        a whole number or a fraction, text only as text (the text "null" included), true or false only as themselves, a
        list or an object only with every item of the type it takes, a choice only as one of its values."""
        if self.kind == "union":
            return any(option.takes(value) for option in self.items)
        if self.kind == "choice":
            return any(type(value) is type(choice) and value == choice for choice in self.choices)
        if self.kind == "array":
            return type(value) is list and all(self.items[0].takes(item) for item in value)
        if self.kind == "object":
            return type(value) is dict and all(type(key) is str and self.items[0].takes(item) for key, item in value.items())
        if self.kind == "any":
            return True
        if self.kind == "null":
            return value is None
        if self.kind == "number":
            return type(value) in (int, float)
        return _SCALARS.get(type(value)) == self.kind

    @property
    def kinds(self) -> frozenset[str]:
        """The JSON kinds of value it takes: ``int | str | dict[str, Any]`` takes integer, string and object."""
        if self.kind == "union":
            return frozenset().union(*(option.kinds for option in self.items))
        if self.kind == "choice":
            return frozenset(_SCALARS.get(type(choice), "any") for choice in self.choices)
        return frozenset({self.kind})

    def said(self) -> str:
        """What it takes, as a refusal names it: "a whole number or text", "a list of text", "one of: summary, song",
        with ", or leave it out" when it takes null."""
        if self.kind == "choice":
            return "one of: " + ", ".join(map(str, self.choices))
        options = self.items if self.kind == "union" else (self,)
        kinds = []
        for option in options:
            kind = option.schema.get("type")
            if kind == "array" and option.items[0].schema.get("type") not in (None, "object"):
                kinds.append(f"a list of {option.items[0].said()}")
            elif kind in _SAID:
                kinds.append(_SAID[kind])
        if _SAID["number"] in kinds and _SAID["integer"] in kinds:  # a number covers whole ones
            kinds.remove(_SAID["integer"])
        optional = ", or leave it out" if self.kind == "union" and any(option.kind == "null" for option in self.items) else ""
        return (" or ".join(kinds) or "a JSON value") + optional


_NOT_GIVEN = object()
_SHAPES = {list: "array", dict: "object"}


class ToolArguments:
    """How a tool's argument values are read, from its signature (``fn``: each parameter an argument, what it takes read
    once from its annotation (``Takes``), its default what it is left out as): the one reading Bandroom checks a call
    by, calls the tool with, lists the tool's input schema from (``schema``) and names a refusal by. Each value is taken
    strictly as its argument takes it (``Takes.takes``). Text holding a JSON list or object is read as that list or
    object only for an argument that takes that shape and no text, as some clients send them; a JSON null stays a null,
    and an argument left out keeps its default."""

    def __init__(self, fn: Callable[..., Any]) -> None:
        hints = get_type_hints(fn, include_extras=True)
        self.parameters = [(name, Takes.of(hints.get(name, Any)), parameter.default) for name, parameter in inspect.signature(fn).parameters.items()]
        properties = {}
        for name, takes, default in self.parameters:
            shown = takes.schema
            if default is not inspect.Parameter.empty:
                shown["default"] = default
            shown["title"] = name.replace("_", " ").title()
            properties[name] = dict(sorted(shown.items()))
        required = [name for name, _, default in self.parameters if default is inspect.Parameter.empty]
        self.schema = {"properties": properties, **({"required": required} if required else {}),
                       "title": f"{fn.__name__}Arguments", "type": "object"}

    def values(self, given: dict[str, Any]) -> dict[str, Any]:
        """The values the tool is called with, by argument; BAD_ARGUMENT naming, in the order of the signature, each
        argument whose value is not taken or that is required and left out, with what it takes."""
        values: dict[str, Any] = {}
        wrong: dict[str, str] = {}
        for name, takes, default in self.parameters:
            value = given.get(name, _NOT_GIVEN)
            if isinstance(value, str) and "string" not in takes.kinds and takes.kinds & {"array", "object"}:
                try:
                    parsed = json.loads(value)
                except (ValueError, RecursionError):
                    parsed = None
                if _SHAPES.get(type(parsed)) in takes.kinds:
                    value = parsed
            if value is _NOT_GIVEN:
                if default is inspect.Parameter.empty:
                    wrong[name] = f"{name} is required and takes {takes.said()}"
                else:
                    values[name] = default
            elif takes.takes(value):
                values[name] = value
            else:
                wrong[name] = f"{name} takes {takes.said()}"
        if wrong:
            raise BandroomError("BAD_ARGUMENT", "; ".join(wrong.values()), where=next(iter(wrong)), hint="The tool's description says what each argument means.")
        return values


ADMITTED = 128  # the calls one server takes at once: what it starts with and the most it holds
REFILL = 16  # the calls it takes again each second, continuously


class Admission:
    """How fast one server takes calls to its tools, held in memory while it runs (a token bucket): it starts with
    ``ADMITTED`` calls and gains ``REFILL`` a second, up to ``ADMITTED``, so bursts of composing and listening are taken
    and only a loop of calls faster than that is refused. Nothing is counted per agent, argument or session, and
    nothing is kept when the server stops. ``clock`` is the time it goes by (``time.monotonic``)."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._left = float(ADMITTED)
        self._at = clock()

    def wait(self) -> float:
        """0 when a call is taken now (and counted), or the seconds until one can be: the call is not counted."""
        now = self._clock()
        self._left = min(float(ADMITTED), self._left + (now - self._at) * REFILL)
        self._at = now
        if self._left >= 1:
            self._left -= 1
            return 0.0
        return (1 - self._left) / REFILL


def _too_many(wait: float) -> BandroomError:
    seconds = math.ceil(wait)
    return BandroomError(
        "TOO_MANY_CALLS",
        f"Tool calls are coming faster than this Bandroom server takes them ({ADMITTED} at once, then {REFILL} a second)",
        where="tool",
        hint=f"Nothing was done for this call. Wait {seconds} second{'' if seconds == 1 else 's'}, then make it again.",
    )


@functools.total_ordering
class _Tool:
    """A registered tool: its name, title, description, effects, how its arguments are read (``ToolArguments``) and its function."""

    def __init__(self, fn: Callable[..., Any], title: str, description: str, *, additive: bool) -> None:
        self.title, self.additive = title, additive
        self.name, self.description, self.fn = fn.__name__, description, fn
        self.arguments = ToolArguments(fn)
        self.external = self.name in ("download_singing_engine", "download_transcription", "download_separation")
        self.read_only = not self.external and self.name not in PROJECT_WRITES and self.name not in WORK_WRITES
        self.reference = self.read_only and "file" in self.arguments.schema["properties"]
        if self.reference:
            self.description += " Give file to inspect a work by filename without selecting it for edits."

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Tool) and self.name == other.name

    def __lt__(self, other: _Tool) -> bool:
        return self.name < other.name

    def listed(self) -> dict[str, Any]:
        """The tool as the server lists it (an MCP Tool, as JSON)."""
        # Reads can advance the shared notification cursor (Calls.answer) without editing the work or writing
        # an export. Only consented component downloads contact a remote service.
        return {
            "name": self.name, "title": self.title, "description": self.description, "inputSchema": self.arguments.schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": not self.read_only and not self.additive,
                "openWorldHint": self.external,
            },
        }


# Only work writes require a confirmed target. Every named read inspects one file independently.
PROJECT_WRITES = frozenset({"transcribe", "separate_stems", "update_manual", "set_soundfont", "open_work", "create_work"})
WORK_WRITES = frozenset({
    "set_structure", "set_song_info", "set_effects", "create_track", "write_clips", "patch_midi", "write_lyrics", "write_expression", "set_track", "delete_track",
    "create_tag", "set_tag", "delete_tag", "restore_tag", "write_memo", "delete_memo", "restore_memo", "import_midi", "export_midi", "export_wav", "sing",
    "copy_work", "save_point",
})


class BandroomServer:
    """The MCP server's tools. Every failure of a call comes back as {code, message, where, hint}: a call to a tool made
    faster than the server takes calls (``Admission``) is refused before anything else, the tool's name and argument
    names are checked against what the tool takes, argument values against their types, a tool's own refusal is passed
    on as it is, and anything that breaks unexpectedly is INTERNAL_ERROR (details go to the server's error output).
    ``name``, ``version`` and ``instructions`` are what the server tells a client as it starts (``bandroom.server``)."""

    calls: Calls  # who makes each call and what every answer ends with (``register_tools``)

    def __init__(self, name: str, *, version: str, instructions: str) -> None:
        self.name, self.version, self.instructions = name, version, instructions
        self._tools: dict[str, _Tool] = {}
        self.admission = Admission()

    def add_tool(self, fn: Callable[..., Any], *, title: str, description: str, additive: bool) -> None:
        """Register a tool, with how its argument values are read (``ToolArguments``): the one reading Bandroom checks
        them by and calls the tool with."""
        self._tools[fn.__name__] = _Tool(fn, title, description, additive=additive)

    def list_tools(self) -> list[dict[str, Any]]:
        """Every tool, as the server lists them, in the order they were registered."""
        return [tool.listed() for tool in self._tools.values()]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None, decided_from: str | None = None) -> dict[str, Any]:
        """Run one call on its selected work or a named reference. Only open_work can change a selection."""
        deadline = call_deadline()  # as the call is dispatched
        accepted = {tool: registered.arguments.schema["properties"] for tool, registered in self._tools.items()}
        if name in accepted and (wait := self.admission.wait()) > 0:
            # refused as it comes, before the caller is identified: nothing is done, read or told, so the news it has
            # not seen is told by its next call
            return _answer(_too_many(wait).to_dict(), is_error=True)
        agent, unidentified = self.calls.identify()  # once per call taken, before its checks, so every answer can carry the news
        reference = name in self._tools and self._tools[name].reference and (arguments or {}).get("file") is not None
        read: list[works.WorkFile] = []
        try:
            if name not in accepted:
                raise BandroomError("UNKNOWN_TOOL", f"No tool named {name!r}", where="tool", hint=f"The tools: {', '.join(sorted(accepted))}.")
            check_argument_names(name, (arguments or {}).keys(), set(accepted[name]))
            tool = self._tools[name]
            # Values are taken as they are, as the studio and the write rules take them: no true for 1, 73.0 for 73, "12"
            # for 12 or the text "null" for null (``ToolArguments``).
            values = tool.arguments.values(arguments or {})
            if agent is None:
                raise unidentified or _unexpected("Identifying the caller")
            calls = self.calls
            if name in WORK_WRITES:
                require(decided_from is None or decided_from == calls.context(), "WORK_REPLACED",
                        "The selected work or its confirmation changed while this call waited.", where="work", hint=works.CONFIRM_TARGET)
                require(calls.selection != "pending", "WORK_REPLACED", "This connection has selected a new work.",
                        where="work", hint=works.CONFIRM_TARGET)
            target = None if reference else calls.target
            file = values["file"] if reference else target.file if target else None
            with calls.made_by(agent, deadline), calls.store.expecting(target.id if target else None, file=file), calls.store.reads() as read:
                made = tool.fn(**values)
                if inspect.isawaitable(made):
                    made = await made
            work = read[0] if read else None if reference else calls.target
            body = made.said if isinstance(made, (SongRead, Output)) else made
            if reference and work is not None:
                body = {**body, "file": work.file}
            answer = calls.answer(agent, body, work=work, output=made if isinstance(made, Output) else None)
            if read and not reference:
                calls.target = work
                if isinstance(made, SongRead) and calls.selection == "pending":
                    calls.selection = "confirmed"
            return answer
        except BandroomError as exc:
            error = exc
        except Exception as exc:
            logging.getLogger(__name__).error("Tool %s failed", name, exc_info=exc)
            error = _unexpected(name)
        work = read[0] if read else None if reference else self.calls.target
        return self.calls.answer(agent, error.to_dict(), is_error=True, work=work)


def _unexpected(what: str) -> BandroomError:
    return BandroomError(
        "INTERNAL_ERROR",
        f"{what} failed unexpectedly",
        hint=f"What this call did is not known: tell the person. The main agent can run `{COMMAND} doctor` in the project "
             "folder to check the project; if that does not resolve it, stop this task.",
    )


def unexpected_answer(what: str) -> dict[str, Any]:
    """The answer of a call no tool's own answer could be made for (``_unexpected``): why goes to the error output."""
    return _answer(_unexpected(what).to_dict(), is_error=True)
