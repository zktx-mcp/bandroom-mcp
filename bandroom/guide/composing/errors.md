# Errors

Errors give `{code, message, where, hint}`; signature resolution can also give `affected`. `where` points to the input, such as `occurrences[1].id`; follow `hint` when given. A validation refusal records nothing. After an unexpected failure, check `get_history` before retrying a write.

| Code | Means | Do |
|---|---|---|
| `NOT_MAIN` | Your role is not `main`; structure, song info, effects, track changes and `revert` are the main agent's. | Read, and tell the person what you would change. |
| `NOT_OWNER` | The person locked the track (its owner is `human`), or it belongs to another agent. | Tell the person what you would change, or ask them to unlock it in the studio. |
| `NO_STRUCTURE` | The song has no structure yet. | Call `set_structure` first. |
| `TRACK_MISSING`, `TRACK_EXISTS` | No track has that name; a track has it already. | Check capitalization (see `words`); `set_track` changes a track, another name makes a second one. |
| `SECTION_MISSING` | No section with that name. | The hint lists the sections. |
| `BAD_SECTION` | A section name, length, copy source, occurrence ID or bar range is invalid. | See `structure`. |
| `BAD_CHORDS` | A section's chords cover more bars than the section, or beats that do not fill a bar. | One group per bar between `|`, with beats for every chord of a bar or none. See `structure`. |
| `BAD_TRACK` | A track name is not valid. | Any text but empty. |
| `BAD_PAYLOAD` | A list or object has the wrong shape, such as an empty playing order or the same section twice in one `write_clips` call. | `where` names the argument; check its shape. |
| `COMPILE_ERROR` | A clip's field name, value or curve is wrong, or a note or point starts after its section. | `where` names the clip and the note or point; fix it and send the whole call again. |
| `UNSUPPORTED_CLIP_KIND` | The clip's `kind` cannot be written. | Write a `notes` clip. |
| `BAD_POSITION` | A `position` is not a valid position in this time signature. | `bar:beat:tick`; beat 1 to the beats in a bar; tick 0 to one short of a beat (0–479 in quarter-note beats, or negative down to −479). |
| `BAD_DURATION` | A `duration` is not a duration. | `4n`, `8n.`, `8t`, or a whole number of ticks. |
| `BAD_PITCH` | A `pitch` is not a note. | `C4`, `F#3`, `Bb5`, or 0–127. |
| `BAD_INSTRUMENT` | Not a General MIDI instrument, numbers out of range, or a change between drums and a pitched instrument. | Use the program number or exact name, or numbers 0–127 (see `instruments`); the hint suggests close names. |
| `LIBRARY_MISSING` | The instrument or version is not in the song library. | Read `get_state` with `detail="song"` for the references, or give a program number. |
| `BAD_INSTRUMENT_CHANGE` | An `instrument_changes` entry lacks a position or an instrument, is out of time order, shares a position, or sits at the start or past the song's end. | One per position, in time order, after the start (the track's `instrument` plays from the start). |
| `BAD_MIX` | A mix setting is unknown or not a whole number 0–127. | `volume`, `pan`, `reverb`, `chorus`, `delay`. |
| `BAD_BEND_RANGE` | `bend_range` is not semitones from 0 to 127.99 in whole cents (at most two decimals). | |
| `BAD_TUNING`, `BAD_GS`, `BAD_MODE_MESSAGE` | `fine_tuning`, `coarse_tuning` or `modulation_depth_range` is out of range, or `coarse_tuning` is not whole; a GS part setting is unknown or out of range; a mode message is unknown, out of time order, past the song, or gives `channels` where it does not belong. | See `channel` for the ranges. |
| `BEND_TOO_WIDE` | A bend in a clip, or one already written when the range is narrowed, is wider than its track's `bend_range`. | Keep bends within it, or widen `bend_range` first; to narrow it, rewrite the clip first. A kept bend that does not play counts too: `unset` the whole `bend`, or edit it where it plays again. |
| `BAD_EFFECT` | An effect type or setting is wrong. | See `mix` for the types and ranges. |
| `BAD_KEY` | A key is invalid, two key changes share a position, or a position is outside the performed bars. | A key such as `C`, `Bb` or `F#m`; see `tempo` for change positions. |
| `TIME_SIG_RESOLUTION_REQUIRED` | A signature edit would lose positions. | See `structure` for `time_sig_resolution`. |
| `BAD_TIME_SIG` | A signature, change position or resolution is invalid. | Set bar 1 with `time_sig` and give one change per section bar from bar 2. See `structure`. |
| `BAD_TEMPO` | A tempo, position or ramp flag is invalid, or two entries of one kind share a position. | See `tempo` for positions and ramp targets. |
| `NO_CHANGE` | The call would leave the song as it is (also a `revert` to where it is). Nothing was recorded. | Nothing to do. When kept entries that do not play still shape what plays, the hint names them and how to remove them. |
| `NOTHING_TO_UNDO` | `revert`, but the song is as it was created. | Nothing to do. |
| `BAD_REVISION` | The revision is out of range for this operation. | Check `get_history`. For `revert`, `created_at_revision` is the earliest target. For `export_midi`, `at_revision` can start at 1. |
| `TAG_MISSING`, `TAG_EXISTS`, `TAG_DELETED`, `BAD_TAG` | No such tag; the name is taken (deleted tags keep theirs); the tag was deleted (`restore_tag`); the name is not letters, digits, `_` or `-` (no spaces). | See `tags`. |
| `MEMO_MISSING`, `MEMO_DELETED`, `BAD_MEMO` | No such memo; it was deleted (`restore_memo`); empty text, or a status other than `open` or `done`. | See `tags`. |
| `NOT_AUTHOR` | The tag or memo is someone else's to change or delete. | Reply with `write_memo`, or ask the person. |
| `BAD_LOCATION` | `from_bar`/`to_bar` are not bars of the song. | Bars count over the whole song, from 1. |
| `BAD_SELECTION` | `get_selection`: the selection the person saved in the studio cannot be read; it is not taken for none. | Ask the person to select the bars again in the studio. |
| `NO_SOUNDFONT`, `BAD_SOUNDFONT` | No default soundfont (a sound chosen then keeps none and plays nothing), or a soundfont a sound plays from or names is not one, leads outside the project or cannot be read. One no track plays from stops nothing. | Put a readable `.sf2` or `.sf3` in `Resources/` (directly for the default), then choose the sound again. `get_sounds` lists what cannot be read with its `error`. |
| `SOUNDFONT_MISSING`, `SOUNDFONT_CHANGED` | A track's soundfont is gone from its path in `Resources/`, or another file is there. The track is not played: `listen` and Play name it (`affected`) and refuse while it is on; `detail="performed"` lists it under `lacking`. | Ask the person to put the file back or switch the track off, or choose its sound again. Edits and `export_midi` are not affected. |
| `ENGINE_FAILED` | The engine failed, or the call's time ran out: `detail="performed"` gives why in `held_unavailable`; `listen` and `get_voices` refuse. | Edits, `export_midi` and reads of time, tempo and key need none. For `listen`, ask for fewer bars or bars nearer the start. |
| `BAD_LYRICS`, `LYRICS_MISSING` | Lyrics or their `fit` cannot be written as given (`where` names the field); no such lyrics. | See `lyrics`. |
| `CANNOT_SING`, `VOICE_UNAVAILABLE`, `WORK_CONFLICT`; `SING_NOT_CLAIMED`; `WORK_UNCONFIRMED`; `NO_SUCH_RENDER` | `sing` asked nothing; no studio page took its request; whether it was kept is not known; `listen` read a render replaced meanwhile (no audio). | See `singing`. |
| `LISTENING_NOT_ALLOWED` | The person has not let you listen in this project, or stopped it before the answer. No audio. | Work from the numbers. You may ask whether they want to turn on AI listening in the studio; not again if they decline. See `listening`. |
| `LISTENING_FAILED`, `LISTENING_LINKED` | `listen` gave no audio: the listening permission could not be looked up or read, or is a link under `.bandroom/listening`. Nothing there is changed. | Tell the person what the message and hint say; ask again once it is put right. |
| `OUTSIDE_PROJECT` | `exports/` leads outside the project (a link), so `export_midi` with `at_revision` wrote no file. | Ask the person to make `exports/` a folder inside the project. |
| `PROJECT_REPLACED` | The folder no longer holds the project opened there (moved or swapped). Nothing in it was read or changed; a waiting `export_midi` wrote no file. | Tell the person; restarting Bandroom in that folder opens it. |
| `WORK_REPLACED` | The active work is not the one you last read: a restore or a new draft put another in its place. Nothing was read from or changed in it; a waiting `export_midi` wrote no file. | Read the song (`get_state`), then decide from it. |
| `NO_WORK`, `WORK_AMBIGUOUS`, `WORK_MISNAMED`, `BAD_EVENT_LOG`, `NO_SUCH_BACKUP`, `BACKUP_AMBIGUOUS`, `BACKUP_FAILED`, `RESTORE_FAILED` | `Work/` has no usable active work (none, several, misnamed, not a plain file, or not a song); no single plain backup has that number; or a backup could not be made and read back. Nothing was replaced. | Tell the person what the message says; only they sort out `Work/`. `get_backups` lists the numbers. |
| `WORK_UNCONFIRMED` | After `backup`, `restore` or `new_draft`: what it put in `Work/` stays, but a step after it failed. | Read the song (`get_state`) and `get_backups`; tell the person what the message says. |
| `WORK_BUSY` | A write to the work was cut off: `restore` or `new_draft` replaced nothing. | Read the song (`get_state`), which finishes or undoes it, then ask again. |
| `RMIDI_CONFLICT`, `TOO_MANY_SOUNDS`, `NOT_AVAILABLE` | The studio's RMIDI download only: colliding sound numbers, more kits or banks than an embedded soundfont holds, or missing evidence it needs. | Ask the person before changing instruments, or keep regular MIDI. |
| `BAD_META` | Copyright, a name, a marker, cue point or text, a sequence number, an SMPTE offset or sequencer-specific bytes are invalid, or out of time order or off the song's bars. | `where` names the field; see `song_info`. |
| `BAD_SYSTEM_EXCLUSIVE` | An entry gives neither or both of `message` and `data`, an unknown message, no bytes or bytes outside 0–127 (leave F0 and F7 out), or is out of time order or off the song's bars. | See `song_info`. |
| `UNKNOWN_ARGUMENT` | The call names an argument the tool does not take. Nothing ran. | The hint lists what the tool takes and the closest name. |
| `UNKNOWN_TOOL`, `UNKNOWN_TOPIC` | No tool, or no guide topic, has that name. | The hint lists them. |
| `TOO_MANY_CALLS` | Calls came too fast. Nothing was done, and no `changes_by_others` was given or used up. | Wait as the hint says, then call again. |
| `BAD_ARGUMENT` | An argument is missing, of the wrong type (text for an object, an unknown `detail`), or not one a `get_state` `detail` takes; `where` names it. | Give what the tool's description asks for. |
| `CONFIG_MISSING`, `BAD_CONFIG`, `NO_TOKEN`, `BAD_TOKEN` | This computer's settings for the project are missing or unreadable, or Bandroom started without the project's token. | The main agent runs `bandroom connect` in the project folder; the person restarts the MCP client there. |
| `INTERNAL_ERROR` | Bandroom failed unexpectedly. | Check with `get_state` whether a change was recorded and tell the person; `bandroom doctor` checks the project. |

`TOO_MANY_TRACKS`: more than 15 tracks besides the first drum track play. The change is recorded, but `export_midi` and the studio refuse the song until you delete a track (`delete_track`), empty it (`"notes": []`, and `unset` for its automation, kept points past the end included) or combine parts. Tracks that play nothing do not count.

`EXPORT_FAILED`: `export_midi` wrote no file, and a file already there is left as it was: it could not be written, the person did not choose Replace (Cancel, no answer in time, or no way to ask), or the file or its folder changed meanwhile. Tell the person; export again only when they want it.
