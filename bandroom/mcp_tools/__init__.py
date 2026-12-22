"""MCP tools. ``BandroomServer.call_tool`` admits each call to a known tool (``Admission``), identifies the caller
once per call, and ``Calls.answer`` finishes every answer, failure or not; the tool checks its input and calls core."""

from __future__ import annotations

import contextvars
import functools
import json
import logging
import math
import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import groupby
from time import monotonic
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.func_metadata import FuncMetadata
from mcp.types import AudioContent, CallToolResult, TextContent
from pydantic import ValidationError

from bandroom.core import tagging, tags, views
from bandroom.core.answers import answer_text, write_answer
from bandroom.core.events import EventStore
from bandroom.core import history as song_history
from bandroom.core.exports import call_deadline, export_project
from bandroom.core.project import guide_file
from bandroom.core.selection import load_selection
from bandroom.core.sounds import sound_list
from bandroom.core.tool_input import check_argument_names, supplied
from bandroom.core.resources import voices_view
from bandroom.core.vocals import Work
from bandroom.engine import held as engine_held, observe_resources, work_read
from bandroom.soundfont import request_sounds, soundfont_folder, soundfont_sounds, soundfont_list
from bandroom.core.tracks import create_track as add_track
from bandroom.core.tracks import delete_track as remove_track
from bandroom.core.tracks import set_track as change_track
from bandroom.core.layout import song_layout
from bandroom.core.lyrics import VOCAL_MIX
from bandroom.core.state import CLIPS_WRITTEN, EFFECTS_SET, LYRICS_WRITTEN, SONG_INFO_SET, SONG_UNSETTABLE, STRUCTURE_SET, TRACK_UNSETTABLE, TUNING_SETTINGS, agents
from bandroom.core.rules import MODE_MESSAGES, SEQUENCE_NUMBERS, SMPTE_RATES
from bandroom.dsl.automation import DEFAULT_BEND_RANGE, MAX_BEND_RANGE
from bandroom.dsl.compile_notes import MIN_VELOCITY
from bandroom.dsl.parse import PPQ
from bandroom.errors import BandroomError
from bandroom.export.effects import SETTINGS
from bandroom.export.mix import MIX_LEVELS
from bandroom.jsonutil import base64_text, either
from bandroom.listening import GIVEN, Output, common_output
from bandroom.midi.numbers import BYTE_MAX, CENTER_7_BIT, DATA_BYTE_MAX, DATA_BYTE_MIN, DATA_BYTE_VALUES
from bandroom.workspace import CONFIG_HINT, TOKEN_ENV, Workspace, agent_for_token, keep_seen, last_seen, load_config, seen_revisions


class Calls:
    """Who makes each call to this server, and what every answer ends with. ``token`` is the one the client started
    this server with; it says which agent is calling."""

    def __init__(self, store: EventStore, ws: Workspace, token: str | None) -> None:
        self.store, self.ws, self.token = store, ws, token
        self._calling: contextvars.ContextVar[tuple[str, float]] = contextvars.ContextVar("calling")

    def identify(self) -> tuple[str | None, BandroomError | None]:
        """The calling agent, or why there is none: told after the call's name and arguments are checked, so a call
        that is wrong in itself is told that first. The agent is named by the settings kept in the project folder, so
        that folder must still hold the log this server reads (``EventStore.project_at``): in a folder that holds
        another project now, no call is made (PROJECT_REPLACED)."""
        try:
            self.store.project_at(self.ws.db_path, where="project")
            return identify(self.token, self.ws), None
        except BandroomError as exc:
            return None, exc
        except Exception as exc:
            logging.getLogger(__name__).error("Identifying the caller failed", exc_info=exc)
            return None, _unexpected("Identifying the caller")

    @contextmanager
    def made_by(self, agent: str, deadline: float) -> Iterator[None]:
        """The tool's own work, done as ``agent`` (``caller``) and only inside this, with the engine's part of it done
        before ``deadline`` (``deadline``), the one the call took as it was dispatched."""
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

    def answer(self, agent: str | None, body: dict[str, Any], *, is_error: bool = False, output: Output | None = None) -> CallToolResult:
        """Every answer of a call, failure or not. An identified caller's carries what others changed after the
        revision it was last answered at (``changes_by_others``) at its top level, beside everything else it says. One
        state read after the call's own work gives both the end of what is told and where tags are now, so whatever is
        recorded later is told next time; the first answer tells nothing and begins from there. The answer is made
        before its revision is kept as seen, so an answer that cannot be made is not taken as told: that failure is
        raised as it is. The seen-revision file is the folder's, so it is read and kept only while the folder holds the
        log this server reads (``EventStore.log_at``): a folder moved or swapped since is one whose file cannot be
        read. A seen-revision file that cannot be read or written does not change what the call did: the
        answer goes out as it is (with the news when only keeping failed), the file is left as it is, and why goes to
        the error output.

        An answer that gives a common audio output (``output``) is made only as the output is released
        (``Output.release``): with the person's permission checked at that moment, its id in the answer and the output
        kept in the project, on every path an answer can take, so no answer with audio exists unless the output was
        released. An output refused or not kept raises, so the call is answered as a failure, without audio; one
        released stays released whatever happens to the seen revision."""

        def made_of(told: dict[str, Any]) -> CallToolResult:
            if output is None:
                return _answer(told, is_error=is_error)
            return output.release(lambda output_id: _answer({"output_id": output_id, **told, "given": GIVEN}, audio=output.wav))

        if agent is None:
            return made_of(body)
        told: dict[str, Any] | None = None
        made: CallToolResult | None = None
        try:
            if self.store.log_at(self.ws.db_path) is None:
                raise ValueError(f"{self.ws.db_path} is not the event log this server has open: its revisions are not this folder's")
            with seen_revisions(self.ws) as seen:
                since = last_seen(seen, agent)
                state = self.store.state
                others = song_history.changes_by_others(self.store, agent, since, state) if since is not None else None
                told = {**body, "changes_by_others": others} if others else body
                made = made_of(told)
                keep_seen(self.ws, seen, agent, state["revision"])
        except Exception as exc:
            if told is not None and made is None:
                raise  # the answer itself could not be made
            logging.getLogger(__name__).error("What %s has seen could not be read or kept", agent, exc_info=exc)
        return made if made is not None else made_of(body)


