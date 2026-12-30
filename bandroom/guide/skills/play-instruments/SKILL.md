---
name: play-instruments
description: Choose or change a Bandroom instrument, write a part, or edit its notes, pedal and other MIDI expression.
---

# Play an instrument part

Check the active work, target track and passage. Use `get_selection` for marked bars, `get_tags` for the person's directions and `get_state` for the score. Follow their chosen method. A request to compare sounds or suggest changes grants no edit.

## Choose or change a sound

- Use `get_sounds` to check the file, names and variants. For a specific bank, verify the program and bank numbers. Only use General MIDI names where the soundfont is marked accordingly. See `get_guide("instruments")`. For a named project preset, read `skills/system/manage-presets/SKILL.md`.
- For an audition, the person can preview sounds in Studio's **Track** view before choosing. To make a requested change yourself, use `set_track` on a track you own. This retains notes and later instrument changes. For a new part use `create_track`. A pitched track cannot become a drum kit or vice versa.
- Check `get_state(detail="track", track=...)` for the starting choice, shared channels and mix. With `instrument_at_start: false` the channel can play another track's sound. Look at `detail="performed"` over the intended bars for what the synthesizer selected.

## Write and verify the performance

Read `get_guide("tools")` and check the section grid and chord chart. Use `patch_midi` for individual edits to existing items, taking the targets from the performed read's written items. To add material, use `write_clips`. Read `detail="clip"` first and send the whole edited clip, retaining unrelated notes, lyrics, release velocities, routing and curves.

For requested articulation, timing or dynamics, see `get_guide("performance")` for options. Velocity shapes a note's attack. A controller curve can change a held sound if it responds. For example, some expressive sounds need breath control (CC2) from the first note. For requested piano pedalling use `sustain` (CC64) with `step`, checking the harmony and existing pedal points. Values persist across sections. See `get_guide("automation")`.

Changing a vocal guide's notes can leave a stale fit. Check the reply and `get_guide("lyrics")` before refitting on request. Check the edited bars and transitions with `check_midi` and the performed read. Compare with `listen` when needed. Distinguish what you wrote, what the receiver reports and what you actually heard.
