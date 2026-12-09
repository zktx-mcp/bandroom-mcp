"""MCP tools. Each tool identifies the caller, validates input and calls core."""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from importlib import resources
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from bandroom.core import tagging, tags, views
from bandroom.core.events import EventStore
from bandroom.core import history as song_history
from bandroom.core.exports import export_project, refresh_common_mid
from bandroom.core.selection import load_selection
from bandroom.core.sounds import sound_list
from bandroom.core.tool_input import check_argument_names
from bandroom.soundfont import soundfont_sounds, soundfont_list
from bandroom.core.tracks import create_track as add_track
from bandroom.core.tracks import delete_track as remove_track
from bandroom.core.tracks import set_track as change_track
from bandroom.dsl.compile import compile_clip
from bandroom.core.state import library_body, agents, section_grid, section_room, section_ticks
from bandroom.errors import BandroomError
from bandroom.workspace import TOKEN_ENV, Workspace, agent_for_token, last_seen_revision, load_config, save_seen_revision


def register_tools(mcp: MCPServer, store: EventStore, ws: Workspace, token: str | None) -> None:
    """``token`` is the one the client started this server with; it says which agent is calling."""

    def caller() -> str:
        return identify(token, ws)

    def news(fn: Callable[..., Any]) -> Callable[..., Any]:
        """Add what others changed since this agent's last call (``changes_by_others``), and remember where it is now."""

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            result = fn(*args, **kwargs)
            if not isinstance(result, dict):
                return result  # an error result: the agent has not seen anything new
            agent = caller()
            seen = last_seen_revision(ws, agent)
            if seen is not None:
                others = song_history.changes_by_others(store, agent, seen)
                if others:
                    result = {**result, "changes_by_others": others}
            save_seen_revision(ws, agent, store.latest_revision())
            return result

        return wrapper

    @mcp.tool(description="Confirm who you are in this project (agent id and role) and get a short summary of the song. Call this first.")
    @_errors
    @news
    def join() -> dict[str, Any]:
        agent_id = caller()
        state = store.state
        body = agents(state).get(agent_id, {})
        return {"agent_id": agent_id, "role": body.get("role"), "app": body.get("app"), "song": views.song_brief(state)}

    @mcp.tool(
        description=(
            "Read the song. detail='summary' (default): structure, tracks, library items, agents. "
            "detail='section': clips in one section (needs section). "
            "detail='notes': the notes as played, of one track in one section (needs section and track). "
            "detail='clip': that clip exactly as written, with lyrics, release velocities and automation; edit it and send it back with write_clips."
        )
    )
    @_errors
    @news
    def get_state(
        detail: Literal["summary", "section", "notes", "clip"] = "summary",
        section: str | None = None,
        track: str | None = None,
    ) -> dict[str, Any]:
        caller()
        state = store.state
        if detail == "summary":
            if section or track:
                raise BandroomError(
                    "BAD_ARGUMENT",
                    "The summary takes no section or track",
                    where="detail",
                    hint="Add detail='section' (with section), or detail='clip' or 'notes' (with section and track).",
                )
            return views.summary(state)
        if not section:
            raise BandroomError("BAD_ARGUMENT", f"detail='{detail}' needs a section", where="section", hint="Give the section's name, as in the summary's 'sections'.")
        if detail == "section":
            return views.section_view(state, section)
        if not track:
            raise BandroomError("BAD_ARGUMENT", f"detail='{detail}' needs a track", where="track", hint="Give the track's id, as in the summary's 'tracks'.")
        if detail == "clip":
            return views.clip_view(state, section, track)
        return views.notes_view(state, section, track)

    def sounds(soundfont: str | None = None) -> tuple[str | None, list[Any]]:
        return soundfont_sounds(ws, soundfont)

    def refresh_midi() -> dict[str, Any]:
        """Keep common.mid in step with the song after a write; a failed export is reported, not raised."""
        return refresh_common_mid(store, ws)

    @mcp.tool(
        description=(
            "Set the song's structure. sections: the whole list of sections in order, e.g. [{'name':'Intro','bars':4},{'name':'A','bars':8},"
            "{'name':'B','bars':8},{'name':'A','bars':8}]; a name used twice is the same section and shares its clips. "
            "A new section may start as a copy of an existing one, clips and chords included: {'name':'A2','bars':8,'copy_of':'A'} "
            "(use this to change one repeat only, or to rename a section). "
            "chords: chords per section name, bars separated by '|', e.g. {'A': 'Cmaj7 | Am7 | Dm7 G7 | Cmaj7'}; when given it replaces all chords, "
            "left out it is kept. tempo_map: tempo changes (see set_tempo); left out they are kept. "
            "sections is always the whole list. A section whose clips still hold notes or automation cannot be dropped. "
            "Tempo changes stay on their bars when the song gets longer or shorter. Main agent only."
        )
    )
    @_errors
    @news
    def set_structure(sections: list[dict[str, Any]], chords: dict[str, str] | None = None, tempo_map: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        agent = caller()
        current = store.state.get("structure") or {}
        names = {section.get("name") for section in sections if isinstance(section, dict)}
        if chords is None:  # not given: keep the chords of the sections that stay, as far as their new lengths reach
            bars = {s.get("name"): s.get("bars") for s in sections if isinstance(s, dict) and isinstance(s.get("bars"), int)}
            chords = {
                name: " | ".join(part.strip() for part in text.split("|")[: bars.get(name)])
                for name, text in (current.get("chords") or {}).items()
                if name in names
            }
        kept_tempo = tempo_map is None  # not given: keep the tempo changes
        if kept_tempo:
            tempo_map = current.get("tempo_map") or []
        bars_before = sum(section["bars"] for section in current.get("sections", []))
        try:
            appended = store.append(agent, "structure_set", {"sections": sections, "chords": chords, "tempo_map": tempo_map})
        except BandroomError as exc:
            if exc.code == "BAD_TEMPO" and kept_tempo:
                raise BandroomError(
                    "BAD_TEMPO",
                    "The song's tempo changes were kept, and one of them no longer fits the new length",
                    where="tempo_map",
                    hint="Tempo changes stay on their bars. Pass tempo_map in this call with bars that fit the new structure (an empty list removes them); get_state shows the current ones.",
                ) from exc
            raise
        brief = views.song_brief(store.state)
        out = {"revision": appended.revision, "form": brief["form"], "bar_count": brief["bar_count"]}
        if kept_tempo and tempo_map and bars_before and brief["bar_count"] != bars_before:
            out["tempo_warning"] = (
                f"The song went from {bars_before} to {brief['bar_count']} bars and its tempo changes stayed on their bars. "
                "Check them with get_state and move them with set_tempo if they should follow the music."
            )
        return {**out, **refresh_midi()}

    @mcp.tool(
        description=(
            "Change the song's title, key or time signature, and where the time signature or key changes. Give only what should change. "
            "title: text. key: e.g. 'C', 'Am', 'F#m', 'Bb' (the key at bar 1). time_sig: e.g. '4/4', '3/4', '6/8' (the time signature at bar 1). "
            "time_sig_changes: the whole list of time signature changes, e.g. [{'bar': 9, 'time_sig': '3/4'}, {'bar': 13, 'time_sig': '4/4'}]; "
            "key_changes: the whole list of key changes, e.g. [{'bar': 17, 'key': 'D'}]. bar is counted over the whole song, from 2; an empty list removes them. "
            "Positions in clips (bar:beat:tick) follow each bar's time signature. A section that repeats must have the same time signatures every time. "
            "Refused if a written clip, chords or tempo change would no longer fit. "
            "Also written into the MIDI file: copyright (text), sequence_number (0-65535), smpte_offset (where the song starts on an SMPTE clock: "
            "{'frame_rate': 24|25|29.97|30, 'hours', 'minutes', 'seconds', 'frames', 'fractional_frames'}), and the whole lists of "
            "markers, cue_points and texts, each [{'bar': 9, 'beat': 1, 'tick': 0, 'text': '...'}] (bar over the whole song; beat and tick optional; "
            "an empty list removes them; section names are already markers). reset: names of copyright, sequence_number or smpte_offset to take away. Main agent only."
        )
    )
    @_errors
    @news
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
        reset: list[str] | None = None,
    ) -> dict[str, Any]:
        given = {
            "title": title, "key": key, "time_sig": time_sig, "time_sig_changes": time_sig_changes, "key_changes": key_changes,
            "copyright": copyright, "sequence_number": sequence_number, "smpte_offset": smpte_offset,
            "markers": markers, "cue_points": cue_points, "texts": texts, "reset": reset,
        }
        appended = store.append(caller(), "song_info_set", {k: v for k, v in given.items() if v is not None})
        song = views.summary(store.state)
        meta = ("copyright", "sequence_number", "smpte_offset", "markers", "cue_points", "texts")
        shown = {k: song[k] for k in ("title", "key", "time_sig", "time_sig_changes", "key_changes", "bar_count", "seconds", *meta) if k in song}
        return {"revision": appended.revision, **shown, **refresh_midi()}

    @mcp.tool(
        description=(
            "Set the song's tempo changes without touching the structure. tempo_map: the whole list, in time order, e.g. "
            "[{'bar': 1, 'bpm': 72}, {'bar': 23, 'bpm': 72}, {'bar': 25, 'bpm': 56, 'ramp': true}] (a ritardando over the last two bars of a 24-bar song). "
            "bar: the bar counted over the whole song from 1; beat (optional, default 1); tick (optional, default 0): ticks after the beat, "
            "for a change between beats (480 to a quarter note); bpm: quarter notes per minute, 20-400. "
            "A change jumps to its tempo; with ramp: true the tempo moves there gradually from the change before it (ritardando, accelerando), "
            "so put a plain change where the gradual one should begin. A change on bar 1 sets the starting tempo. "
            "An empty list removes all changes. Main agent only."
        )
    )
    @_errors
    @news
    def set_tempo(tempo_map: list[dict[str, Any]]) -> dict[str, Any]:
        appended = store.append(caller(), "tempo_set", {"tempo_map": tempo_map})
        summary = views.summary(store.state)
        return {"revision": appended.revision, "bpm": summary["bpm"], "tempo_map": summary["tempo_map"], "seconds": summary["seconds"], **refresh_midi()}

    @mcp.tool(
        description=(
            "Choose the reverb and chorus the whole song uses; tracks send into them with their mix settings. Give only what should change. "
            "reverb: {'type': room1|room2|room3|hall1|hall2|plate|delay|panning_delay, 'time': 0-127 (length), 'level': 0-127, "
            "'damping': 0-7 (higher is darker), 'pre_delay': 0-127}. "
            "chorus: {'type': chorus1|chorus2|chorus3|chorus4|feedback_chorus|flanger|short_delay|short_delay_feedback, "
            "'level', 'rate', 'depth', 'feedback', 'delay': 0-127}. A type brings its own values for every setting you have not set yourself; "
            "settings you set stay when the type changes. null for a setting returns it to the type's own value. reset: ['reverb'] and/or ['chorus'] returns the whole effect to the default (hall2, chorus3); "
            "settings given for it in the same call are applied after the reset. Main agent only."
        )
    )
    @_errors
    @news
    def set_effects(reverb: dict[str, Any] | None = None, chorus: dict[str, Any] | None = None, reset: list[str] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if reverb is not None:
            payload["reverb"] = reverb
        if chorus is not None:
            payload["chorus"] = chorus
        current = store.state.get("effects") or {}
        for effect in reset or []:  # "reverb" or "chorus": back to the default as a whole, then what this call sets
            given = payload.get(effect)
            payload[effect] = {**{name: None for name in current.get(effect) or {}}, **given} if isinstance(given, dict) else None
        appended = store.append(caller(), "effects_set", payload)
        return {"revision": appended.revision, "effects": views.effects_view(store.state), **refresh_midi()}

    @mcp.tool(
        description=(
            "Add a track. track: a short name such as Piano or Drums (letters, digits, underscore, starting with a letter). "
            "instrument: a General MIDI program number (0-127) or its exact name ('Acoustic Grand Piano', 'Electric Bass (finger)', 'Cello'; "
            "get_guide('instruments') lists them), 'drums' for the drum kit, a sound's name from get_sounds, or the numbers to send: "
            "{'program': 0, 'bank': 121, 'bank_lsb': 1} (bank select MSB and LSB), {'program': 25, 'drums': true} for a drum kit. "
            "style: free text on how the track should be played, kept with the track (it does not change the sound). "
            "mix: the track's own mix settings, any of {'volume','pan','reverb','chorus'}, each 0-127 (pan 0 left, 64 center, 127 right); "
            "left out, the instrument's default is used. bend_range: how far pitch bends reach, in semitones (default 2, up to 24). "
            "fine_tuning (cents, -100 to 100), coarse_tuning (semitones, -64 to 63) and modulation_depth_range (semitones, how far full "
            "modulation moves the pitch) tune the track's channel. "
            "soundfont: play the instrument from this soundfont (its path from get_sounds) instead of the default one; the instrument is then "
            "that soundfont's sound of that name, or its sound at that General MIDI program. Main agent only."
        )
    )
    @_errors
    @news
    def create_track(
        track: str,
        instrument: int | str | dict[str, Any],
        style: str = "",
        mix: dict[str, Any] | None = None,
        bend_range: int | None = None,
        fine_tuning: float | None = None,
        coarse_tuning: float | None = None,
        modulation_depth_range: float | None = None,
        soundfont: str | None = None,
    ) -> dict[str, Any]:
        made = add_track(
            store, caller(), track, instrument, style, mix=mix, bend_range=bend_range, fine_tuning=fine_tuning, coarse_tuning=coarse_tuning,
            modulation_depth_range=modulation_depth_range, soundfont=soundfont, sounds=sounds,
        )
        return {**made, **refresh_midi()}

    @mcp.tool(
        description=(
            "Write notes: one clip per section on one track; a clip replaces that track's earlier clip for the section. "
            "clips: [{'section': 'A', 'kind': 'notes', 'notes': [{'position': '1:1:0', 'pitch': 'C4', 'duration': '4n', 'velocity': 90}]}]. "
            "position is bar:beat:tick from the section start (480 ticks per quarter note); duration is 4n/8n/16n, dotted 4n., triplet 8t, or ticks; "
            "velocity 1-127; optional release_velocity and lyric (one syllable). A clip may also hold automation: controllers, bend, pressure, "
            "key_pressure (per pitch) and parameters (NRPN values) (get_guide('automation')). Nothing is written if any clip is wrong; the error says where. "
            "Only the track's owner may write (every track is owned by the main agent). Read get_guide('tools') for the full format and get_guide('performance') to make it sound played."
        )
    )
    @_errors
    @news
    def write_clips(track: str, clips: list[dict[str, Any]]) -> dict[str, Any]:
        appended = store.append(caller(), "clips_written", {"track": track, "clips": clips})
        state = store.state
        drums = library_body(state, state["tracks"][track]["instrument"]).get("drums", False)
        name = (lambda pitch: str(pitch)) if drums else views.pitch_name  # drum tracks are read by drum number
        written = []
        for entry in appended.payload["clips"]:
            clip = entry["clip"]
            section = clip["section"]
            notes, _ = compile_clip(
                clip, section_grid(state, section), section_ticks(state, section) or 0, room=section_room(state, section), where=f"{track}@{section}"
            )
            pitches = [n[2] for n in notes]
            written.append(
                {
                    "section": clip["section"],
                    "notes": len(notes),
                    "range": f"{name(min(pitches))}-{name(max(pitches))}" if pitches else None,
                    "lyrics": sum(1 for n in clip.get("notes", []) if "lyric" in n),
                    "automation": views.curve_names(clip, drums=drums),
                }
            )
        return {"revision": appended.revision, "track": track, "written": written, **refresh_midi()}

    @mcp.tool(
        description=(
            "Change a track: give only what should change. instrument: as in create_track (a General MIDI program number or name, a sound's name, "
            "or numbers such as {'program': 0, 'bank_lsb': 1}; drum tracks stay drum kits). style: free text on how the track should be played. "
            "mix: any of {'volume','pan','reverb','chorus'}, each 0-127 (pan 0 left, 64 center, 127 right); null for a level returns it to the instrument's default. "
            "bend_range: how far pitch bends reach, in semitones (1-24). fine_tuning (cents), coarse_tuning (semitones) and modulation_depth_range (semitones): "
            "the channel's tuning. new_name: a new name for the track (letters, digits, underscore). "
            "instrument_changes: the whole list of places where the track switches instrument during the song, "
            "e.g. [{'bar': 17, 'instrument': 'Strings'}, {'bar': 25, 'beat': 3, 'instrument': 'Mellow Grand Piano'}] (bar over the whole song; beat and tick optional); "
            "the track's instrument plays from the start, an empty list removes them. soundfont: where instrument comes from (see create_track); "
            "a change may also name its own 'soundfont'. "
            "mode_messages: the whole list of channel mode messages, e.g. [{'bar': 1, 'message': 'mono_on'}, {'bar': 33, 'message': 'all_notes_off'}] "
            "(all_sound_off, reset_all_controllers, all_notes_off, omni_off, omni_on, mono_on with optional channels, poly_on). "
            "program_name, device_name: names written into the MIDI file for the track's program and the device it is meant for. "
            "texts: the whole list of text events on the track, [{'bar': 9, 'beat': 1, 'tick': 0, 'text': '...'}] (an empty list removes them). "
            "reset: names of program_name, device_name, fine_tuning, coarse_tuning or modulation_depth_range to take away. "
            "The notes stay as they are. Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
        )
    )
    @_errors
    @news
    def set_track(
        track: str,
        instrument: int | str | dict[str, Any] | None = None,
        style: str | None = None,
        mix: dict[str, Any] | None = None,
        bend_range: int | None = None,
        fine_tuning: float | None = None,
        coarse_tuning: float | None = None,
        modulation_depth_range: float | None = None,
        new_name: str | None = None,
        instrument_changes: list[dict[str, Any]] | None = None,
        mode_messages: list[dict[str, Any]] | None = None,
        soundfont: str | None = None,
        program_name: str | None = None,
        device_name: str | None = None,
        texts: list[dict[str, Any]] | None = None,
        reset: list[str] | None = None,
    ) -> dict[str, Any]:
        result = change_track(
            store, caller(), track, instrument=instrument, style=style, mix=mix, bend_range=bend_range, fine_tuning=fine_tuning,
            coarse_tuning=coarse_tuning, modulation_depth_range=modulation_depth_range, new_name=new_name,
            instrument_changes=instrument_changes, mode_messages=mode_messages, soundfont=soundfont, program_name=program_name,
            device_name=device_name, texts=texts, reset=reset, sounds=sounds,
        )
        return {**result, **refresh_midi()}

    @mcp.tool(
        description=(
            "Delete a track and all its clips. A revert brings them back. "
            "Only the main agent may call this, on tracks it owns (a track the person locked is refused with NOT_OWNER)."
        )
    )
    @_errors
    @news
    def delete_track(track: str) -> dict[str, Any]:
        return {**remove_track(store, caller(), track), **refresh_midi()}

    @mcp.tool(
        description=(
            "List the soundfonts in the project's soundfonts/ folder (subfolders too; the first is the default one tracks play from) "
            "and the sounds one of them offers beyond the 128 General MIDI ones: variations of a program "
            "(another sound at the same program number, chosen with a bank) and drum kits. soundfont: which one (its path; default: the default one). "
            "Without program or search: how many sounds there are, which programs have variations, and the drum kits. program: every sound at that "
            "program number. search: sounds whose name contains the text. Give a sound's exact name as the instrument in create_track or set_track, "
            "with soundfont when it is not the default one; a drum kit only on a drum track."
        )
    )
    @_errors
    @news
    def get_sounds(soundfont: str | None = None, program: int | None = None, search: str | None = None) -> dict[str, Any]:
        caller()
        name, listed = soundfont_sounds(ws, soundfont)
        if name is None:
            raise BandroomError("NO_SOUNDFONT", "The project has no soundfont", hint="Ask the person to run `bandroom connect` in the project folder.")
        return {"soundfonts": soundfont_list(ws), "soundfont": name, **sound_list(listed, program=program, search=search)}

    @mcp.tool(
        description=(
            "Put a tag on part of the song, or on the whole song, with a memo under it. tracks and from_bar/to_bar (bars over the whole song, "
            "as get_selection gives them) say where; leave all three out for the whole song. tag: a name such as bass_hook (made from the track "
            "and section when left out). memo: free text, as long as needed; write #name to point at another tag and @agent_id to call an agent. "
            "status: 'open' or 'done' when the memo asks for something. Tags and memos are not part of the music: they are not in the MIDI file "
            "and a revert does not touch them. Read get_guide('tags')."
        )
    )
    @_errors
    @news
    def create_tag(
        memo: str | None = None,
        tag: str | None = None,
        tracks: list[str] | None = None,
        from_bar: int | None = None,
        to_bar: int | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        return tagging.create_tag(store, caller(), memo=memo, tag=tag, tracks=tracks, from_bar=from_bar, to_bar=to_bar, status=status)

    @mcp.tool(
        description=(
            "Change a tag you made: new_name, or where it is (tracks, from_bar, to_bar; whole_song=true to take it off the bars). "
            "The person may change any tag; an agent only its own (NOT_AUTHOR)."
        )
    )
    @_errors
    @news
    def set_tag(
        tag: str,
        new_name: str | None = None,
        tracks: list[str] | None = None,
        from_bar: int | None = None,
        to_bar: int | None = None,
        whole_song: bool = False,
    ) -> dict[str, Any]:
        return tagging.set_tag(store, caller(), tag, new_name=new_name, tracks=tracks, from_bar=from_bar, to_bar=to_bar, whole_song=whole_song)

    @mcp.tool(description="Delete a tag you made, with its memos. It keeps its name and restore_tag brings it back. The person may delete any tag.")
    @_errors
    @news
    def delete_tag(tag: str) -> dict[str, Any]:
        return tagging.delete_tag(store, caller(), tag)

    @mcp.tool(description="Bring back a deleted tag with its memos.")
    @_errors
    @news
    def restore_tag(tag: str) -> dict[str, Any]:
        return tagging.restore_tag(store, caller(), tag)

    @mcp.tool(
        description=(
            "Write a memo (text) under a tag. Without memo: a new memo (a reply to the ones above it); anyone may reply. "
            "With memo (its number): change a memo you wrote. status: 'open' or 'done'. Write #name to point at a tag and @agent_id to call an agent."
        )
    )
    @_errors
    @news
    def write_memo(tag: str, text: str, memo: int | None = None, status: str | None = None) -> dict[str, Any]:
        return tagging.write_memo(store, caller(), tag, text, memo=memo, status=status)

    @mcp.tool(description="Delete a memo you wrote: tag and memo (its number). restore_memo brings it back. The person may delete any memo.")
    @_errors
    @news
    def delete_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.delete_memo(store, caller(), tag, memo)

    @mcp.tool(description="Bring back a deleted memo: tag and memo (its number).")
    @_errors
    @news
    def restore_memo(tag: str, memo: int) -> dict[str, Any]:
        return tagging.restore_memo(store, caller(), tag, memo)

    @mcp.tool(
        description=(
            "Read tags and their memos. tag: one tag; track: tags on that track; author: tags with something by that author; "
            "deleted=true includes deleted tags and memos. Each tag gives where it is in the song now (bars and labels), or missing=true "
            "when its music is gone. get_state's summary lists the tags in brief."
        )
    )
    @_errors
    @news
    def get_tags(tag: str | None = None, track: str | None = None, author: str | None = None, deleted: bool = False) -> dict[str, Any]:
        caller()
        state = store.state
        if tag is not None:
            if tag not in state.get("tags", {}):
                raise BandroomError("TAG_MISSING", f"No tag {tag!r}", where="tag", hint="get_tags without tag lists them.")
            return {"tags": [tags.view(state, tag, with_deleted=deleted)]}
        return {"tags": tags.listing(state, track=track, author=author, with_deleted=deleted)}

    @mcp.tool(
        description=(
            "Read what the person selected in the studio: tracks and bars. "
            "Call this when they say 'this part', 'here' or 'the selected part'. "
            "Returns selection=null when nothing is selected."
        )
    )
    @_errors
    @news
    def get_selection() -> dict[str, Any]:
        caller()
        selection = load_selection(ws, store.state)
        if selection is None:
            return {
                "selection": None,
                "hint": "Nothing is selected. Ask the person to drag over the tracks and bars in the studio, or to name them (for example Piano@9-16).",
            }
        return {"selection": selection}

    @mcp.tool(
        description=(
            "List the latest changes to the song, newest first: revision, author (your agent id, 'human' for the person, 'system' for the entries made when the project was created), type and target. "
            "in_effect says whether a change is part of the song as it is now or was undone. Use it to find the revision for revert. limit: how many to list (default 20; 0 lists all)."
        )
    )
    @_errors
    @news
    def get_history(limit: int = 20) -> dict[str, Any]:
        caller()
        return song_history.history(store, limit)

    @mcp.tool(
        description=(
            "Undo changes. Without to_revision: undo the last change that is in effect; call again to step further back. "
            "With to_revision: put the whole song as it was right after that change (song info, structure, tracks, notes, mix, effects, tempo), "
            "including changes the person made since. Any revision from get_history may be named, undone changes too. "
            "Nothing is lost: the result's was_at is the revision the song had before, and revert(to_revision=was_at) undoes this revert. "
            "The result lists what was undone and redone, and their authors; if any has author 'human', tell the person. Main agent only."
        )
    )
    @_errors
    @news
    def revert(to_revision: int | None = None) -> dict[str, Any]:
        agent = caller()
        result = song_history.undo(store, agent) if to_revision is None else song_history.revert_to(store, agent, to_revision)
        return {**result, **refresh_midi()}

    @mcp.tool(
        description=(
            "Read the composing guide: how to use the Bandroom tools, what a song can express, and how to make "
            "notes sound played rather than mechanical. Without topic: the overview and the list of topics. "
            "Read it before writing or changing music."
        )
    )
    @_errors
    @news
    def get_guide(topic: str | None = None) -> dict[str, Any]:
        caller()
        return guide(topic)

    @mcp.tool(
        description=(
            "Export MIDI. Without at_revision, writes the latest state to common.mid in the project folder. "
            "With at_revision, writes the song as it was after that revision to exports/."
        )
    )
    @_errors
    @news
    def export_midi(at_revision: int | None = None) -> dict[str, Any]:
        caller()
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


def _error_result(exc: BandroomError) -> CallToolResult:
    error = exc.to_dict()
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(error, ensure_ascii=False))],
        structured_content=error,
        is_error=True,
    )


def _errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn BandroomError into an error result whose text is exactly {code, message, where, hint}."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except BandroomError as exc:
            return _error_result(exc)

    return wrapper


class BandroomServer(MCPServer):
    """The MCP server, with every call's argument names checked against what the tool takes."""

    _accepted: dict[str, set[str]] | None = None

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        if self._accepted is None:
            self._accepted = {tool.name: set((tool.input_schema or {}).get("properties", {})) for tool in await self.list_tools()}
        if name in self._accepted:
            try:
                check_argument_names(name, (arguments or {}).keys(), self._accepted[name])
            except BandroomError as exc:
                return _error_result(exc)
        return await super().call_tool(name, arguments, context)
