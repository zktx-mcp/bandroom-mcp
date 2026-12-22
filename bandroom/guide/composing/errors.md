# Errors

Errors give `{code, message, where, hint}`; signature resolution can also give `affected`. `where`, when present, points to the input, such as `occurrences[1].id`. Follow `hint` when given. A validation refusal records nothing. After an unexpected failure, check `get_history` before retrying a write.

| Code | Means | Do |
|---|---|---|
| `NOT_MAIN` | Your role is not `main`; structure, song info, effects, track changes and `revert` are the main agent's. | Read, and tell the person what you would change. |
| `NOT_OWNER` | The person locked the track (its owner is `human`), or it belongs to another agent. | Tell the person what you would change, or ask them to unlock it in the studio. |
| `NO_STRUCTURE` | The song has no structure yet. | Call `set_structure` first. |
| `TRACK_MISSING` | No track with that name. | Check capitalization; surrounding whitespace is ignored and names compare in Unicode NFC. See `words`. |
| `TRACK_EXISTS` | A track with that name is already there. | `set_track` to change it, or another name for a second one. |
| `SECTION_MISSING` | No section with that name. | The hint lists the sections. |
| `BAD_SECTION` | A section name, length, copy source, occurrence ID or bar range is invalid. | See `structure` for section edits, occurrence IDs and bar ranges. |
| `BAD_CHORDS` | A section's chords cover more bars than the section, or beats that do not fill a bar. | One group per bar between `|`, with beats for every chord of a bar or none. See `structure`. |
| `BAD_TRACK` | A track name is not valid. | Any text but empty. |
| `BAD_PAYLOAD` | A list or object has the wrong shape, such as an empty playing order or the same section twice in one `write_clips` call. | `where` names the argument; check its shape. |
| `COMPILE_ERROR` | A clip's field name, value or curve is wrong, or a note or point starts after its section. | `where` names the clip and the note or point; fix it and send the whole call again. |
| `UNSUPPORTED_CLIP_KIND` | The clip's `kind` is one that cannot be written. | Write a `notes` clip. |
| `BAD_POSITION` | A `position` is not a valid position in this time signature. | `bar:beat:tick`; beat 1 to the beats in a bar; tick 0 to one short of a beat (0–479 in quarter-note beats, or negative down to −479). |
| `BAD_DURATION` | A `duration` is not a duration. | `4n`, `8n.`, `8t`, or a whole number of ticks. |
| `BAD_PITCH` | A `pitch` is not a note. | `C4`, `F#3`, `Bb5`, or 0–127. |
| `BAD_INSTRUMENT` | Not a General MIDI instrument, numbers out of range, or a change between drums and a pitched instrument. | Use the program number or exact name, or numbers 0–127 (see `instruments`); the hint suggests close names. |
| `LIBRARY_MISSING` | The instrument or version is not in the song library. | Read `get_state` with `detail="song"` for the references, or give a program number. |
| `BAD_INSTRUMENT_CHANGE` | An `instrument_changes` entry lacks a position or an instrument, is out of time order, shares a position with another, or sits at the very start or past the song's end. | One per position, in time order, after the start; the track's own `instrument` plays from the start. |
| `BAD_MIX` | A mix setting is unknown or not a whole number 0–127. | `volume`, `pan`, `reverb`, `chorus`, `delay`. |
| `BAD_BEND_RANGE` | `bend_range` is not semitones from 0 to 127.99 in whole cents (at most two decimals). | |
| `BAD_TUNING` | `fine_tuning`, `coarse_tuning` or `modulation_depth_range` is out of range, or `coarse_tuning` is not whole. | See `channel` for the ranges. |
| `BAD_GS` | A GS part setting is unknown or out of range. | See `channel`. |
| `BAD_MODE_MESSAGE` | A mode message is unknown, out of time order, past the song, or gives `channels` where it does not belong. | See `channel`. |
| `BEND_TOO_WIDE` | A bend in a clip, or one already written when the range is narrowed, is wider than its track's `bend_range`. | Keep bends within it, or widen `bend_range` first; to narrow it, rewrite the clip first. A bend kept but not played counts too: with its section in the order, give it that place again to edit the bend, or `unset` the whole `bend`; a section set aside must come back first. |
| `BAD_EFFECT` | An effect type or setting is wrong. | See `mix` for the types and ranges. |
| `BAD_KEY` | A key is invalid, two key changes share a position, or a position is outside the performed bars. | A key such as `C`, `Bb` or `F#m`; see `tempo` for change positions. |
| `TIME_SIG_RESOLUTION_REQUIRED` | A signature edit would lose positions. The error includes `affected` sections, `items` and `choices`. | See `structure` for `time_sig_resolution`. |
| `BAD_TIME_SIG` | A signature, change position or resolution is invalid. | Set bar 1 with `time_sig` and give one change per section bar from bar 2. See `structure` for resolution choices and rebar inputs. |
| `BAD_TEMPO` | A tempo, position or ramp flag is invalid, or two entries of one kind share a position. | See `tempo` for positions (the occurrence's bar, pass, beat and tick) and ramp targets. |
| `NO_CHANGE` | The call would leave the song as it is (the same structure, tempos, clips, song info, effects or track settings, or a `revert` to where it is). Nothing was recorded. | Nothing to do. A whole list, chart or clip written keeps some entries that do not play, which can still shape what plays: the hint names them and how to remove them. |
| `NOTHING_TO_UNDO` | `revert`, but the song is as it was created. | Nothing to do. |
| `BAD_REVISION` | The revision is out of range for this operation. | Check `get_history`. For `revert`, `created_at_revision` is the earliest target. For `export_midi`, `at_revision` can start at 1. |
| `TAG_MISSING`, `TAG_EXISTS`, `TAG_DELETED`, `BAD_TAG` | No such tag; the name is taken (deleted tags keep theirs); the tag was deleted (`restore_tag`); the name is not letters, digits, `_` or `-` (no spaces). | See `tags`. |
| `MEMO_MISSING`, `MEMO_DELETED`, `BAD_MEMO` | No such memo; it was deleted (`restore_memo`); empty text, or a status other than `open` or `done`. | See `tags`. |
| `NOT_AUTHOR` | The tag or memo is someone else's to change or delete. | Reply with `write_memo`, or ask the person. |
| `BAD_LOCATION` | `from_bar`/`to_bar` are not bars of the song. | Bars count over the whole song, from 1. |
| `BAD_SELECTION` | `get_selection`: the selection the person saved in the studio cannot be read; it is not taken for none. | Ask the person to select the bars again in the studio. |
| `NO_SOUNDFONT`, `BAD_SOUNDFONT` | No default soundfont; or the soundfont needed (the default or one named) is not a soundfont, leads outside the project, or this computer did not let Bandroom read it or the folder holding it. A file the song does not use does not stop playback. | For playback, put a readable `.sf2` or `.sf3` directly in `soundfonts/`; one in a subfolder is chosen by path. A successful `get_sounds` lists each file or folder that cannot be read with its `error`. |
| `NO_ENGINE`, `ENGINE_FAILED`, `SOUNDFONT_CHANGED` | `held_unavailable` in `detail="performed"` says why synthesizer values are missing; a soundfont the song needs that is missing or unreadable gives `SOUNDFONT_MISSING` or `BAD_SOUNDFONT` there, and nothing plays in its place. `listen` refuses with the same codes and no audio. `ENGINE_FAILED` also when the call's time ran out. | Read positions, time, tempo and key; editing and `export_midi` still work. Retry after a file change. `NO_ENGINE`: check that Node.js is available. For `listen`, ask for fewer bars, or bars nearer the start. |
| `LISTENING_NOT_ALLOWED` | The person has not let you listen in this project, or stopped it before release. No audio. | Work from the numbers. You may ask whether they want to turn on AI listening in the studio; not again if they decline. See `listening`. |
| `LISTENING_FAILED`, `OUTPUT_CHANGED`, `LISTENING_LINKED` | `listen` released no audio: something could not be kept or read, a listening file no longer holds what was kept, or something under `.bandroom/listening` is a link (the message says which). Bandroom leaves those files as they are. | Tell the person what the message and hint say; ask again once it is put right. |
| `OUTSIDE_PROJECT` | `exports/` leads outside the project (a link), so `export_midi` with `at_revision` wrote no file. | Ask the person to make `exports/` a folder inside the project. |
| `PROJECT_REPLACED` | The project folder was moved or now holds another project than the one Bandroom opened. Nothing was read or changed there; an `export_midi` waiting for the person wrote no file. | Tell the person: restarting Bandroom in that folder opens it. |
| `RMIDI_CONFLICT` | Sound numbers collided and the studio found no verified placement; only this download is blocked. | Check the sounds and numbers the studio download shows. Ask the person before changing instruments, or keep regular MIDI with the original soundfonts. |
| `TOO_MANY_SOUNDS` | The selected sounds need more kit programs or banks at one program than an embedded soundfont has. | Use regular MIDI with the original soundfonts or ask which sounds to change. |
| `NOT_AVAILABLE` | The RMIDI check lacks a sound, selection or evidence about the written file that it needs. | The studio download result says why; a missing observation is not a conflict. Song detail still reports the written song. |
| `SOUNDFONT_MISSING` | No soundfont at that path in `soundfonts/`. | Check the path against a successful `get_sounds` list. |
| `BAD_META` | Copyright, a name, a marker, cue point or text, a sequence number, an SMPTE offset or sequencer-specific bytes are invalid, or out of time order or off the song's bars. | `where` names the field; see `song_info`. |
| `BAD_SYSTEM_EXCLUSIVE` | A system exclusive entry gives neither or both of `message` and `data`, an unknown message, no bytes or bytes outside 0–127 (leave F0 and F7 out), or is out of time order or off the song's bars. | See `song_info`. |
| `UNKNOWN_ARGUMENT` | The call names an argument the tool does not take, often a misspelling. Nothing ran. | The hint lists what the tool takes and the closest name. |
| `UNKNOWN_TOOL` | No tool has that name. | The hint lists the tools. |
| `TOO_MANY_CALLS` | Calls came too fast; refused before identifying you. Nothing was done, and no `changes_by_others` was given or used up. | Wait as the hint says, then call again. |
| `BAD_ARGUMENT` | An argument is missing or of the wrong type (`where` names it: text for an object, an unknown `detail`), or a `get_state` `detail` got a `section` or `track` it does not take, or lacks one it needs. | Give what the tool's description asks for. |
| `UNKNOWN_TOPIC` | No such guide topic. | The hint lists the topics. |
| `CONFIG_MISSING`, `BAD_CONFIG`, `NO_TOKEN`, `BAD_TOKEN` | This computer's settings for the project are missing or unreadable, or Bandroom started without the project's token. | The main agent runs `bandroom connect` in the project folder; the person restarts the MCP client there. |
| `INTERNAL_ERROR` | Bandroom failed in a way it did not expect. | Check with `get_state` whether a change was recorded and tell the person; `bandroom doctor` checks the project. |

`TOO_MANY_TRACKS`: more than 15 tracks besides the first drum track play. The change is recorded, but `export_midi` refuses with this error and the studio cannot play the song until it is fixed. Delete an unneeded track (`delete_track`), empty it (`"notes": []`, and `unset` for its automation, kept points past the end included) or combine parts; tracks that play nothing do not count.

`EXPORT_FAILED`: `export_midi` wrote no file; the message says why: it could not be written there, or a file is there and the person did not choose Replace (they chose Cancel, did not answer in time, or could not be asked on this computer), or the file or its folder changed meanwhile. A file already there is left as it was. Tell the person; export again only when they want it.
