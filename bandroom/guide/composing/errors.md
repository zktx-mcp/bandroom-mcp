# Errors

Every error includes `{code, message, where, hint}`. Signature resolution also gives `affected`. The path in `where` locates the value. For example, `Cello@A.notes[3].position` points to the fourth note's position and `occurrences[1].id` points to the second order row's ID. Follow `hint` when present. A refused call records nothing.

| Code | Means | Do |
|---|---|---|
| `NOT_MAIN` | Your role is not `main`; only the main agent changes the song. | Read, and tell the person what you would change. |
| `NOT_OWNER` | The person locked the track (its owner is `human`), or it belongs to another agent. | Do not change it; tell the person what you would change, or ask them to unlock it in the studio. |
| `NO_STRUCTURE` | The song has no structure yet. | Call `set_structure` first. |
| `TRACK_MISSING` | No track with that name. | The hint lists the tracks. Names are exact, including capitals. |
| `TRACK_EXISTS` | A track with that name is already there. | `set_track` to change it, or another name for a second one. |
| `SECTION_MISSING` | No section with that name. | The hint lists the sections. |
| `BAD_SECTION` | A section name, length, copy source, occurrence ID or bar range is invalid. | Use `structure` to check section edits, occurrence IDs and bar ranges. |
| `BAD_CHORDS` | A section's chords cover more bars than the section, or beats that do not fill a bar. | Give one group of chords per bar between `|` and beats for every chord of a bar or for none. See `structure`. |
| `BAD_TRACK` | A track name is not valid. | Any text but empty. |
| `BAD_PAYLOAD` | A list or object has the wrong shape, such as an empty playing order or the same section twice in one `write_clips` call. | Use `where` to find the argument and check its shape. |
| `COMPILE_ERROR` | Something in a clip is wrong: a field name, a value, a note or point starting after its section, a curve. | `where` names the clip and the note or point. Fix that and send the whole call again. |
| `UNSUPPORTED_CLIP_KIND` | The clip's `kind` is one that cannot be written. | Write a `notes` clip. |
| `BAD_POSITION` | A `position` is not a valid position in this time signature. | `bar:beat:tick`; beats from 1 to the beats in a bar; ticks from 0 to one short of a beat, 0–479 in quarter-note beats (or negative, down to −479). |
| `BAD_DURATION` | A `duration` is not a duration. | `4n`, `8n.`, `8t`, or a whole number of ticks. |
| `BAD_PITCH` | A `pitch` is not a note. | `C4`, `F#3`, `Bb5`, or 0–127. |
| `BAD_INSTRUMENT` | Not a General MIDI instrument, numbers out of range, or a change between drums and a pitched instrument. | Use the program number or the exact name, or numbers 0–127 (see `instruments`); the hint suggests close names. |
| `BAD_INSTRUMENT_CHANGE` | An `instrument_changes` entry is not a list item with a position and an instrument, is out of time order, shares a position with another, or sits at the very start or past the song's end. | One change per position, in time order, after the start; what plays from the start is the track's own `instrument`. |
| `BAD_MIX` | A mix setting is not a whole number 0–127, or the setting does not exist. | `volume`, `pan`, `reverb`, `chorus`, `delay`. |
| `BAD_BEND_RANGE` | `bend_range` is not semitones from 0 to 127.99 in whole cents (at most two decimals). | |
| `BAD_TUNING` | `fine_tuning`, `coarse_tuning` or `modulation_depth_range` is out of range, or `coarse_tuning` is not whole. | See `channel` for the ranges. |
| `BAD_GS` | A GS part setting is unknown or out of range. | See `channel`. |
| `BAD_MODE_MESSAGE` | A mode message is unknown, out of time order, past the song, or gives `channels` where it does not belong. | See `channel`. |
| `BEND_TOO_WIDE` | A bend is wider than its track's `bend_range`: one written in a clip, or one already written when the range is narrowed. | Keep bends within the range, or set a wider `bend_range` first (up to 127.99); to narrow the range, rewrite the clip first. A bend kept but not played counts too: give its section that place again before rewriting it. |
| `BAD_EFFECT` | An effect type or setting is wrong. | See `mix` for the types and ranges. |
| `BAD_KEY` | A key is invalid, or two key changes share a position, or a position is outside the performed bars. | Use a key such as `C`, `G`, `Bb` or `F#m`. See `tempo` for key change positions. |
| `TIME_SIG_RESOLUTION_REQUIRED` | A signature edit would lose positions. The error includes `affected` sections, `items` and `choices`. | See `structure` for `time_sig_resolution`. |
| `BAD_TIME_SIG` | A signature, change position or resolution is invalid. | Set bar 1 with `time_sig` and give one change per section bar from bar 2. See `structure` for resolution choices and rebar inputs. |
| `BAD_TEMPO` | A tempo, position or ramp flag is invalid, or there are duplicate entries of the same kind at a position. | Use the bar, pass, beat and tick of the occurrence. See `tempo` for valid positions and ramp targets. |
| `NO_CHANGE` | The call would leave the song as it is: the same structure, tempo changes, clips, song info, effects or track settings, or a `revert` to where the song already is. Nothing was recorded. | Nothing to do; the song is already that way. A whole list or clip written keeps what is kept but not played, which can still shape what plays: the hint names those entries, and `unset` takes such a list or automation field away whole. |
| `NOTHING_TO_UNDO` | `revert`, but the song is as it was created. | Nothing to do. |
| `BAD_REVISION` | `to_revision` is later than the latest change, or from before the song was created. | `get_history` lists the changes; `created_at_revision` is the earliest (see `history`). |
| `TAG_MISSING`, `TAG_EXISTS`, `TAG_DELETED`, `BAD_TAG` | No such tag; the name is taken (deleted tags keep theirs); the tag was deleted (`restore_tag`); the name is not letters, digits, `_` or `-` (no spaces). | See `tags`. |
| `MEMO_MISSING`, `MEMO_DELETED`, `BAD_MEMO` | No such memo; it was deleted (`restore_memo`); empty text, or a status other than `open` or `done`. | See `tags`. |
| `NOT_AUTHOR` | An agent tried to change or delete a tag or memo someone else wrote. | Reply with `write_memo`, or ask the person. |
| `BAD_LOCATION` | `from_bar`/`to_bar` are not bars of the song. | Bars count over the whole song, from 1. |
| `NO_SOUNDFONT`, `BAD_SOUNDFONT` | The project has no soundfont, or the file is not one. | Ask the person to run `bandroom connect`, or to put an `.sf2` or `.sf3` file in `soundfonts/`. |
| `NO_ENGINE`, `ENGINE_FAILED`, `NOTHING_DISPATCHED`, `SOUNDFONT_CHANGED` | Given in `held_unavailable` of `detail="performed"`, not as a refusal: the synthesizer's values cannot be read, because Node.js is missing, the synthesizer run failed, the song sends nothing, or a soundfont was replaced while it was read. The bars still give where they are written, time, tempo and key. | Read those; read again after `SOUNDFONT_CHANGED`; ask the person whether Node.js is installed if `NO_ENGINE`. |
| `SOUNDFONT_MISSING` | No soundfont at that path in `soundfonts/`. | `get_sounds()` lists them by path, such as `piano/Grand.sf2`. |
| `BAD_META` | Copyright, a name, a marker, cue point or text, a sequence number, an SMPTE offset or sequencer-specific bytes are not valid, or such events are out of time order or off the song's bars. | `where` names the field; see `song_info`. |
| `BAD_SYSTEM_EXCLUSIVE` | A system exclusive entry gives neither or both of `message` and `data`, an unknown message, no bytes or bytes outside 0–127 (leave F0 and F7 out), or is out of time order or off the song's bars. | See `song_info`. |
| `UNKNOWN_ARGUMENT` | The call names an argument the tool does not take, often a misspelling. Nothing ran. | The hint lists what the tool takes and the closest name. |
| `UNKNOWN_TOOL` | No tool has that name. | The hint lists the tools. |
| `BAD_ARGUMENT` | An argument is missing or its value has the wrong type (`where` names it: text where an object is expected, a `detail` that does not exist), or a `get_state` `detail` was given a `section` or `track` it does not take, or not one it needs. | Give what the tool's description asks for. |
| `UNKNOWN_TOPIC` | No such guide topic. | The hint lists the topics. |
| `CONFIG_MISSING`, `BAD_CONFIG`, `NO_TOKEN`, `BAD_TOKEN` | The project's settings for this computer are missing or cannot be read, or Bandroom was started without this project's token. | Ask the person to run `bandroom connect` in the project folder and restart the MCP client there. |
| `INTERNAL_ERROR` | Bandroom failed in a way it did not expect. | Read the song with `get_state` to see whether a change was recorded, and tell the person; `bandroom doctor` checks the project. |

`TOO_MANY_TRACKS`: more than 15 tracks besides the first drum track play. After a change it comes as `export_warning` in the result: the change was recorded, but the MIDI file was not rewritten. From `export_midi` it is an error. An `export_warning` with `EXPORT_FAILED` means the project folder could not be written to; the change is recorded all the same. Delete a track the song does not need (`delete_track`), empty it (`"notes": []`, and `unset` for its automation, which also takes the points kept past the end) or combine parts; tracks that play nothing do not count.
