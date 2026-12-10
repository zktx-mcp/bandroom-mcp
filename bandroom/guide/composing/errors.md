# Errors

Every error is `{code, message, where, hint}`. `where` points at the value: `Cello@A.notes[3].position` is the `position` of the fourth note of the Cello's clip in section A; `tempo_map[1].bar`, `mix.pan`, `reverb.time` name the field. `hint`, when present, is the next step. A refused call records nothing, even when only one clip of several was wrong.

| Code | Means | Do |
|---|---|---|
| `NOT_MAIN` | Your role is not `main`; only the main agent changes the song. | Read, and tell the person what you would change. |
| `NOT_OWNER` | The person locked the track (its owner is `human`), or it belongs to another agent. | Do not change it; tell the person what you would change, or ask them to unlock it in the studio. |
| `NO_STRUCTURE` | The song has no structure yet. | Call `set_structure` first. |
| `TRACK_MISSING` | No track with that name. | The hint lists the tracks. Names are exact, including capitals. |
| `TRACK_EXISTS` | A track with that name is already there. | `set_track` to change it, or another name for a second one. |
| `SECTION_MISSING` | No section with that name. | The hint lists the sections. |
| `BAD_SECTION` | A section name, length or `copy_of` is wrong. | Names: any text but empty. A repeated name must keep its length. `copy_of` needs an existing section and a new name; leave it out for a section that already exists. |
| `BAD_CHORDS` | A section's chords cover more bars than the section, or beats that do not fill a bar. | One group of chords per bar between `|`; beats for every chord of a bar or for none (see `tools`). |
| `BAD_TRACK` | A track name is not valid. | Any text but empty. |
| `BAD_PAYLOAD` | A list or object has the wrong shape: no sections, no clips, the same section twice in one `write_clips` call. | `where` names the argument. |
| `STRUCTURE_CONFLICT` | The new structure would drop or cut notes or automation that are written. | Keep the section, empty its clips first (no notes and no automation), or rename it with `copy_of` (see `tools`). |
| `COMPILE_ERROR` | Something in a clip is wrong: a field name, a value, a note starting after its section or ending after the song, a curve. | `where` names the clip and the note or point. Fix that and send the whole call again. |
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
| `BEND_TOO_WIDE` | A bend is wider than its track's `bend_range`: one written in a clip, or one already written when the range is narrowed. | Keep bends within the range, or set a wider `bend_range` first (up to 127.99); to narrow the range, rewrite the clip first. |
| `BAD_EFFECT` | An effect type or setting is wrong. | See `mix` for the types and ranges. |
| `NESTED_NOTES` | A note would start and end inside a longer note of the same pitch on its track (also across sections, when a note rings on). | End the longer note before the shorter one starts, or let the shorter one end at or after the longer one. |
| `TIME_SIG_CONFLICT` | A time signature change would give a repeated section different bars, or a written clip would no longer fit its bars. | Give that occurrence its own name (`copy_of`), or rewrite the clip first (see `song_info`). |
| `BAD_KEY` | Not a key, or a key change's bar is out of range. | `C`, `G`, `Bb`, `F#m`, ... (see `song_info`). |
| `BAD_TIME_SIG` | Not a time signature, or a time signature change's bar is 1, past the end of the song, or not after the one before it. | See `song_info`. Change bars count over the whole song, from 2; set bar 1 with `time_sig`. |
| `BAD_TEMPO` | A tempo change is out of range or out of order, or a kept one no longer fits after `set_structure` made the song shorter. | See `tempo`. Bars count over the whole song; pass `tempo_map` with the structure when the length changes. |
| `NO_CHANGE` | The call would leave the song as it is: the same structure, tempo changes, clips, song info, effects or track settings, or a `revert` to where the song already is. Nothing was recorded. | Nothing to do; the song is already that way. |
| `NOTHING_TO_UNDO` | `revert`, but the song is as it was created. | Nothing to do. |
| `BAD_REVISION` | `to_revision` is later than the latest change, or from before the song was created. | `get_history` lists the changes; `created_at_revision` is the earliest (see `history`). |
| `TAG_MISSING`, `TAG_EXISTS`, `TAG_DELETED`, `BAD_TAG` | No such tag; the name is taken (deleted tags keep theirs); the tag was deleted (`restore_tag`); the name is not letters, digits, `_` or `-` (no spaces). | See `tags`. |
| `MEMO_MISSING`, `MEMO_DELETED`, `BAD_MEMO` | No such memo; it was deleted (`restore_memo`); empty text, or a status other than `open` or `done`. | See `tags`. |
| `NOT_AUTHOR` | An agent tried to change or delete a tag or memo someone else wrote. | Reply with `write_memo`, or ask the person. |
| `BAD_LOCATION` | `from_bar`/`to_bar` are not bars of the song. | Bars count over the whole song, from 1. |
| `NO_SOUNDFONT`, `BAD_SOUNDFONT` | The project has no soundfont, or the file is not one. | Ask the person to run `bandroom connect`, or to put an `.sf2` or `.sf3` file in `soundfonts/`. |
| `SOUNDFONT_MISSING` | No soundfont at that path in `soundfonts/`. | `get_sounds()` lists them by path, such as `piano/Grand.sf2`. |
| `BAD_META` | Copyright, a name, a marker, cue point or text, a sequence number, an SMPTE offset or sequencer-specific bytes are not valid, or such events are out of time order or off the song's bars. | `where` names the field; see `song_info`. |
| `BAD_SYSTEM_EXCLUSIVE` | A system exclusive entry gives neither or both of `message` and `data`, an unknown message, no bytes or bytes outside 0–127 (leave F0 and F7 out), or is out of time order or off the song's bars. | See `song_info`. |
| `UNKNOWN_ARGUMENT` | The call names an argument the tool does not take, often a misspelling. Nothing ran. | The hint lists what the tool takes and the closest name. |
| `UNKNOWN_TOOL` | No tool has that name. | The hint lists the tools. |
| `BAD_ARGUMENT` | An argument is missing or its value has the wrong type (`where` names it: text where an object is expected, a `detail` that does not exist), or a `get_state` `detail` was given a `section` or `track` it does not take, or not one it needs. | Give what the tool's description asks for. |
| `UNKNOWN_TOPIC` | No such guide topic. | The hint lists the topics. |
| `CONFIG_MISSING`, `BAD_CONFIG`, `NO_TOKEN`, `BAD_TOKEN` | The project's settings for this computer are missing or cannot be read, or Bandroom was started without this project's token. | Ask the person to run `bandroom connect` in the project folder and restart the MCP client there. |
| `INTERNAL_ERROR` | Bandroom failed in a way it did not expect. | Read the song with `get_state` to see whether a change was recorded, and tell the person; `bandroom doctor` checks the project. |

`TOO_MANY_TRACKS`: more than 15 tracks besides the first drum track play. After a change it comes as `export_warning` in the result: the change was recorded, but the MIDI file was not rewritten. From `export_midi` it is an error. An `export_warning` with `EXPORT_FAILED` means the project folder could not be written to; the change is recorded all the same. Delete a track the song does not need (`delete_track`), empty it (no notes, no automation) or combine parts; tracks that play nothing do not count.
