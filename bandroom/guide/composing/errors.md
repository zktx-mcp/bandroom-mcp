# Errors

Errors include `code`, `message`, `where` and `hint`; `affected` can name sections or tracks. A validation refusal records nothing. After an unexpected failure, `get_history` shows whether an edit was recorded. A hint grants no permission: choices not left to you are the person's.

| Code | Means | Do |
|---|---|---|
| `NOT_MAIN` | The action requires the main agent, including `backup`, `restore` and `new_draft`. | See `tools` and `history`. |
| `NOT_OWNER` | The person locked the track (its owner is `human`). | Tell the person what you would change, or ask them to unlock it in the studio. |
| `NO_STRUCTURE` | The song has no structure yet. | `set_structure` writes it. |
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
| `BAD_INSTRUMENT` | Not a General MIDI instrument, numbers out of range, or a change between drums and a pitched instrument. | The program number or exact name, or numbers 0–127 (see `instruments`); the hint suggests close names. |
| `LIBRARY_MISSING` | The instrument or version is not in the song library. | Read `get_state` with `detail="song"` for the references, or give a program number. |
| `BAD_INSTRUMENT_CHANGE` | An `instrument_changes` entry lacks a position or an instrument, is out of order, shares a position, or sits at the start or past the song's end. | The track's `instrument` plays from the start. |
| `BAD_MIX` | Unknown setting or invalid level. | Whole numbers 0–127 for `volume`, `pan`, `reverb`, `chorus` and `delay`, on instrument and vocal tracks. |
| `BAD_BEND_RANGE` | `bend_range` is not semitones from 0 to 127.99 in whole cents (at most two decimals). | |
| `BAD_TUNING`, `BAD_GS`, `BAD_XG`, `BAD_MODE_MESSAGE` | `fine_tuning`, `coarse_tuning` or `modulation_depth_range` is out of range or `coarse_tuning` not whole; a GS or XG part setting is unknown, out of range, the track's own setting under another name, or a drum track's on a pitched one; a mode message is unknown, out of order, past the song, or has misplaced `channels`. | See `channel` for the ranges. |
| `BAD_SYNTHESIZER` | A `synthesizer` setting is unknown or its value is not one it takes. | `get_guide(block="synthesizer")` lists them; see `song_info` and `channel`. |
| `BEND_TOO_WIDE` | A bend in a clip, or one already written when the range is narrowed, is wider than the bend range where it plays: the track's `bend_range`, the one a `settings` entry gives, or for a new bend the one a reset message leaves (see `channel`). The error says at which place of the song. A point the song does not play is held to the widest range the track gives. | Wider bends are taken once `bend_range` is widened, and a narrower range once they are rewritten. Kept bends that do not play count too, until the whole `bend` is `unset` or edited where they play again. |
| `BAD_EFFECT` | An effect, its type or a setting is wrong, or `parameters` came without the type they belong to. | See `mix` for the four GS effects; `get_guide` with `block`, and `type` for its parameters, lists the others' (`effects`). |
| `BAD_KEY` | A key is invalid, two key changes share a position, or a position is outside the performed bars. | A key such as `C`, `Bb` or `F#m`; see `tempo` for change positions. |
| `TIME_SIG_RESOLUTION_REQUIRED` | A signature edit would lose positions. | See `structure` for `time_sig_resolution`. |
| `BAD_TIME_SIG` | A signature, change position or resolution is invalid. | Set bar 1 with `time_sig` and give one change per section bar from bar 2. See `structure`. |
| `BAD_TEMPO` | A tempo, position or ramp flag is invalid, or two entries of one kind share a position. | See `tempo` for positions and ramp targets. |
| `NO_CHANGE` | The call would leave the song as it is; nothing was recorded. | The hint may name entries the write keeps that do not play. |
| `BAD_REVISION` | The revision is out of range for this operation. | Check `get_history`. For `export_midi`, `at_revision` can start at 1. |
| `TAG_MISSING`, `TAG_EXISTS`, `TAG_DELETED`, `BAD_TAG` | No such tag; the name is taken (deleted tags keep theirs); the tag was deleted (`restore_tag`); the name is not letters, digits, `_` or `-` (no spaces). | See `tags`. |
| `MEMO_MISSING`, `MEMO_DELETED`, `BAD_MEMO` | No such memo; it was deleted (`restore_memo`); empty text, or a status other than `open` or `done`. | See `tags`. |
| `NOT_AUTHOR` | The tag or memo is someone else's to change or delete: another made the tag or wrote the memo's current text, or the tag holds a memo the person wrote. | Reply with `write_memo`, or ask the person. |
| `BAD_LOCATION` | `from_bar`/`to_bar` are not bars of the song. | Bars count over the whole song, from 1. |
| `BAD_SELECTION` | The selection saved in the studio cannot be read; it is not taken for none. | Ask the person to select the bars again in the studio. |
| `NO_SOUNDFONT`, `BAD_SOUNDFONT` | No default soundfont (a sound chosen then keeps none and plays nothing), or a soundfont a sound plays from or names is not one, leads outside the project or cannot be read. One no track plays from stops nothing. | With a readable `.sf2` or `.sf3` in `Resources/` (directly for the default), the sound can be chosen again; `get_sounds` lists unreadable ones with their `error`. |
| `SOUNDFONT_MISSING`, `SOUNDFONT_CHANGED` | A track's soundfont is gone from its path in `Resources/`, or another file is there. `listen`, `export_wav` and Play name the track (`affected`) and refuse while it is on; `detail="performed"` lists it under `lacking`. | The person can put the file back or mute the track; choosing its sound again replaces it. Edits and `export_midi` are unaffected. |
| `ENGINE_FAILED` | The engine failed or ran out of time: `detail="performed"` gives why in `held_unavailable`; `listen`, `export_wav` and `get_voices` refuse. | Edits, `export_midi` and reads of time, tempo and key need none. Ask again; if it fails again, tell the person. |
| `BAD_LYRICS`, `BAD_VOCAL_SETTING` | Lyrics or their `fit` cannot be written as given; what sings a vocal track is not written as `set_track` takes it (a path inside `Resources/`, a language tag, a name). | See `lyrics`. |
| `BAD_EXPRESSION` | An entry of `write_expression` cannot be written as given: a note the track does not sing, a `melody` that is not its guide's now, a direction that is unknown or out of range, or a guide value that cannot be read as one level, bend or velocity. Nothing was written. | `where` names the entry and the field; see `expression`. Read the melody again (`get_state` with `detail="melody"`) when it is the melody that is not now's. |
| `NOT_VOCAL`, `NOT_INSTRUMENT` | The track is of the other kind: words, a voice, expression and Sing are a vocal track's; an instrument, clips, a channel and a melody to fit to are an instrument track's. | Name a track of the kind the call takes; in the summary, a vocal track's row has `kind`. |
| `CANNOT_SING`, `WORK_CONFLICT`; `SING_NOT_CLAIMED`; `WORK_UNCONFIRMED`; `NO_SUCH_RENDER` | `sing` asked nothing (or, for `WORK_CONFLICT`, `write_expression` wrote nothing: the song changed meanwhile, so write again); no studio page took its request; whether it was kept is not known; `listen` or `export_wav` read a render replaced meanwhile (nothing made). | See `singing`. |
| `VOCALS_NOT_RENDERED` | `export_wav` wrote no file: vocal tracks switched on have no render, each named with what it lacks (`affected`). | Each needs a render (`sing`, or the person's **Sing**) or the person's mute, which leaves it out; a file request alone asks for neither. Then export again. |
| `OUTSIDE_PROJECT` | `exports/` leads outside the project (a link), so `export_midi` with `at_revision` wrote no file. | Ask the person to make `exports/` a folder inside the project. |
| `PROJECT_REPLACED` | The folder no longer holds the project opened there (moved or swapped). Nothing in it was read or changed; a waiting export wrote no file, and `listen` gave no audio. | Tell the person; restarting Bandroom in that folder opens it. |
| `WORK_REPLACED` | The active work is not the one you last read: a restore or a new draft replaced it. Nothing was applied, and a pending export wrote no file. | Read it anew (`join` or `get_state`'s summary), then decide from it. |
| `NO_WORK`, `WORK_AMBIGUOUS`, `WORK_MISNAMED`, `BAD_EVENT_LOG`, `NO_SUCH_BACKUP`, `BACKUP_AMBIGUOUS`, `BACKUP_FAILED`, `RESTORE_FAILED` | `Work/` has no usable active work (none, several, misnamed, not a plain file, or not a song); no single plain backup has that number; or a backup could not be made and read back. Nothing was replaced. | Ask the person to resolve ambiguous or unreadable files. With no work, use `get_backups` and ask whether to restore or start a draft. |
| `WORK_UNCONFIRMED` | After `backup`, `restore` or `new_draft`: what it put in `Work/` stays, but a step after it failed. | Read the song (`get_state`) and `get_backups`; tell the person what the message says. |
| `WORK_BUSY` | A write to the work was cut off: `restore` or `new_draft` replaced nothing. | Read the song (`get_state`), which finishes or undoes it, then ask again. |
| `WORK_NEWER` | A newer Bandroom saved the work or backup. Its song was not read. | Leave it; see `history`. |
| `WORK_OLDER` | An older Bandroom saved the work or backup, in a form this one does not read or convert. Its song was not read. | Leave it where it is. Tell the person: the version it was made with still opens it. |
| `RMIDI_CONFLICT`, `TOO_MANY_SOUNDS`, `NOT_AVAILABLE` | The studio's RMIDI download only: colliding sound numbers, more kits or banks than an embedded soundfont holds, a kit the file alone would not play, or missing evidence it needs. | Regular MIDI, the studio and WAV are unaffected. Other instruments or soundfonts may avoid it. For a kit see `instruments`: giving it a drum bank can change the kit you hear. |
| `BAD_META` | Copyright, a name, a marker, cue point or text, a sequence number, an SMPTE offset or sequencer-specific bytes are invalid, or out of order or off the song's bars. | `where` names the field; see `song_info`. |
| `BAD_SYSTEM_EXCLUSIVE` | An entry gives none or more than one of the things an entry sends, one that is the song's on a track or a track's on the song, an unknown message, setting or value, no bytes or bytes outside 0–127 (leave F0 and F7 out), or is out of order or off the song's bars. | `where` names the entry and the field; see `song_info`, and `channel` for `settings` and `drum_keys`. |
| `UNKNOWN_ARGUMENT` | The call names an argument the tool does not take. Nothing ran. | The hint lists what the tool takes and the closest name. |
| `UNKNOWN_TOOL`, `UNKNOWN_TOPIC` | No tool, or no guide topic, `block` or `type`, has that name. | The hint lists them. |
| `TOO_MANY_CALLS` | Calls came too fast. Nothing was done, and no `changes_by_others` was given or used up. | Wait as the hint says, then call again. |
| `BAD_ARGUMENT` | An argument is missing, of the wrong type (text for an object, an unknown `detail`), or not one a `get_state` `detail` takes. | Give what the tool's description asks for. |
| `NOT_A_PROJECT` | The folder Bandroom runs in holds no project. | For a new song in the folder the person opened, run the hint's init command; else the person opens the song's folder in the app. |
| `NON_ASCII_PATH` | The folder's path is not all ASCII. | Run nothing; the person moves or renames the folder to an ASCII path and opens it in the app. |
| `INTERNAL_ERROR` | Bandroom failed unexpectedly. | Tell the person; `bandroom-mcp doctor` checks the project. If it does not help, stop that task. |

`TOO_MANY_TRACKS`: more than 15 instrument tracks besides the first drum track play (vocal tracks use no channels; tracks that play nothing do not count). The change is recorded, but `export_midi` and the studio refuse the song until fewer play: one deleted (`delete_track`), emptied (`"notes": []` and its automation `unset`, kept points past the end included) or combined with another.

`EXPORT_FAILED`: `export_midi` or `export_wav` wrote no file, and any file there stays as it was: it could not be written, the person did not choose Replace (Cancel, no answer in time, or no way to ask), or the file or its folder changed meanwhile. Tell the person; export again only when they want it.
