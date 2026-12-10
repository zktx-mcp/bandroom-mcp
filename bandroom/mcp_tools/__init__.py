"""MCP tools. Every tool runs through ``tool``, which identifies the caller once; the tool checks its input and calls core."""

from __future__ import annotations

import contextvars
import functools
import json
import logging
from collections.abc import Callable
from importlib import resources
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic import ValidationError

from bandroom.core import tagging, tags, views
from bandroom.core.events import EventStore
from bandroom.core import history as song_history
from bandroom.core.exports import export_project, with_common_mid
from bandroom.core.selection import load_selection
from bandroom.core.sounds import sound_list
from bandroom.core.tool_input import check_argument_names
from bandroom.soundfont import soundfont_sounds, soundfont_list
from bandroom.core.tracks import create_track as add_track
from bandroom.core.tracks import delete_track as remove_track
from bandroom.core.tracks import set_track as change_track
from bandroom.core.layout import song_layout
from bandroom.core.rules import SONG_INFO_FIELDS
from bandroom.core.state import agents
from bandroom.errors import BandroomError
from bandroom.workspace import TOKEN_ENV, Workspace, agent_for_token, last_seen_revision, load_config, save_seen_revision


def register_tools(mcp: MCPServer, store: EventStore, ws: Workspace, token: str | None) -> None:
    """``token`` is the one the client started this server with; it says which agent is calling."""

    calling: contextvars.ContextVar[str] = contextvars.ContextVar("calling")

    def caller() -> str:
        """The agent making the current call, identified once by ``tool``."""
        return calling.get()

    def tool(description: str) -> Callable[[Callable[..., dict[str, Any]]], Any]:
        """Register a tool. Every call runs the same steps around the tool's own work: it is made by the agent the
        token names; common.mid is rewritten when the song changed meanwhile (a failure is told as
        ``export_warning``, since the change is recorded); what others changed since this agent's last call is added
        (``changes_by_others``) and where the agent is now remembered. A failure is answered by ``BandroomServer``."""

        def register(fn: Callable[..., dict[str, Any]]) -> Any:
            @functools.wraps(fn)
            def run(*args: Any, **kwargs: Any) -> CallToolResult:
                agent = identify(token, ws)
                entered = calling.set(agent)
                try:
                    result = with_common_mid(store, ws, lambda: fn(*args, **kwargs))
                finally:
                    calling.reset(entered)
                seen = last_seen_revision(ws, agent)
                if seen is not None:
                    others = song_history.changes_by_others(store, agent, seen)
                    if others:
                        result["changes_by_others"] = others
                save_seen_revision(ws, agent, store.latest_revision())
                return _answer(result)

            return mcp.tool(description=description, structured_output=False)(run)

        return register

    @tool("Confirm who you are in this project (agent id and role) and get a short summary of the song. Call this first.")
    def join() -> dict[str, Any]:
        agent_id = caller()
        state = store.state
        body = agents(state).get(agent_id, {})
        return {"agent_id": agent_id, "role": body.get("role"), "song": views.song_brief(state, song_layout(state))}

    @tool(
        "Read the song. detail='summary' (default): the song at a glance (sections, starting tempo, time signature and key changes, each track's instrument and its owner when not the main agent, agents, how many tags, and how many things are kept but not played when any are). "
        "detail='song': all song info, chords, tempo changes, effects and the library, and what the song keeps but does not play (not_played). "
        "detail='track': one track whole, with its style, mix, settings, the sections it plays and what it keeps but does not play (needs track). "
        "detail='section': chords and clips in one section (needs section). "
        "detail='notes': the notes of the clip of one track in one section that start on its bars and beats, as written (needs section and track). "
        "detail='clip': that clip exactly as written, with lyrics, release velocities and automation, and the part of it kept but not played (not_played); "
        "edit it and send it back with write_clips (the kept part stays as it is). A section left out of the song keeps its clips, and they can be read here."
    )
    def get_state(
        detail: Literal[tuple(_GET_STATE)] = "summary",  # type: ignore[valid-type]
        section: str | None = None,
        track: str | None = None,
    ) -> dict[str, Any]:
        given = {"section": section, "track": track}
        view, takes = _GET_STATE[detail]
        for name, value in given.items():
            if value is None and name in takes:
                raise BandroomError(
                    "BAD_ARGUMENT", f"detail='{detail}' needs {name}", where=name, hint=f"Give its name as in the summary's '{name}s'."
                )
            if value is not None and name not in takes:
                others = ", ".join(f"detail='{d}'" for d, (_, its) in _GET_STATE.items() if name in its)
                raise BandroomError(
                    "BAD_ARGUMENT",
                    f"detail='{detail}' takes no {name}",
                    where=name,
                    hint=f"Leave {name} out, or use a detail that takes it: {others}.",
                )
        return view(store.state, *(given[name] for name in takes))

    sounds = functools.partial(soundfont_sounds, ws)

    @tool(
        "Set the song's structure. sections: the whole list of sections in order, e.g. [{'name':'Intro','bars':4},{'name':'A','bars':8},"
        "{'name':'B','bars':8},{'name':'A','bars':8}]; a name used twice is the same section and shares its clips. "
        "A new section may start as a copy of an existing one, clips and chords included: {'name':'A2','bars':8,'copy_of':'A'} "
        "(use this to change one repeat only, or to rename a section). "
        "chords: chords per section name, bars separated by '|', e.g. {'A': 'Cmaj7 | Am7 | Dm7 G7 | Cmaj7'}; when given it replaces the chords on "
        "the bars each section has, left out they are kept. tempo_map: tempo changes (see set_tempo); left out they are kept. "
        "sections is always the whole list. Shortening or leaving out a section deletes nothing: notes, automation, chords and tempo changes "
        "it has no place for are kept but not played (not_played), and play again when there is room or the section is given again by name "
        "(returned). What is sent back as read, kept entries included, is taken as it is. Tempo changes stay on their bars when the song gets longer or shorter. Main agent only."
    )
    def set_structure(sections: list[dict[str, Any]], chords: dict[str, str] | None = None, tempo_map: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        appended = store.append(caller(), "structure_set", {"sections": sections, "chords": chords, "tempo_map": tempo_map})
        before, state = appended.before, appended.after
        bars_before = song_layout(before).total_bars
        layout = song_layout(state)
        brief = views.song_brief(state, layout)
        out = {"revision": appended.revision, "sections": brief["sections"], "bar_count": brief["bar_count"], **views.not_played_answer(state, before)}
        if tempo_map is None and appended.payload["tempo_map"] and bars_before and brief["bar_count"] != bars_before:
            out["tempo_warning"] = (
                f"The song went from {bars_before} to {brief['bar_count']} bars and its tempo changes stayed on their bars. "
                "Check them with get_state (detail='song') and move them with set_tempo if they should follow the music."
            )
        return out

    @tool(
        "Change the song's title, key or time signature, and where the time signature or key changes. Give only what should change. "
        "title: text. key: e.g. 'C', 'Am', 'F#m', 'Bb' (the key at bar 1). time_sig: e.g. '4/4', '3/4', '6/8' (the time signature at bar 1). "
        "time_sig_changes: the whole list of time signature changes, e.g. [{'bar': 9, 'time_sig': '3/4'}, {'bar': 13, 'time_sig': '4/4'}]; "
        "key_changes: the whole list of key changes, e.g. [{'bar': 17, 'key': 'D'}]. bar is counted over the whole song, from 2; an empty list removes them. "
        "Positions in clips (bar:beat:tick) follow each bar's time signature. A section that repeats must have the same time signatures every time. "
        "Notes, chords and changes on beats a time signature takes away are kept but not played (not_played). "
        "Also written into the MIDI file: copyright (text), sequence_number (0-65535), smpte_offset (where the song starts on an SMPTE clock: "
        "{'frame_rate': 24|25|29.97|30, 'hours', 'minutes', 'seconds', 'frames', 'fractional_frames'}), and the whole lists of "
        "markers, cue_points and texts, each [{'bar': 9, 'beat': 1, 'tick': 0, 'text': '...'}] (bar over the whole song; beat and tick optional; "
        "an empty list removes them; section names are already markers). "
        "system_exclusive: the whole list of system exclusive messages, each at a position: {'bar': 1, 'message': 'gs_reset'} (a reset message, gs_reset or gm_on: it undoes what was sent before it, so put it first at bar 1) or {'bar': 9, 'data': [65, 16, 66, ...]} (the bytes between F0 and F7, the manufacturer ID first, each 0-127), sent before the channel messages at that point; an empty list removes them. sequencer_specific: the whole list of sequencer-specific meta events, [{'bar': 1, 'data': [0, 0, 65, ...]}] (a manufacturer ID first, each byte 0-255). "
        "A whole list replaces what is on the song's bars; what is kept on bars the song no longer has (listed in not_played) stays. "
        "unset: names of copyright, sequence_number or smpte_offset to take away, or of a list to take away whole, what is kept included. Main agent only."
    )
    def set_song_info(
        title: str | None = None,
        key: str | None = None,
        time_sig: str | None = None,
        time_sig_changes: list[dict[str, Any]] | None = None,
        key_changes: list[dict[str, Any]] | None = None,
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
            "title": title, "key": key, "time_sig": time_sig, "time_sig_changes": time_sig_changes, "key_changes": key_changes,
            "copyright": copyright, "sequence_number": sequence_number, "smpte_offset": smpte_offset,
            "markers": markers, "cue_points": cue_points, "texts": texts, "system_exclusive": system_exclusive,
            "sequencer_specific": sequencer_specific, "unset": unset,
        }
        appended = store.append(caller(), "song_info_set", {k: v for k, v in given.items() if v is not None})
        state = appended.after
        song = views.song_view(state)
        shown = {k: song[k] for k in (*SONG_INFO_FIELDS, "bar_count", "seconds") if k in song}
        return {"revision": appended.revision, **shown, **views.not_played_answer(state)}

    @tool(
        "Set the song's tempo changes without touching the structure. tempo_map: the whole list, in time order, e.g. "
        "[{'bar': 1, 'bpm': 72}, {'bar': 23, 'bpm': 72}, {'bar': 25, 'bpm': 56, 'ramp': true}] (a ritardando over the last two bars of a 24-bar song). "
        "bar: the bar counted over the whole song from 1; beat (optional, default 1); tick (optional, default 0): ticks after the beat, "
        "for a change between beats (480 to a quarter note); bpm: quarter notes per minute, any a MIDI file can hold (about 3.58 to 60,000,000). "
        "A change jumps to its tempo; with ramp: true the tempo moves there gradually from the change before it (ritardando, accelerando), "
        "so put a plain change where the gradual one should begin. A change on bar 1 sets the starting tempo. "
        "The list replaces the changes on the song's bars (an empty list removes them); changes kept on bars or beats the song does not have now "
        "stay (not_played). Main agent only."
    )
    def set_tempo(tempo_map: list[dict[str, Any]]) -> dict[str, Any]:
        appended = store.append(caller(), "tempo_set", {"tempo_map": tempo_map})
        song = views.song_view(appended.after)
        return {"revision": appended.revision, "bpm": song["bpm"], "tempo_map": song["tempo_map"], "seconds": song["seconds"], **views.not_played_answer(appended.after)}

    @tool(
        "Choose the reverb, chorus and delay the whole song uses (tracks send into them with their mix settings) and set its equalizer; "
        "these are Roland GS effects. Give only what should change. "
        "reverb: {'type': room1|room2|room3|hall1|hall2|plate|delay|panning_delay, 'time': 0-127 (length), 'level': 0-127, "
        "'character': 0-7, 'damping': 0-7 (higher is darker), 'pre_delay', 'delay_feedback': 0-127}. "
        "chorus: {'type': chorus1|chorus2|chorus3|chorus4|feedback_chorus|flanger|short_delay|short_delay_feedback, "
        "'level', 'rate', 'depth', 'feedback', 'delay', 'to_reverb', 'to_delay': 0-127, 'damping': 0-7}. "
        "delay: {'type': delay1-delay4|pan_delay1-pan_delay4|delay_to_reverb|pan_repeat, 'time': 1-115 (0.1 ms to 1 s), "
        "'left_ratio', 'right_ratio': 1-120 (24ths of time), 'center_level', 'left_level', 'right_level', 'level', 'to_reverb': 0-127, "
        "'feedback': -64 to 63, 'damping': 0-7}. eq: {'low_frequency': 200|400, 'low_gain': -12 to 12 (dB), 'high_frequency': 3000|6000, "
        "'high_gain': -12 to 12}; it shapes the tracks whose gs.eq is on (the default). "
        "A type brings its own values for every setting you have not set yourself; settings you set stay when the type changes. "
        "null for a setting returns it to the type's own value. unset: names of effects to return whole to the default (hall2, chorus3, delay1, a flat eq); "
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
        appended = store.append(caller(), "effects_set", payload)
        return {"revision": appended.revision, "effects": views.effects_view(appended.after)}

    @tool(
        "Add a track. track: its name, any text but empty; a short one such as Piano or Drums is easiest to call it by. "
        "instrument: a General MIDI program number (0-127) or its exact name ('Acoustic Grand Piano', 'Electric Bass (finger)', 'Cello'; "
        "get_guide('instruments') lists them), 'drums' for the drum kit, a sound's name from get_sounds, or the numbers to send: "
        "{'program': 0, 'bank': 121, 'bank_lsb': 1} (bank select MSB and LSB), {'program': 25, 'drums': true} for a drum kit. "
        "style: free text on how the track should be played, kept with the track (it does not change the sound). "
        "mix: the track's own mix settings, any of {'volume','pan','reverb','chorus','delay'}, each 0-127 (pan 0 left, 64 center, 127 right; "
        "reverb, chorus and delay are how much it sends into the song's effects); "
        "left out, the instrument's default is used. bend_range: how far pitch bends reach, in semitones (default 2, 0 to 127.99; a fraction is sent as cents). "
        "fine_tuning (cents, -100 to 100), coarse_tuning (semitones, -64 to 63) and modulation_depth_range (semitones, how far full "
        "modulation moves the pitch) tune the track's channel. "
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
            modulation_depth_range=modulation_depth_range, gs=gs, soundfont=soundfont, sounds=sounds,
        )
        return made

    @tool(
        "Write notes: one clip per section on one track; a clip replaces that track's earlier clip for the section, except the notes and points it "
        "keeps on bars or beats the section does not have now (not_played), which stay. "
        "clips: [{'section': 'A', 'kind': 'notes', 'notes': [{'position': '1:1:0', 'pitch': 'C4', 'duration': '4n', 'velocity': 90}]}]. "
        "position is bar:beat:tick from the section start (480 ticks per quarter note); duration is 4n/8n/16n, dotted 4n., triplet 8t, or ticks; "
        "velocity 1-127; optional release_velocity and lyric (one syllable). A clip may also hold automation: controllers, bend, pressure, "
        "key_pressure (per pitch) and parameters (NRPN values) (get_guide('automation')). Nothing is written if any clip is wrong; the error says where. "
        "Only the track's owner may write (every track is owned by the main agent). Read get_guide('tools') for the full format and get_guide('performance') to make it sound played."
    )
    def write_clips(track: str, clips: list[dict[str, Any]]) -> dict[str, Any]:
        appended = store.append(caller(), "clips_written", {"track": track, "clips": clips})
        state = appended.after
        layout = song_layout(state)
        track_name = appended.payload["track"]  # as the song keeps it
        written = [{"section": entry["clip"]["section"], **views.clip_brief(state, layout, track_name, entry["clip"])} for entry in appended.payload["clips"]]
        return {"revision": appended.revision, "track": track_name, "written": written}

    @tool(
        "Change a track: give only what should change. instrument: as in create_track (a General MIDI program number or name, a sound's name, "
        "or numbers such as {'program': 0, 'bank_lsb': 1}; drum tracks stay drum kits). style: free text on how the track should be played. "
        "mix: any of {'volume','pan','reverb','chorus','delay'}, each 0-127 (pan 0 left, 64 center, 127 right); null for a setting returns it to the instrument's default. "
        "bend_range: how far pitch bends reach, in semitones (0 to 127.99). fine_tuning (cents), coarse_tuning (semitones) and modulation_depth_range (semitones): "
        "the channel's tuning. gs: GS part settings, as in create_track; null for a setting returns it to the synthesizer's own. new_name: a new name for the track (any text but empty). "
        "instrument_changes: the whole list of positions where the track switches instrument during the song, "
        "e.g. [{'bar': 17, 'instrument': 'String Ensemble 1'}, {'bar': 25, 'beat': 3, 'instrument': 'Mellow Grand Piano'}] (bar over the whole song; beat and tick optional); "
        "the track's instrument plays from the start, an empty list removes them. soundfont: where instrument comes from (see create_track); "
        "a change may also name its own 'soundfont'. "
        "mode_messages: the whole list of channel mode messages, e.g. [{'bar': 1, 'message': 'mono_on'}, {'bar': 33, 'message': 'all_notes_off'}] "
        "(all_sound_off, reset_all_controllers, all_notes_off, omni_off, omni_on, mono_on with optional channels, poly_on). "
        "program_name, device_name: names written into the MIDI file for the track's program and the device it is meant for. "
        "texts: the whole list of text events on the track, [{'bar': 9, 'beat': 1, 'tick': 0, 'text': '...'}] (an empty list removes them). "
        "system_exclusive and sequencer_specific: the whole lists, as in set_song_info, on the track's own MIDI track. "
        "A whole list replaces what is on the song's bars; what is kept on bars the song no longer has (listed in not_played) stays. "
        "unset: names of program_name, device_name, fine_tuning, coarse_tuning, modulation_depth_range or gs to take away, or of a list to take away whole, what is kept included. "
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
            device_name=device_name, texts=texts, system_exclusive=system_exclusive, sequencer_specific=sequencer_specific, unset=unset, sounds=sounds,
        )

    @tool(
        "Delete a track and all its clips. A revert brings them back. "
        "Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
    )
    def delete_track(track: str) -> dict[str, Any]:
        return remove_track(store, caller(), track)

    @tool(
        "List the soundfonts in the project's soundfonts/ folder (subfolders too; the first is the default one tracks play from) "
        "and the sounds one of them offers beyond the 128 General MIDI ones: variations of a program "
        "(another sound at the same program number, chosen with a bank) and drum kits. soundfont: which one (its path; default: the default one). "
        "Without program or search: how many sounds there are, which programs have variations, and the drum kits. program: every sound at that "
        "program number. search: sounds whose name contains the text. Give a sound's exact name as the instrument in create_track or set_track, "
        "with soundfont when it is not the default one; a drum kit only on a drum track."
    )
    def get_sounds(soundfont: str | None = None, program: int | None = None, search: str | None = None) -> dict[str, Any]:
        name, listed = soundfont_sounds(ws, soundfont)
        return {"soundfonts": soundfont_list(ws), "soundfont": name, **sound_list(listed, program=program, search=search)}

    @tool(
        "Put a tag on part of the song, or on the whole song, with a memo under it. tracks and from_bar/to_bar (bars over the whole song, "
        "as get_selection gives them) say where; leave all three out for the whole song. tag: a name such as bass_hook (made from the track "
        "and section when left out). text: the first memo, free text of any length; write #name to point at another tag and @agent_id to call an agent. "
        "status: 'open' or 'done' when the memo asks for something. Tags and memos are not part of the music: they are not in the MIDI file "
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
        "With memo (its number): change a memo you wrote. status: 'open' or 'done'. Write #name to point at a tag and @agent_id to call an agent."
    )
    def write_memo(tag: str, text: str, memo: int | None = None, status: str | None = None) -> dict[str, Any]:
        return tagging.write_memo(store, caller(), tag, text, memo=memo, status=status)

    @tool("Delete a memo you wrote: tag and memo (its number). restore_memo brings it back. The person may delete any memo.")
    def delete_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.delete_memo(store, caller(), tag, memo)

    @tool("Bring back a deleted memo: tag and memo (its number).")
    def restore_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.restore_memo(store, caller(), tag, memo)

    @tool(
        "Read tags and their memos. tag: one tag; track: tags on that track; author: tags with something by that author; "
        "deleted=true includes deleted tags and memos. Each tag gives where it is in the song now (bars and labels), or missing=true "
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
                "hint": "Nothing is selected. Ask the person to drag over the tracks and bars in the studio, or to name them (for example Piano@9-16).",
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
        "Undo changes. Without to_revision: undo the last change that is in effect; call again to step further back. "
        "With to_revision: put the whole song as it was right after that change (song info, structure, tracks, notes, mix, effects, tempo), "
        "including changes the person made since. Any revision from get_history may be named, undone changes too. "
        "Nothing is lost: the result's was_at is the revision the song had before, and revert(to_revision=was_at) undoes this revert. "
        "The result lists what was undone and redone, and their authors; if any has author 'human', tell the person. Main agent only."
    )
    def revert(to_revision: int | None = None) -> dict[str, Any]:
        agent = caller()
        result = song_history.undo(store, agent) if to_revision is None else song_history.revert_to(store, agent, to_revision)
        return result

    @tool(
        "Read the composing guide: how to use the Bandroom tools, what a song can express, and how to make "
        "notes sound played rather than mechanical. Without topic: the overview and the list of topics. "
        "Read it before writing or changing music."
    )
    def get_guide(topic: str | None = None) -> dict[str, Any]:
        return guide(topic)

    @tool(
        "Export MIDI. Without at_revision, writes the latest state to common.mid in the project folder. "
        "With at_revision, writes the song as it was after that revision to exports/."
    )
    def export_midi(at_revision: int | None = None) -> dict[str, Any]:
        return export_project(store, ws, at_revision=at_revision)


GUIDE_INDEX = "index"


def guide_topics() -> list[str]:
    folder = resources.files("bandroom") / "guide" / "composing"
    return sorted(p.name[:-3] for p in folder.iterdir() if p.name.endswith(".md") and p.name != f"{GUIDE_INDEX}.md")


def guide(topic: str | None) -> dict[str, Any]:
    """One page of the composing guide. No topic gives the overview."""
    topics = guide_topics()
    name = topic or GUIDE_INDEX
    if name != GUIDE_INDEX and name not in topics:
        raise BandroomError("UNKNOWN_TOPIC", f"There is no guide topic {topic!r}", where="topic", hint=f"Topics: {', '.join(topics)}.")
    text = (resources.files("bandroom") / "guide" / "composing" / f"{name}.md").read_text(encoding="utf-8")
    return {"topic": name, "topics": topics, "text": text}


def identify(token: str | None, ws: Workspace) -> str:
    """Resolve the calling agent from the token its client started the server with."""
    if not token:
        raise BandroomError(
            "NO_TOKEN",
            f"Bandroom was started without a token ({TOKEN_ENV} is not set)",
            hint="Ask the person to run `bandroom connect` in the project folder, then restart the MCP client there.",
        )
    agent_id = agent_for_token(load_config(ws), token)
    if agent_id is None:
        raise BandroomError(
            "BAD_TOKEN",
            "The Bandroom token is not valid for this project",
            hint="The .mcp.json entry belongs to another project. Ask the person to run `bandroom connect` in this folder, then restart the MCP client there.",
        )
    return agent_id


# Each level of get_state: its view, and what it is read with beside detail (passed to the view in this order).
_GET_STATE: dict[str, tuple[Callable[..., dict[str, Any]], tuple[str, ...]]] = {
    "summary": (views.summary, ()),
    "song": (views.song_view, ()),
    "track": (views.track_view, ("track",)),
    "section": (views.section_view, ("section",)),
    "notes": (views.notes_view, ("section", "track")),
    "clip": (views.clip_view, ("section", "track")),
}


def _answer(body: dict[str, Any], *, is_error: bool = False) -> CallToolResult:
    """Every answer of a tool, failure or not: the body as compact JSON text, and only that, so every client gives
    the agent the same thing once (the size of an answer is the size of this text)."""
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)


class BandroomServer(MCPServer):
    """The MCP server. Every failure of a call comes back as {code, message, where, hint}: the tool's name and argument names are checked
    against what the tool takes, argument values against their types, a tool's own refusal is passed on as it is, and anything that breaks unexpectedly is
    INTERNAL_ERROR (details go to the server's error output)."""

    _accepted: dict[str, dict[str, Any]] | None = None  # each tool's arguments and their JSON schemas

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._values: dict[str, Callable[[dict[str, Any]], Any]] = {}  # each tool's check of its argument values
        super().__init__(*args, **kwargs)

    def add_tool(self, fn: Callable[..., Any], name: str | None = None, **options: Any) -> None:
        """Register a tool, and keep how its argument values are read: found here, at start-up, so an MCP SDK that
        reads them some other way fails at once rather than on every call."""
        super().add_tool(fn, name, **options)
        arguments = self._tool_manager.get_tool(name or fn.__name__).fn_metadata
        model, unpack = arguments.arg_model, arguments.pre_parse_json
        self._values[name or fn.__name__] = lambda given: model.model_validate(unpack(given), strict=True)

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        if self._accepted is None:
            self._accepted = {tool.name: (tool.input_schema or {}).get("properties", {}) for tool in await self.list_tools()}
        try:
            if name not in self._accepted:
                raise BandroomError("UNKNOWN_TOOL", f"No tool named {name!r}", where="tool", hint=f"The tools: {', '.join(sorted(self._accepted))}.")
            check_argument_names(name, (arguments or {}).keys(), set(self._accepted[name]))
            try:
                # Values are taken as they are, as the studio and the write rules take them: no true for 1, 73.0 for 73 or "12" for 12.
                self._values[name](arguments or {})
            except ValidationError as exc:
                raise _argument_error(exc, self._accepted[name]) from exc
            try:
                return await super().call_tool(name, arguments, context)
            except ToolError as exc:
                if isinstance(exc.__cause__, BandroomError):
                    raise exc.__cause__ from None
                if isinstance(exc.__cause__, ValidationError):
                    raise _argument_error(exc.__cause__, self._accepted[name]) from exc
                logging.getLogger(__name__).error("Tool %s failed", name, exc_info=exc.__cause__ or exc)
                raise BandroomError(
                    "INTERNAL_ERROR",
                    f"{name} failed unexpectedly",
                    hint="Tell the person; `bandroom doctor` in the project folder checks the project. Other tools still work.",
                ) from exc
        except BandroomError as exc:
            return _answer(exc.to_dict(), is_error=True)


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