def register_tools(mcp: BandroomServer, store: EventStore, ws: Workspace, token: str | None) -> None:
    """``token`` is the one the client started this server with; it says which agent is calling."""

    calls = mcp.calls = Calls(store, ws, token)
    caller = calls.caller

    def tool(description: str) -> Callable[[Callable[..., dict[str, Any] | Output]], Any]:
        """Register a tool: its answer is finished by ``Calls.answer``, as the agent ``BandroomServer.call_tool``
        identified. A failure is answered by ``BandroomServer`` the same way. A tool that makes a common audio output
        returns it (``Output``), and its answer gives it as it is released."""

        def register(fn: Callable[..., dict[str, Any] | Output]) -> Any:
            @functools.wraps(fn)
            def run(*args: Any, **kwargs: Any) -> CallToolResult:
                made = fn(*args, **kwargs)
                if isinstance(made, Output):
                    return calls.answer(caller(), made.said, output=made)
                return calls.answer(caller(), made)

            return mcp.tool(description=description, structured_output=False)(run)

        return register

    @tool("Confirm who you are in this project (agent id and role) and get a short summary of the song. Call this first.")
    def join() -> dict[str, Any]:
        agent_id = caller()
        state = store.state
        body = agents(state).get(agent_id, {})
        return {"agent_id": agent_id, "role": body.get("role"), "song": views.song_brief(state, song_layout(state))}

    @tool(
        "Read the song. detail='summary' (default): the opening tempo, key and time signature, occurrence order, track instruments and owners, agents and counts. "
        "detail='song': song info including starting_values, section names, chords, effects and the library, every lyrics with how its fit stands, "
        "and what the song keeps but does not play (not_played). "
        "detail='track': one track whole, with its style, mix, settings, the sections it plays and what it keeps but does not play (needs track). "
        "detail='section': grid, chords, defaults, clips and occurrence_settings in one section (needs section). "
        "detail='notes': the notes of the clip of one track in one section that start on its bars and beats, as written (needs section and track). "
        "detail='clip': that clip exactly as written, with note lyrics, release velocities and automation, and the part of it kept but not played (not_played); "
        "edit it and send it back with write_clips (the kept part stays as it is). A section left out of the song keeps its clips, and they can be read here. "
        "detail='performed': what plays over song bars (needs bars, '9' or '9-12'): each bar's written address, transition, time signature, seconds, "
        "tempo and key, and what the synthesizer holds: the system and effects, and each track's sound and values. The first bar gives every value, "
        "a later bar what changed; a value that moves inside a bar is [position, value] from the bar's start (get_guide('performed')). "
        "detail='lyrics': lyrics whole (needs lyrics, their name): text, language, marks, voice, vocoder, how their fit stands (state: current, stale or none) "
        "and, when current, each syllable with its notes and where it is sung; with a voice or vocoder, what is known of them in Resources/ (resources); "
        "their mix; and their sung line, which the person makes in the studio: line current, stale (made before a change to the words, voice, vocoder, "
        "notes or tempo), none, or unreadable, apart from what they need before they can be sung at all (needs: fit, voice, vocoder). "
        "detail='melody': the notes a track plays, numbered in the order it plays them over the whole song, with the melody identity a fit is "
        "written with and what its lyrics sing on them (needs track; get_guide('lyrics'))."
    )
    def get_state(
        detail: Literal[tuple(_GET_STATE)] = "summary",  # type: ignore[valid-type]
        section: str | None = None,
        track: str | None = None,
        bars: str | None = None,
        lyrics: str | None = None,
    ) -> dict[str, Any]:
        given = {"section": section, "track": track, "bars": bars, "lyrics": lyrics}
        view, takes, reads = _GET_STATE[detail]
        for name, value in given.items():
            if value is None and name in takes:
                raise BandroomError(
                    "BAD_ARGUMENT", f"detail='{detail}' needs {name}", where=name, hint=_NEEDED_HINTS.get(name, "Use a name from the song's occurrences or tracks.")
                )
            if value is not None and name not in takes:
                others = ", ".join(f"detail='{d}'" for d, (_, its, _) in _GET_STATE.items() if name in its)
                raise BandroomError(
                    "BAD_ARGUMENT",
                    f"detail='{detail}' takes no {name}",
                    where=name,
                    hint=f"Leave {name} out, or use a detail that takes it: {others}.",
                )
        state = store.state  # one read: a performed read's held values are of this state's performance
        named = [given[name] for name in takes]
        if reads == _HELD:
            return view(state, engine_held(ws, state, deadline=calls.deadline()), *named)
        if reads == _RESOURCES:  # Resources/ read only if the view needs it: lyrics that name a voice or vocoder
            work: Work | BandroomError
            try:  # the work's rows are told with the state of the revision they were read at
                work = work_read(ws, store, calls.deadline())
                state = store.state_of(work.revision)
            except BandroomError as exc:  # a replaced folder too: the opened log's lyrics, nothing of the folder's
                work = exc  # told as such, never as no line
            return view(state, *named, resources=functools.partial(observe_resources, ws, store, calls.deadline()), work=work)
        return view(state, *named)

    @tool(
        "Edit shared sections, the order of occurrences, or settings for an occurrence. "
        "sections: rows with name and optional bars, written_bars, copy_of, time_sig, time_sig_changes, bpm, key, chords or unset. "
        "occurrences: the whole playing order, with section and id (null inserts a visit). "
        "occurrence_settings: rows with occurrence ({id} or {last: section}), transpose, repeat_bars, appended_bars, tempo_map, key_changes or unset. "
        "A length is written and played apart: bars (or a repeat's count) is how much plays, written_bars (written_count) how much is written; "
        "lowering only what plays keeps the tempo, key and curves of what still plays. "
        "If a change would lose written positions, the error lists what and the time_sig_resolution choices that can run, if any. "
        "Read the structure guide and use get_state detail='section' to read back edits. Main agent only."
    )
    def set_structure(
        sections: list[dict[str, Any]] | None = None,
        occurrences: list[dict[str, Any]] | None = None,
        occurrence_settings: list[dict[str, Any]] | None = None,
        time_sig_resolution: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        given = {"sections": sections, "occurrences": occurrences, "occurrence_settings": occurrence_settings, "time_sig_resolution": time_sig_resolution}
        return write_answer(store.append(caller(), STRUCTURE_SET, supplied(given)))

    @tool(
        "Change the song's title, bpm, key, time_sig or MIDI metadata. Give only what should change. "
        "bpm and key are fallbacks where sections supply no value. time_sig is the default for new sections. "
        "The reply shows how the song opens and starting_values shows the stored bpm, key and time_sig. "
        f"Also written into the MIDI file: copyright (text), sequence_number ({SEQUENCE_NUMBERS[0]}-{SEQUENCE_NUMBERS[1]}), smpte_offset (where the song starts on an SMPTE clock: "
        f"{{'frame_rate': {'|'.join(map(str, SMPTE_RATES))}, 'hours', 'minutes', 'seconds', 'frames', 'fractional_frames'}}), and the whole lists of "
        "markers, cue_points and texts, each [{'bar': 9, 'beat': 1, 'tick': 0, 'text': '...'}] (bar over the whole song; beat and tick optional; "
        "an empty list removes them; section names are already markers). "
        "system_exclusive: the whole list of system exclusive messages, each at a position: {'bar': 1, 'message': 'gs_reset'} (a reset message, gs_reset or gm_on: it undoes what was sent before it, so put it first at bar 1) or {'bar': 9, 'data': [65, 16, 66, ...]} (the bytes between F0 and F7, the manufacturer ID first, each " f"{DATA_BYTE_MIN}-{DATA_BYTE_MAX}" "), sent before the channel messages at that point; an empty list removes them. sequencer_specific: the whole list of sequencer-specific meta events, [{'bar': 1, 'data': [0, 0, 65, ...]}] (a manufacturer ID first, each byte 0-" f"{BYTE_MAX}" "). "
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
        markers: list[dict[str, Any]] | None = None,
        cue_points: list[dict[str, Any]] | None = None,
        texts: list[dict[str, Any]] | None = None,
        system_exclusive: list[dict[str, Any]] | None = None,
        sequencer_specific: list[dict[str, Any]] | None = None,
        unset: list[str] | None = None,
    ) -> dict[str, Any]:
        given = {
            "title": title, "key": key, "time_sig": time_sig, "bpm": bpm,
            "copyright": copyright, "sequence_number": sequence_number, "smpte_offset": smpte_offset,
            "markers": markers, "cue_points": cue_points, "texts": texts, "system_exclusive": system_exclusive,
            "sequencer_specific": sequencer_specific, "unset": unset,
        }
        return write_answer(store.append(caller(), SONG_INFO_SET, supplied(given)))

    @tool(
        "Choose the reverb, chorus and delay the whole song uses (tracks send into them with their mix settings) and set its equalizer; "
        "these are Roland GS effects. Give only what should change. "
        f"reverb: {{'type': {_choices('reverb', 'type')}, 'time': {_span('reverb', 'time')} (length), 'level': {_span('reverb', 'level')}, "
        f"'character': {_span('reverb', 'character')}, 'damping': {_span('reverb', 'damping')} (higher is darker), {_spans('reverb', 'pre_delay', 'delay_feedback')}}}. "
        f"chorus: {{'type': {_choices('chorus', 'type')}, "
        f"{_spans('chorus', 'level', 'rate', 'depth', 'feedback', 'delay', 'to_reverb', 'to_delay')}, 'damping': {_span('chorus', 'damping')}}}. "
        f"delay: {{'type': {_choices('delay', 'type')}, 'time': {_span('delay', 'time')} (0.1 ms to 1 s), "
        f"{_spans('delay', 'left_ratio', 'right_ratio')} (24ths of time), {_spans('delay', 'center_level', 'left_level', 'right_level', 'level', 'to_reverb')}, "
        f"'feedback': {_span('delay', 'feedback')}, 'damping': {_span('delay', 'damping')}}}. eq: {{'low_frequency': {_choices('eq', 'low_frequency')}, 'low_gain': {_span('eq', 'low_gain')} (dB), "
        f"'high_frequency': {_choices('eq', 'high_frequency')}, 'high_gain': {_span('eq', 'high_gain')}}}; it shapes the tracks whose gs.eq is on (the default). "
        "A type brings its own values for every setting you have not set yourself; settings you set stay when the type changes. "
        "null for a setting returns it to the type's own value. unset: names of effects to return whole to the synthesizer's own (a GS synthesizer starts with hall2, chorus3, delay1 and a flat eq; get_state detail='performed' shows the studio's); "
        "settings given for it in the same call are applied after it is unset. Main agent only."
    )
    def set_effects(
        reverb: dict[str, Any] | None = None,
        chorus: dict[str, Any] | None = None,
        delay: dict[str, Any] | None = None,
        eq: dict[str, Any] | None = None,
        unset: list[str] | None = None,
    ) -> dict[str, Any]:
        payload = {"reverb": reverb, "chorus": chorus, "delay": delay, "eq": eq, "unset": unset}
        return write_answer(store.append(caller(), EFFECTS_SET, payload))

    @tool(
        "Add a track. track: its name, any text but empty; a short one such as Piano or Drums is easiest to call it by. "
        "instrument: a General MIDI program number (" f"{DATA_BYTE_MIN}-{DATA_BYTE_MAX}" ") or its exact name ('Acoustic Grand Piano', 'Electric Bass (finger)', 'Cello'; "
        "get_guide('instruments') lists them), 'drums' for the drum kit, a sound's name from get_sounds, or the numbers to send: "
        "{'program': 0, 'bank': 121, 'bank_lsb': 1} (bank select MSB and LSB), {'program': 25, 'drums': true} for a drum kit. "
        "style: free text on how the track should be played, kept with the track (it does not change the sound). "
        f"mix: the track's own mix settings, any of {_mix_names()}, each {DATA_BYTE_MIN}-{DATA_BYTE_MAX} (pan 0 left, {CENTER_7_BIT} center, {DATA_BYTE_MAX} right; "
        "reverb, chorus and delay are how much it sends into the song's effects); "
        f"left out, the instrument's default is used. bend_range: how far pitch bends reach, in semitones (default {DEFAULT_BEND_RANGE}, 0 to {MAX_BEND_RANGE}; a fraction is sent as cents). "
        f"fine_tuning (cents, {_tuning_span('fine_tuning')}), coarse_tuning (semitones, {_tuning_span('coarse_tuning')}) and modulation_depth_range (semitones, the vibrato depth "
        "asked for at full modulation; the synthesizer decides how far the pitch moves) tune the track's channel. "
        "gs: settings a Roland GS synthesizer keeps for the track's part (get_guide('channel')), e.g. {'scale_tuning': [0, -10, ...], 'eq': false}. "
        "soundfont: play the instrument from this soundfont (its path from get_sounds) instead of the default one; the instrument is then "
        "that soundfont's sound of that name, or its sound at that General MIDI program. Main agent only."
    )
    def create_track(
        track: str,
        instrument: int | str | dict[str, Any],
        style: str = "",
        mix: dict[str, Any] | None = None,
        bend_range: int | float | None = None,
        fine_tuning: int | float | None = None,
        coarse_tuning: int | float | None = None,
        modulation_depth_range: int | float | None = None,
        gs: dict[str, Any] | None = None,
        soundfont: str | None = None,
    ) -> dict[str, Any]:
        made = add_track(
            store, caller(), track, instrument, style, mix=mix, bend_range=bend_range, fine_tuning=fine_tuning, coarse_tuning=coarse_tuning,
            modulation_depth_range=modulation_depth_range, gs=gs, soundfont=soundfont, sounds=request_sounds(ws),
        )
        return made

    @tool(
        "Write notes: one clip per section on one track; a clip replaces that track's earlier clip for the section, except the notes and points it "
        "keeps on bars or beats the section does not have now (not_played), which stay. "
        "clips: [{'section': 'A', 'kind': 'notes', 'notes': [{'position': '1:1:0', 'pitch': 'C4', 'duration': '4n', 'velocity': 90}]}]. "
        f"position is bar:beat:tick from the section start ({PPQ} ticks per quarter note); duration is 4n/8n/16n, dotted 4n., triplet 8t, or ticks; "
        f"velocity {MIN_VELOCITY}-{DATA_BYTE_MAX}; optional release_velocity and lyric (a note lyric: text the MIDI file carries on that note; words a voice sings are write_lyrics'). A clip may also hold automation: controllers, bend, pressure, "
        "key_pressure (per pitch) and parameters (NRPN values) (get_guide('automation')); unset: names of those fields to take away whole, kept points included. "
        "Nothing is written if any clip is wrong; the error says where. "
        "Only the track's owner may write: a new track is the main agent's, and the person can lock it in the studio (owner human) and unlock it again. Read get_guide('tools') for the full format and get_guide('performance') to make it sound played."
    )
    def write_clips(track: str, clips: list[dict[str, Any]]) -> dict[str, Any]:
        return write_answer(store.append(caller(), CLIPS_WRITTEN, {"track": track, "clips": clips}))

    @tool(
        "Write lyrics: words kept apart from the notes, under a name (lyrics), written whole each time; give only the name (no text) to take them away. "
        "text: the words as they are sung and shown, line ends included. language: a BCP 47 tag for the whole text (en, ja, ko). "
        "marks: ranges of the text with their own language or a pronunciation hint, [{'from': 6, 'to': 11, 'language': 'en', 'hint': '...'}]. "
        "voice: the voicebank that sings them, and vocoder: the vocoder they are sung with, each by its folder's path inside the project's Resources/ "
        "folder, as get_voices lists them (kept as given, whether or not it is there; no vocoder is chosen unless you give one). "
        "fit: which notes of one track sing them, {'track': 'Vocal', 'melody': the identity get_state(detail='melody', track) gives, "
        "'syllables': [[end, [note numbers]], ...]}: each syllable is the text from where the one before ended up to end, sung on those notes, "
        "the first its onset and the rest holding it ([] for text not sung). Notes not listed are not sung. Every place in the text counts its "
        "characters (code points) from 0. "
        "A change to the melody leaves the lyrics as they are and their fit stale (write answers list lyrics_stale): read the melody again and write the fit again. "
        f"mix: how loud their sung line is heard and where, {{'volume', 'pan'}}, each {DATA_BYTE_MIN}-{DATA_BYTE_MAX} (default volume {VOCAL_MIX['volume']}, "
        f"pan {VOCAL_MIX['pan']} center; 0 volume is silent); it is no part of what is sung, so changing it needs no new line. "
        "Whoever owns a track writes what it sings; lyrics no track sings are the main agent's. Read get_guide('lyrics')."
    )
    def write_lyrics(
        lyrics: str,
        text: str | None = None,
        language: str | None = None,
        marks: list[dict[str, Any]] | None = None,
        voice: str | None = None,
        vocoder: str | None = None,
        fit: dict[str, Any] | None = None,
        mix: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        given = {"lyrics": lyrics, "text": text, "language": language, "marks": marks, "voice": voice, "vocoder": vocoder, "fit": fit, "mix": mix}
        return write_answer(store.append(caller(), LYRICS_WRITTEN, supplied(given)))

    @tool(
        "Change a track: give only what should change. instrument: as in create_track (a General MIDI program number or name, a sound's name, "
        "or numbers such as {'program': 0, 'bank_lsb': 1}; drum tracks stay drum kits). style: free text on how the track should be played. "
        f"mix: any of {_mix_names()}, each {DATA_BYTE_MIN}-{DATA_BYTE_MAX} (pan 0 left, {CENTER_7_BIT} center, {DATA_BYTE_MAX} right); null for a setting returns it to the instrument's default. "
        f"bend_range: how far pitch bends reach, in semitones (0 to {MAX_BEND_RANGE}). fine_tuning (cents), coarse_tuning (semitones) and modulation_depth_range (semitones): "
        "the channel's tuning. gs: GS part settings, as in create_track; null for a setting returns it to the synthesizer's own. new_name: a new name for the track (any text but empty). "
        "instrument_changes: the whole list of positions where the track switches instrument during the song, "
        "e.g. [{'bar': 17, 'instrument': 'String Ensemble 1'}, {'bar': 25, 'beat': 3, 'instrument': 'Mellow Grand Piano'}] (bar over the whole song; beat and tick optional); "
        "the track's instrument plays from the start, an empty list removes them. soundfont: where instrument comes from (see create_track); "
        "a change may also name its own 'soundfont'. "
        "mode_messages: the whole list of channel mode messages, e.g. [{'bar': 1, 'message': 'mono_on'}, {'bar': 33, 'message': 'all_notes_off'}] "
        f"({_mode_names()}). "
        "program_name, device_name: names written into the MIDI file for the track's program and the device it is meant for. "
        "texts: the whole list of text events on the track, [{'bar': 9, 'beat': 1, 'tick': 0, 'text': '...'}] (an empty list removes them). "
        "system_exclusive and sequencer_specific: the whole lists, as in set_song_info, on the track's own MIDI track. "
        "A whole list replaces its playing entries; entries listed in not_played stay. "
        f"unset: names of {either(TRACK_UNSETTABLE)} to take away, or of a list to take away whole, what is kept included. "
        "The notes stay as they are. Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
    )
    def set_track(
        track: str,
        instrument: int | str | dict[str, Any] | None = None,
        style: str | None = None,
        mix: dict[str, Any] | None = None,
        bend_range: int | float | None = None,
        fine_tuning: int | float | None = None,
        coarse_tuning: int | float | None = None,
        modulation_depth_range: int | float | None = None,
        gs: dict[str, Any] | None = None,
        new_name: str | None = None,
        instrument_changes: list[dict[str, Any]] | None = None,
        mode_messages: list[dict[str, Any]] | None = None,
        soundfont: str | None = None,
        program_name: str | None = None,
        device_name: str | None = None,
        texts: list[dict[str, Any]] | None = None,
        system_exclusive: list[dict[str, Any]] | None = None,
        sequencer_specific: list[dict[str, Any]] | None = None,
        unset: list[str] | None = None,
    ) -> dict[str, Any]:
        return change_track(
            store, caller(), track, instrument=instrument, style=style, mix=mix, bend_range=bend_range, fine_tuning=fine_tuning,
            coarse_tuning=coarse_tuning, modulation_depth_range=modulation_depth_range, gs=gs, new_name=new_name,
            instrument_changes=instrument_changes, mode_messages=mode_messages, soundfont=soundfont, program_name=program_name,
            device_name=device_name, texts=texts, system_exclusive=system_exclusive, sequencer_specific=sequencer_specific, unset=unset, sounds=request_sounds(ws),
        )

    @tool(
        "Delete a track and all its clips. A revert brings them back. "
        "Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
    )
    def delete_track(track: str) -> dict[str, Any]:
        return remove_track(store, caller(), track)

    @tool(
        "List the soundfonts in the project's soundfonts/ folder (subfolders too) "
        "and the sounds one of them offers beyond the " f"{DATA_BYTE_VALUES}" " General MIDI ones: variations of a program "
        "(another sound at the same program number, chosen with a bank) and drum kits. The default one, which tracks play from when they name none, "
        "is the first by name directly in soundfonts/, listed first and marked default; with soundfonts only in subfolders there is none. "
        "soundfont: which one (its path; default: the default one). "
        "Without program or search: how many sounds there are, which programs have variations, and the drum kits. program: every sound at that "
        "program number. search: sounds whose name contains the text. Give a sound's exact name as the instrument in create_track or set_track, "
        "with soundfont when it is not the default one; a drum kit only on a drum track."
    )
    def get_sounds(soundfont: str | None = None, program: int | None = None, search: str | None = None) -> dict[str, Any]:
        folder = soundfont_folder(ws)  # one look at soundfonts/ for the sounds and the list
        name, listed = soundfont_sounds(ws, soundfont, folder)
        return {"soundfonts": soundfont_list(ws, folder), "soundfont": name, **sound_list(listed, program=program, search=search)}

    @tool(
        "List the voicebanks and vocoders in the project's Resources/ folder (subfolders too), each by its folder's path there, as write_lyrics "
        "takes them for voice and vocoder. A voicebank is a folder whose dsconfig.yaml declares an acoustic model, a vocoder a folder with a vocoder.yaml. "
        "Each voicebank gives whether its acoustic model file is there (acoustic: 'file', or why not) and the languages its files name, each list by "
        "where it is written: language_ids (its language table) and dictionaries, with num_lang, use_lang_id and the vocoder its config names "
        "(vocoder_name) as written; its own vocoder (bundled_vocoder); and matching_vocoders, those that write the same eight acoustic settings and "
        "whose models are there. None of this says how well a language is sung. problems: what could not be read, and what was not looked into "
        "(a link is never followed). Read get_guide('lyrics')."
    )
    def get_voices() -> dict[str, Any]:
        return voices_view(observe_resources(ws, store, calls.deadline()))

    @tool(
        "Put a tag on part of the song, or on the whole song, with a first memo under it when you give text. tracks and from_bar/to_bar "
        "(bars over the whole song, as get_selection gives them) say where; leave all three out for the whole song. tag: its name, which the "
        "studio shows as a memo's title (#name), such as bass_hook: letters, digits, _ or -, no spaces, not one already used (made from the track "
        "and section when left out). text: optional, the first memo, free text of any length but not blank; write #name to point at another tag "
        "and @agent_id to call an agent. Without text the tag has no memos yet. status: 'open' or 'done', belongs to that memo, so give it only with "
        "text, when the memo asks for something. Tags and memos are not part of the music: they are not in the MIDI file "
        "and a revert does not touch them. Read get_guide('tags')."
    )
    def create_tag(
        text: str | None = None,
        tag: str | None = None,
        tracks: list[str] | None = None,
        from_bar: int | None = None,
        to_bar: int | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        return tagging.create_tag(store, caller(), text=text, tag=tag, tracks=tracks, from_bar=from_bar, to_bar=to_bar, status=status)

    @tool(
        "Change a tag you made: new_name, or where it is (tracks, from_bar, to_bar; whole_song=true to take it off the bars). "
        "The person may change any tag; an agent only its own (NOT_AUTHOR)."
    )
    def set_tag(
        tag: str,
        new_name: str | None = None,
        tracks: list[str] | None = None,
        from_bar: int | None = None,
        to_bar: int | None = None,
        whole_song: bool = False,
    ) -> dict[str, Any]:
        return tagging.set_tag(store, caller(), tag, new_name=new_name, tracks=tracks, from_bar=from_bar, to_bar=to_bar, whole_song=whole_song)

    @tool("Delete a tag you made, with its memos. It keeps its name and restore_tag brings it back. The person may delete any tag.")
    def delete_tag(tag: str) -> dict[str, Any]:
        return tagging.delete_tag(store, caller(), tag)

    @tool("Bring back a deleted tag with its memos.")
    def restore_tag(tag: str) -> dict[str, Any]:
        return tagging.restore_tag(store, caller(), tag)

    @tool(
        "Write a memo (text) under a tag. Without memo: a new memo (a reply to the ones above it); anyone may reply. "
        "With memo (its number): change a memo you started. status: 'open' or 'done'. Write #name to point at a tag and @agent_id to call an agent."
    )
    def write_memo(tag: str, text: str, memo: int | None = None, status: str | None = None) -> dict[str, Any]:
        return tagging.write_memo(store, caller(), tag, text, memo=memo, status=status)

    @tool("Delete a memo you started: tag and memo (its number). restore_memo brings it back. The person may delete any memo.")
    def delete_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.delete_memo(store, caller(), tag, memo)

    @tool("Bring back a deleted memo: tag and memo (its number).")
    def restore_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.restore_memo(store, caller(), tag, memo)

    @tool(
        "Read tags and their memos. Without tag: the live tags; track: those on that track; author: those with something by that author; "
        "deleted=true includes deleted tags and memos. tag: that one tag by its name, deleted or not (marked deleted; track and author do not apply; "
        "its deleted memos only with deleted=true). Each tag gives where it is in the song now (bars and labels), or missing=true "
        "when its music is gone. get_state's summary counts the tags."
    )
    def get_tags(tag: str | None = None, track: str | None = None, author: str | None = None, deleted: bool = False) -> dict[str, Any]:
        state = store.state
        if tag is not None:
            name, _ = tags.tag_of(state, tag, deleted_ok=True)
            return {"tags": [tags.view(state, name, with_deleted=deleted)]}
        return {"tags": tags.listing(state, song_layout(state), track=track, author=author, with_deleted=deleted)}

    @tool(
        "Read what the person selected in the studio: tracks and bars. "
        "Call this when they say 'this part', 'here' or 'the selected part'. "
        "Returns selection=null when nothing is selected."
    )
    def get_selection() -> dict[str, Any]:
        selection = load_selection(ws, store.state)
        if selection is None:
            return {
                "selection": None,
                "hint": "Nothing is selected. Ask the person to Shift+drag over the tracks and bars in the studio (Shift+click for one bar), or to name them (for example Piano@9-16).",
            }
        return {"selection": selection}

    @tool(
        "List the latest changes to the song, newest first: revision, author (your agent id, 'human' for the person, 'system' for the main agent's registration when the project was created), type and target. "
        f"in_effect says whether a change is part of the song as it is now or was undone. Use it to find the revision for revert. limit: how many to list (default {song_history.HISTORY_PAGE}; 0 lists all). "
        "before: list only changes before that revision, to read on from where a page or changes_by_others left off. "
        "A memo by someone else that calls you has mentions_you. A change to a tag or memo has tag (its name now) when renamed since, and deleted when deleted since."
    )
    def get_history(limit: int = song_history.HISTORY_PAGE, before: int | None = None) -> dict[str, Any]:
        return song_history.history(store, limit, before, reader=caller())

    @tool(
        "Undo changes to the song. Without to_revision: undo the last change to the song that is in effect; call again to step further back. "
        "With to_revision: put the whole song as it was right after that change (song info, structure, tracks, notes, mix, effects, tempo), "
        "including changes the person made since. Name an earlier revision from get_history, from its created_at_revision on (undone changes and reverts too); "
        "if the song would stay as it is, the call is refused with NO_CHANGE. "
        "Tags and memos are not part of the song: a revert leaves them as they are. "
        "Nothing is lost: the result's was_at is the revision the song had before, and revert(to_revision=was_at) undoes this revert. "
        "The result lists what was undone and redone, and their authors; if any has author 'human', tell the person. Main agent only."
    )
    def revert(to_revision: int | None = None) -> dict[str, Any]:
        agent = caller()
        return write_answer(song_history.undo(store, agent) if to_revision is None else song_history.revert_to(store, agent, to_revision))

    @tool(
        "Read the composing guide: how to use the Bandroom tools, what a song can express, and how to make "
        "notes sound played rather than mechanical. Without topic: the overview and the list of topics. "
        "Read it before writing or changing music."
    )
    def get_guide(topic: str | None = None) -> dict[str, Any]:
        return guide(topic)

    @tool(
        "Export MIDI when the person asks for a file. Without at_revision, writes the latest state to common.mid in the project folder. "
        "With at_revision, writes the song as it was after that revision to exports/at-NNNNNN.mid. The answer's revision is the one the file holds. "
        "A file already there is replaced only when the person chooses Replace in a dialog on this computer; otherwise it stays as it was and the answer is EXPORT_FAILED."
    )
    def export_midi(at_revision: int | None = None) -> dict[str, Any]:
        return export_project(store, ws, at_revision=at_revision)

    @tool(
        "Listen to song bars ('9' or '9-12') when the person lets an AI listen in this project (they turn it on in the studio; "
        "otherwise the answer is LISTENING_NOT_ALLOWED). The answer gives the common audio output: the song as the studio plays it "
        "from its beginning, with the sung lines the person made and without the tracks and lyrics they switched off, cut to those bars, "
        "as WAV audio after the JSON, which names its output_id, revision, bars and seconds, what was switched off (muted), how each lyrics' "
        "sung line stands (vocals) and which lines added something to this audio's mix (sung: not whether they can be heard in it). "
        "The person can play that same audio in the studio by its output_id. Bandroom cannot tell whether your app passed the audio "
        "on or whether you heard it: report only what you actually heard (get_guide('listening'))."
    )
    def listen(bars: str) -> Output:
        return common_output(ws, store, bars, caller(), calls.deadline())


def _span(effect: str, setting: str) -> str:
    """The values an effect setting takes, as a tool's description writes them: 0-127, or -64 to 63 across zero."""
    parameter = SETTINGS[effect][setting]
    return f"{parameter.low} to {parameter.high}" if parameter.low < 0 else f"{parameter.low}-{parameter.high}"


def _spans(effect: str, *settings: str) -> str:
    """Effect settings with the values each takes (``_span``), as a tool's description writes them: settings side by
    side that take the same values are named before them together ('level', 'rate': 0-127)."""
    return ", ".join(", ".join(f"'{s}'" for s in named) + f": {span}" for span, named in groupby(settings, key=lambda s: _span(effect, s)))


def _choices(effect: str, setting: str) -> str:
    """The choices of an effect setting, as a tool's description writes them: room1|room2|..."""
    return "|".join(map(str, SETTINGS[effect][setting].choices))


def _mix_names() -> str:
    """A track's mix settings, as a tool's description writes them: {'volume','pan',...}."""
    return "{" + ",".join(f"'{name}'" for name in MIX_LEVELS) + "}"


def _mode_names() -> str:
    """The channel mode messages a track may send, as a tool's description writes them."""
    return ", ".join(f"{name} with optional channels" if name == "mono_on" else name for name in MODE_MESSAGES)


def _tuning_span(setting: str) -> str:
    """The values a track's tuning setting takes, as a tool's description writes them: -100 to 100."""
    low, high, _ = TUNING_SETTINGS[setting]
    return f"{low} to {high}"


GUIDE_INDEX = "index"


def guide_topics() -> list[str]:
    folder = guide_file("composing")
    return sorted(p.name[:-3] for p in folder.iterdir() if p.name.endswith(".md") and p.name != f"{GUIDE_INDEX}.md")


def guide(topic: str | None) -> dict[str, Any]:
    """One page of the composing guide. No topic gives the overview."""
    topics = guide_topics()
    name = topic or GUIDE_INDEX
    if name != GUIDE_INDEX and name not in topics:
        raise BandroomError("UNKNOWN_TOPIC", f"There is no guide topic {topic!r}", where="topic", hint=f"Topics: {', '.join(topics)}.")
    text = guide_file("composing", f"{name}.md").read_text(encoding="utf-8")
    return {"topic": name, "topics": topics, "text": text}


def identify(token: str | None, ws: Workspace) -> str:
    """Resolve the calling agent from the token its client started the server with."""
    if not token:
        raise BandroomError("NO_TOKEN", f"Bandroom was started without a token ({TOKEN_ENV} is not set)", hint=CONFIG_HINT)
    agent_id = agent_for_token(load_config(ws), token)
    if agent_id is None:
        raise BandroomError(
            "BAD_TOKEN", "The Bandroom token is not valid for this project", hint=f"The .mcp.json entry belongs to another project. {CONFIG_HINT}",
        )
    return agent_id


_HELD, _RESOURCES = "held", "resources"
# Each level of get_state: its view, what it is read with beside detail (passed to the view in this order), and what
# else the view reads, if anything: the engine's held state (``_HELD``, passed before them), or Resources/
# (``_RESOURCES``, passed as ``resources``, a reader the view calls only when it needs it).
_GET_STATE: dict[str, tuple[Callable[..., dict[str, Any]], tuple[str, ...], str | None]] = {
    "summary": (views.summary, (), None),
    "song": (views.song_view, (), None),
    "track": (views.track_view, ("track",), None),
    "section": (views.section_view, ("section",), None),
    "notes": (views.notes_view, ("section", "track"), None),
    "clip": (views.clip_view, ("section", "track"), None),
    "performed": (views.performed_view, ("bars",), _HELD),
    "lyrics": (views.lyrics_view, ("lyrics",), _RESOURCES),
    "melody": (views.melody_view, ("track",), None),
}
# What to give when a detail needs an argument left out, beside a section's or a track's name.
_NEEDED_HINTS = {
    "bars": "Give song bars, such as bars='9' or bars='9-12'.",
    "lyrics": "Give the lyrics' name; get_state(detail='song') lists them.",
}


def _answer(body: dict[str, Any], *, is_error: bool = False, audio: bytes | None = None) -> CallToolResult:
    """Every answer of a tool, failure or not: the body as compact JSON text, so every client gives the agent the same
    thing once (the size of a text answer is the size of this text). An answer that gives a common audio output has its
    WAV bytes after the text, as an audio item (base64, audio/wav), and nothing else."""
    content: list[TextContent | AudioContent] = [TextContent(type="text", text=answer_text(body))]
    if audio is not None:
        content.append(AudioContent(type="audio", data=base64_text(audio), mime_type="audio/wav"))
    return CallToolResult(content=content, is_error=is_error)


class ToolArguments(FuncMetadata):
    """How a tool's argument values are read, by the same reading for Bandroom's check and for the call (each reads the
    original arguments with it, so both take one meaning; it is not one shared read): each value strictly as the
    tool's declared type takes it, so text is text wherever the argument takes text, the text "null" included. Text
    holding a JSON list or object is read as that list or object only for an argument that takes that shape and no
    text (``pre_parse_json``), as some clients send them; a JSON null stays a null, and an argument left out keeps its
    default."""

    def pre_parse_json(self, data: dict[str, Any]) -> dict[str, Any]:
        out = dict(data)
        for name, value in data.items():
            field = self.arg_model.model_fields.get(name)
            if field is None or not isinstance(value, str):
                continue
            shapes = _shapes(field.annotation)
            if str in shapes or not shapes & {list, dict}:
                continue
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                continue
            if type(parsed) in shapes & {list, dict}:
                out[name] = parsed
        return out

    def validate_arguments(self, arguments_to_validate: dict[str, Any]) -> dict[str, Any]:
        return self.arg_model.model_validate(self.pre_parse_json(arguments_to_validate), strict=True).model_dump_one_level()


def _shapes(annotation: Any) -> set[Any]:
    """The kinds of value a declared type takes: ``int | str | dict[str, Any]`` takes int, str and dict; a Literal its
    values' kinds."""
    origin = get_origin(annotation)
    if origin is Annotated:
        return _shapes(get_args(annotation)[0])
    if origin is Union or origin is types.UnionType:
        return set().union(*(_shapes(option) for option in get_args(annotation)))
    if origin is Literal:
        return {type(value) for value in get_args(annotation)}
    return {origin or annotation}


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


class BandroomServer(MCPServer):
    """The MCP server. Every failure of a call comes back as {code, message, where, hint}: a call to a tool made faster
    than the server takes calls (``Admission``) is refused before anything else, the tool's name and argument names are
    checked against what the tool takes, argument values against their types, a tool's own refusal is passed on as it
    is, and anything that breaks unexpectedly is INTERNAL_ERROR (details go to the server's error output)."""

    _accepted: dict[str, dict[str, Any]] | None = None  # each tool's arguments and their JSON schemas
    calls: Calls  # who makes each call and what every answer ends with (``register_tools``)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._values: dict[str, Callable[[dict[str, Any]], Any]] = {}  # each tool's check of its argument values
        self.admission = Admission()
        super().__init__(*args, **kwargs)

    def add_tool(self, fn: Callable[..., Any], name: str | None = None, **options: Any) -> None:
        """Register a tool, with how its argument values are read (``ToolArguments``): the one reading Bandroom checks
        them by before the call and the SDK calls the tool with (``Tool.run`` reads them through its metadata)."""
        super().add_tool(fn, name, **options)
        registered = self._tool_manager.get_tool(name or fn.__name__)
        registered.fn_metadata = ToolArguments(**{field: getattr(registered.fn_metadata, field) for field in FuncMetadata.model_fields})
        self._values[name or fn.__name__] = registered.fn_metadata.validate_arguments

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        deadline = call_deadline()  # as the call is dispatched, before the tool's work goes to a worker
        if self._accepted is None:
            self._accepted = {tool.name: (tool.input_schema or {}).get("properties", {}) for tool in await self.list_tools()}
        if name in self._accepted and (wait := self.admission.wait()) > 0:
            # refused as it comes, before the caller is identified: nothing is done, read or told, so the news it has
            # not seen is told by its next call
            return _answer(_too_many(wait).to_dict(), is_error=True)
        agent, unidentified = self.calls.identify()  # once per call taken, before its checks, so every answer can carry the news
        try:
            if name not in self._accepted:
                raise BandroomError("UNKNOWN_TOOL", f"No tool named {name!r}", where="tool", hint=f"The tools: {', '.join(sorted(self._accepted))}.")
            check_argument_names(name, (arguments or {}).keys(), set(self._accepted[name]))
            try:
                # Values are taken as they are, as the studio and the write rules take them: no true for 1, 73.0 for 73,
                # "12" for 12 or the text "null" for null (``ToolArguments``).
                self._values[name](arguments or {})
            except ValidationError as exc:
                raise _argument_error(exc, self._accepted[name]) from exc
            if agent is None:
                raise unidentified or _unexpected("Identifying the caller")
            with self.calls.made_by(agent, deadline):
                try:
                    return await super().call_tool(name, arguments, context)
                except ToolError as exc:
                    if isinstance(exc.__cause__, BandroomError):
                        raise exc.__cause__ from None
                    if isinstance(exc.__cause__, ValidationError):
                        raise _argument_error(exc.__cause__, self._accepted[name]) from exc
                    logging.getLogger(__name__).error("Tool %s failed", name, exc_info=exc.__cause__ or exc)
                    raise _unexpected(name) from exc
        except BandroomError as exc:
            return self.calls.answer(agent, exc.to_dict(), is_error=True)


def _unexpected(what: str) -> BandroomError:
    return BandroomError(
        "INTERNAL_ERROR",
        f"{what} failed unexpectedly",
        hint="Tell the person. The main agent can run `bandroom doctor` in the project folder to check the project. Other tools still work.",
    )


_KINDS = {"integer": "a whole number", "number": "a number", "string": "text", "boolean": "true or false", "object": "an object", "array": "a list"}


def _takes(schema: dict[str, Any]) -> str:
    """What an argument takes, from its JSON schema: "a whole number or text", "a list of text", "one of: summary, section"."""
    if "enum" in schema:
        return "one of: " + ", ".join(map(str, schema["enum"]))
    kinds = []
    for option in schema.get("anyOf", [schema]):
        kind = option.get("type")
        if kind == "array" and option.get("items", {}).get("type") not in (None, "object"):
            kinds.append(f"a list of {_takes(option['items'])}")
        elif kind in _KINDS:
            kinds.append(_KINDS[kind])
    if _KINDS["number"] in kinds and _KINDS["integer"] in kinds:  # a number covers whole ones
        kinds.remove(_KINDS["integer"])
    optional = ", or leave it out" if {"type": "null"} in schema.get("anyOf", []) else ""
    return (" or ".join(kinds) or "a JSON value") + optional


def _argument_error(exc: ValidationError, arguments: dict[str, Any]) -> BandroomError:
    """Argument values of the wrong type, named by argument with what each takes. A value is taken as it is: true is not 1, nor 73.0 73."""
    wrong: dict[str, str] = {}
    for error in exc.errors():
        argument = str(error["loc"][0]) if error["loc"] else "arguments"
        wrong.setdefault(argument, "is required and takes" if error["type"] == "missing" else "takes")
    return BandroomError(
        "BAD_ARGUMENT",
        "; ".join(f"{argument} {verb} {_takes(arguments.get(argument, {}))}" for argument, verb in wrong.items()),
        where=next(iter(wrong)),
        hint="The tool's description says what each argument means.",
    )
