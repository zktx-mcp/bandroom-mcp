---
name: balance-and-save
description: Check or adjust a Bandroom mix, compare arrangements, keep a draft or export a requested mix as WAV.
---

# Balance and save

Confirm the target filename, work ID and `work_locked` from `join` or the default `get_state` summary. Follow the person's directions and selected method. Use `get_selection` for marked bars. Studio Mix picks are separate and invisible to the assistant. Resolve uncertain targets before editing.

## Check or adjust the mix

- For an assessment or comparison, leave the song alone. Use `listen` over the same bars and check mutes, vocal recordings and revision. A guide and its rendered voice play independently. Only the person changes mutes. If you cannot hear audio, report what you could verify and ask what they hear.
- To make a requested adjustment, read the relevant tags and `get_state(detail="track", track=...)` again. Check `mix` and `own_mix`. Use `set_track` on a track you own for the requested base levels. They apply across the song. For a passage alone, see `get_guide("automation")` for instrument curves or `get_guide("expression")` for vocal dynamics on the next render. Base mix changes leave the recording intact. For project presets, read `skills/system/manage-presets/SKILL.md`.
- A track's sends and the song's shared effects have different scopes. Instrument automation and other tracks sharing a channel can override a level. Check `get_guide("mix")` and `get_guide("effects")`. For example, inspect supported types with `get_guide(block="gs_insertion")` and add `type` for a type's parameters. Use `set_effects` for shared starting effects only when that scope is intended.
- Read back the settings. With `detail="performed"` and song `bars`, check which effects run and where sends go. A send alone cannot establish an audible return. Compare the same passage with the intended mutes.

## Keep a draft or deliver a file

Check `get_history` for recorded edits. Checking progress grants no switch, save point or copy. Only an unlocked work can mark a new save point. A requested save point keeps the revision and mutes inside the work and omits vocal recordings. A full work copy keeps the recordings, save points and work lock. Starting a separate arrangement from a point leaves the source intact and starts without recordings. Explain the distinction when it matters. Use `get_guide("history")` for these requests and recheck the target work after switching.

For a requested WAV, pass only the requested song `bars` and instrument or vocal `tracks` to `export_wav`. Omit `bars` for the full song length. Omit `tracks` to use saved mutes even for a passage. An explicit list includes exactly those tracks even if muted. Use it directly without checking or changing mutes. Every included vocal needs a recording. Muting cannot remove a named track. Only request synthesis when delegated.

Explain the scope first. All mixes use the same WAV named after the work in `exports/`. Only the person can confirm replacement. Check and report the path, revision, bars, included `tracks`, `excluded` tracks outside the selection and all saved mutes (`muted`). A track can be both muted in Studio and included in the file. If nothing was written, resolve the cause and continue within the request. Stop if the person declines replacement. If the outcome is uncertain or the reply is missing, report what you know and check the outcome with the person before retrying.

To keep multiple mixes, when authorized move the returned WAV to an unused name inside `exports/` with a move that refuses to overwrite. Verify both paths before exporting the next mix. If you cannot move the WAV safely, stop and ask the person to move it to an unused name before you save the next mix. Studio’s **Download WAV** only saves the whole mix. See `get_guide("listening")`. For MIDI use `export_midi` on request. Check `not_in_file` for engine-only choices. MIDI and Studio's RMIDI download omit recorded vocals.
