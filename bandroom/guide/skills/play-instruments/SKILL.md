---
name: play-instruments
description: Choose or change a Bandroom instrument, write a part, or edit its notes, pedal and other MIDI expression.
---

# Play an instrument part

Check the target filename, work ID and `work_locked` with `join` or the default `get_state` summary. Use `get_selection` for marked bars and `get_tags()` for relevant passage and song directions. Follow the creator's chosen method. A request to compare sounds or suggest changes grants no edit.

## Choose or change a sound

- Use `get_sounds` to check the file, names and variants. With `keys=true` give a program or search term. The zones describe possible matches. They cannot confirm a sound was audible. For a specific bank, verify the program and bank numbers. Only use General MIDI names where the soundfont is marked accordingly. See `get_guide("instruments")`. For a named project preset, read `skills/system/manage-presets/SKILL.md`.
- The person can preview sounds in Studio's **Track** view. Check `get_state(detail="track", track=...)` for the starting choice, shared channels and mix. Use `set_track` for a requested starting instrument on a track you own. This retains notes and later instrument changes. For a new part use `create_track`. A pitched track cannot become a drum kit or vice versa.
- With `instrument_at_start: false`, Studio offers preview only. The channel can follow an explicit program change or another track. Read `detail="performed"` over the intended bars for the MIDI messages and the sound the synthesizer selected. For a requested program change, edit the relevant message on a track you own as described below.

## Write and verify the performance

Read `get_guide("tools")` and check the section grid and chord chart. Use MCP even when Studio has no editor for the requested detail.

- **Change existing items.** Read `get_state(detail="performed", bars="9-12", track="Keys")` for the intended bars and instrument, or use `conductor=true` in place of the track for song events. For each intended edit, pass the second element of the selected `written.items` row as the target to `patch_midi`. See `get_guide("editing")` for changing, deleting or copying a point, note, message or range.
- **Add notes or curves.** For an existing clip, read `detail="clip"` and send the whole edited clip with `write_clips`. Retain unrelated notes, lyrics, release velocities, routing and curves. See `get_guide("automation")` for pressure, key bends and NRPN parameters. Look up SoundFont generators with `get_guide(block="generators")`.
- **Route and order messages.** See `get_guide("channel")` for ports, channels, RPN messages, tuning and `tick_order`. Use `set_track` for track settings and lists. See `get_guide("song_info")` for song-wide system exclusive messages and `get_guide("tempo")` for tempo changes. Read any list before replacing it.

For requested articulation, timing or dynamics, see `get_guide("performance")` for options. Velocity can change a note's attack or tone, depending on the sound. A controller curve can change a held sound if it responds. Some expressive sounds need a `breath` curve (CC2) from the first note. Check that CC2 precedes the intended attack on its channel, including at section changes. For requested piano pedalling use `sustain` (CC64) with `step`, checking the harmony and existing pedal points. Values persist across sections. See `get_guide("automation")`.

Changing a vocal guide's notes can leave a stale fit. Check the reply and `get_guide("lyrics")` before refitting on request. Use `check_midi` for diagnostics. Recheck the edited bars and transitions with `get_guide("performed")` as a reference. Compare the written item with `sent.messages`, its port and channel, and the values the receiver reports. Check `sent.beside` for engine-only events and `held_unavailable` for missing receiver evidence. Use `listen` for audio and say what you actually heard.
