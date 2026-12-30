---
name: balance-and-save
description: Check or adjust a Bandroom mix, compare arrangements, keep a draft or export a requested mix as WAV.
---

# Balance and save

Check the active filename and opening ID with `join`. Follow the person's directions and selected method. Use `get_selection` for marked bars. Studio Mix picks are separate and invisible to the assistant. Resolve uncertain targets before editing.

## Check or adjust the mix

- For an assessment or comparison, leave the song alone. Use `listen` over the same bars and check mutes, vocal recordings and revision. A guide and its rendered voice play independently. Only the person changes mutes. If you cannot hear audio, report what you could verify and ask what they hear.
- To make a requested adjustment, read the relevant tags and `get_state(detail="track", track=...)` again. Check `mix` and `own_mix`. Use `set_track` on a track you own for the requested base levels. They apply across the song. The recording itself stays unchanged. For project presets, read `skills/system/manage-presets/SKILL.md`.
- A track's sends and the song's shared effects have different scopes. Instrument automation and other tracks sharing a channel can override a level. Check `get_guide("mix")` and `get_guide("effects")`. Read back the change and compare the same passage. Explain the settings and any audible difference separately.

## Keep a draft or deliver a file

Check `get_history` for recorded edits. Checking progress grants no switch, save point or copy. A requested save point keeps the revision and mutes inside the work and omits vocal recordings. A full work copy keeps the recordings. Starting a separate arrangement from a point leaves the source intact and starts without recordings. Explain the distinction when it matters. Use `get_guide("history")` for these requests and recheck the active work after switching.

For a requested WAV, check the intended tracks against the actual mutes. Each unmuted vocal needs a recording. Only request synthesis when delegated. Otherwise let the person decide whether to render or mute. `export_wav` saves the whole current mix under the work's name in `exports/`. Check the returned path and revision. Only the person can confirm replacement. After a refusal or missing reply, report what is known and never repeat the export on your own.

To keep multiple mixes, when authorized move the returned WAV to an unused name inside `exports/` with a move that refuses to overwrite. Verify both paths before exporting the next mix. If unavailable, stop and tell the person. They can use **Download WAV** in Studio. See `get_guide("listening")`. For MIDI use `export_midi` on request. MIDI does not carry recorded vocals.
