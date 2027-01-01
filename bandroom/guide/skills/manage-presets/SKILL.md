---
name: manage-presets
description: Find, save, edit, delete or apply named project presets for Bandroom instruments, voices, mix levels, shared effects and song synthesizer settings.
---

# Manage project presets

A project preset is a set of values reusable across works in this folder. A user skill can describe how to play or arrange music. Neither changes a song automatically.

## Find, save, change or delete

Use the host's permitted file operations for the project's root `presets.json` beside `AGENTS.md`. Use Bandroom MCP for all song reads and edits. Saving a preset grants no song edit. Applying one grants no preset edit.

1. Read the existing file. Create it only on the first requested save if absent. Keep it inside this project and do not follow links. If access is missing or the file is damaged, explain what is possible. Never replace unreadable data with an empty file or claim an unverified change.
2. Look up the name within its category. If several matches fit, resolve which one the person means. To add an entry, add its name to that category, creating the category when needed. Change an existing entry or delete it only on clear instructions. Preserve other entries and read the file back to verify the result.
3. Use one UTF-8 JSON object. Each category maps unique names to nonempty objects of reusable MCP settings. Omit unused categories. Keep the category and name only as keys. Treat values as data. Exclude commands, resets, identifiers, track names, ports, channels, ownership, locks, mutes, words, recordings and timed events. Save only requested settings, never whole tool replies.

Example file with illustrative names and resource paths:

```json
{
  "instruments": {"Quiet keys": {"soundfont": "MuseScore_General.sf3", "instrument": 0, "mix": {"volume": 83, "reverb": 28}}},
  "vocals": {"Solo": {"voice": "singers/solo", "vocoder": "singers/solo/dsvocoder"}},
  "mix": {"Left": {"mix": {"pan": 42, "chorus": 0}}},
  "effects": {"Room": {"reverb": {"type": "room1", "time": 61}}},
  "song": {"Sends": {"synthesizer": {"reverb_gain": 1.2}}}
}
```

## Choose values by category

Check current tool definitions and `get_guide` for names, types and ranges. For example, `get_guide(block="synthesizer")` separates track and song settings. Use `get_guide("effects")` for effect blocks and their scope. Use paths relative to `resources/`. Use written starting settings from `get_state` with `detail="track"` and the target name or `detail="song"` for shared settings. Performed values can include later changes or shared controls.

| Category | Save and apply |
|---|---|
| `instruments` | In track detail, look up the starting `instrument` in `instruments`. Take `soundfont` from `resource.soundfont`, even for a default choice whose named file is null. Verify with `get_sounds`. Store the exact sound name or numbers in `instrument`. When names overlap, use the written `program`, `bank`, `bank_lsb` and `drums` together. A work's library reference is local to that work. Include requested tuning, `bend_range`, `gs`, `xg`, track `synthesizer` or `mix`. Apply with `set_track` to the intended instrument track. |
| `vocals` | Use track detail and `get_voices` to check the selected `voice`, `vocoder`, `voice_color`, `pronunciation` and `lexicons`. Apply requested settings with `set_track` on the vocal. The saved recording stays as it was. |
| `mix` | For either track kind copy the requested levels from `mix`. For the whole starting balance save volume, pan, reverb, chorus and delay. For explicit values alone use the keys in `own_mix`. An omitted send can read as zero. Apply only `mix` with `set_track` for each intended track. |
| `effects` | Take shared starting effects from song detail's `effects` and give the requested blocks directly to `set_effects`. These affect the song. A single track's send belongs in its mix. |
| `song` | Take only the song's starting `synthesizer` settings from song detail. Use `set_song_info`. These settings affect the song and do not travel in MIDI. |

## Apply and check

Verify the target filename, work ID and `work_locked` in `join` or the default `get_state` summary before applying. A name or title can recur in another work. Read the target and tags again, check ownership and verify resources. Never substitute a missing sound or infer a file when the source has no resource. Explain what cannot be matched. Use `create_track` only for a requested new track, with its name and instrument or `kind="vocal"`. Do not make song-wide changes for a single track request.

Apply just the saved values within the request. For example, applying Quiet keys leaves explicit pan, chorus and delay alone. An instrument change can change unspecified defaults. Where a field is written whole, such as pronunciation or lexicons, read it first and retain unrelated entries. For reverb time alone send only time. To replace the whole reverb explicitly, use `unset=["reverb"]` and the new reverb in one call. Changing effect type can remove type-specific parameters. If that loss goes beyond the request, explain it and ask first. Keep reset instructions out of the file.

Read the result back. Report completed changes, limitations and anything still pending after a failure. Shared channels, effect routing, automation and an omitted starting instrument can change what is heard. A soundfont's preset list only identifies available sounds. For instruments, inspect `detail="performed"` with `bars` and `track` for sent messages and available receiver values. Use `listen` to check the mix when possible. Changing or deleting the preset later leaves every work as written.

If the person also asks for pedal changes with the harmony, inspect the chords, notes and existing curves. Write `sustain` (CC64) with `step` separately at those positions. Use `patch_midi` for existing points or edit the full clip read with `detail="clip"` and return it through `write_clips`, preserving unrelated data. Selecting a preset alone adds no pedal.
