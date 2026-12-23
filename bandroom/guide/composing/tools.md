# Using the Bandroom tools

Read `words` first if a term here is new to you.

## The tools

| Tool | Use |
|---|---|
| `join` | Call first. Tells you your agent id, your role and a short summary of the song. |
| `get_state` | Read the song, settings, clips, notes or performed bars. See “Reading the song”. |
| `get_selection` | What the person selected in the studio, when they say "this part" or "here"; see `directions`. |
| `get_guide` | This guide. |
| `set_structure` | Edit shared sections, the whole occurrence order or individual occurrence settings. See `structure`. |
| `set_song_info` | Change the title, the starting tempo, key and time signature, and what else the MIDI file carries. See `song_info`. |
| `set_effects` | Choose the song's reverb, chorus, delay and equalizer. See `mix`. |
| `get_sounds`, `get_voices` | The soundfonts and one's sounds beyond General MIDI (see `instruments`); the voicebanks and vocoders in `Resources/` (see `lyrics`). |
| `create_track` | Add a track with an instrument, and optionally its mix. |
| `set_track` | Change a track's instrument, style, mix, bend range, tuning, `gs` and mode messages (`channel`), `new_name`, `program_name`, `device_name`, `texts`, `system_exclusive`, `sequencer_specific`. The notes stay. |
| `delete_track` | Delete a track and its clips. A revert brings them back. |
| `write_clips` | Write notes and automation: one clip per section on one track. |
| `write_lyrics` | Write lyrics apart from the notes and fit them to one track's melody. See `lyrics`. |
| `sing` | Ask an open studio page to render lyrics your track sings, whole, as the person's Sing does; no audio comes back. See `singing`. |
| `create_tag`, `set_tag`, `delete_tag`, `restore_tag`, `write_memo`, `delete_memo`, `restore_memo`, `get_tags` | Tags on parts of the song and memos under them, for the person and the agents to talk about the music. See `tags`. |
| `get_history` | The latest changes: who changed what, and whether each is still part of the song. |
| `revert` | Undo the last change, or put the song back as it was after an earlier one. See `history`. |
| `export_midi` | When the person asks for a MIDI file. See “MIDI files”. |
| `listen` | The common audio output of song `bars`, as WAV audio after the JSON, while the person lets you listen; they can play it in the studio. See `listening`. |
| `get_backups`, `backup`, `restore`, `new_draft` | The work's numbered backups in `Work/`. Only when the person asks: back up the work, restore a backup, or start a new draft. |

A successful write returns its `revision`. An answer to a call that identified you, an error too, may also carry `changes_by_others`; a call refused with `TOO_MANY_CALLS` or not identified carries none and uses none up (see `history`). Keep changes inside the tools. Never edit `.bandroom/` or `Work/`.

**Your role.** `join` returns `role`. Structure, song info, effects, track changes and `revert` are the main agent's (`NOT_MAIN` for another role). Clips are the track owner's: `write_clips` needs the track's ownership, and so does `write_lyrics` for lyrics on a track (see `lyrics`), and `set_track` and `delete_track` need both the `main` role and the ownership. A new track is the main agent's; the person can lock it in the studio (owner `human`) and unlock it again, and a locked track refuses your content edits with `NOT_OWNER`. The person can change any track. With the `player` role you can read, and tell the person what you would change. Rebar is a structure edit and can preserve performance ticks on any track, a locked one too.

**Errors** are `{code, message, where, hint}`: `where` points at the clip, note or field. Read `errors` for the ones you are likely to meet.

## Reading the song

| `get_state` with | Returns |
|---|---|
| `detail="summary"` (default) | The song at a glance: `title`, `key`, opening `bpm` and `time_sig`, `bar_count`, `revision`, `occurrences` (`id`, `section`, `start_bar`, `bars`), `seconds`; each track's `instrument` and its `owner` if not the main agent; `agents`, `tag_count`, `lyrics_count` when there are lyrics. Names are never shortened; `read_more` says where the rest is. |
| `detail="song"` | All song info (see `song_info`), `chords`, `effects`, the `library`, each lyrics' `state`, `track`, `voice` and `vocoder`, and `not_played`. |
| `detail="track"`, `track` | One track whole: all that `set_track` sets (`style`, `mix` its mix settings with the instrument's defaults, `own_mix` its own keys), `owner`, its sections, and `instruments`: each instrument reference it names, its own and its `instrument_changes` (kept ones too), with what is written for it (see `instruments`). |
| `detail="section"`, `section` | That section's grid, chords, defaults and occurrence settings, and, per track, its clip as `write_clips` reports it: notes, `range`, `note_lyrics`, `automation`. Clips are summarized only while the section is in the order: for a section set aside, `clips` is empty and `detail="clip"` still reads what is kept, but `write_clips` takes it only once the section is back in the order. |
| `detail="notes"`, `section`, `track` | Compiled notes on the section grid as `[position, pitch, duration, velocity]`. Duration is in ticks. Drum pitches are numbers. This view precedes occurrence repeats, transposition and clipping at the song end. |
| `detail="performed"`, `bars` | What plays over those song bars (`"9"` or `"9-12"`): where each is written, transitions, time, tempo, key, and what the synthesizer holds. See `performed`. |
| `detail="clip"`, `section`, `track` | The clip exactly as it was written, with note lyrics, release velocities and automation; its `not_played` part stays, sent back or not. |
| `detail="lyrics"`, `lyrics` | Lyrics whole, with how their fit stands. See `lyrics`. |
| `detail="melody"`, `track` | The notes the track plays, numbered, and the `melody` a fit is written with. See `lyrics`. |

- **Before changing a clip, read it with `detail="clip"`.** Change that and send all of it back. A clip rebuilt from `detail="notes"` loses its automation, note lyrics and release velocities.
- To send the order again, take `occurrences` from the summary as read. See `structure` for section and occurrence edits.
- Each `detail` takes only the arguments in its row; others are refused (`BAD_ARGUMENT`). `get_state` shows the song as it is now; an earlier state cannot be read (see `history`).
- Read little: one track and one section at a time.

## Building a song

1. `set_structure`: the sections and the chords. Clips cannot be written before the structure exists.
2. `create_track` for each instrument.
3. `write_clips` for each track: `track` and `clips`, a list with one clip per section, one or several sections per call. If any clip in a call is wrong, nothing from that call is written; fix what the error points at and send the call again.
4. Check the result's `written`: per section, `notes` (how many), `range` (lowest to highest; drum numbers on a drum track), `note_lyrics` (how many) and `automation` should be what you meant.
5. For a sung part, write its words with `write_lyrics` and fit them to the melody (see `lyrics`).

## MIDI files

Edits change the song, not a file: no MIDI file is written until someone asks for one. `export_midi` writes the latest state to `common.mid`, or with `at_revision` the song after that revision to `exports/at-NNNNNN.mid`. Its `revision` is the one the file holds, even when the song changes while it is written. If a file is already there, the person is asked in a dialog on their computer whether to replace it; only Replace replaces it. Otherwise it stays as it was and the answer is `EXPORT_FAILED`, saying why. Tell the person, and export again only when they want it.

## Writing notes

```json write_clips clip
{"section": "A", "kind": "notes", "notes": [
  {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}
]}
```

A clip takes exactly `section`, `kind` (always `"notes"`), `notes`, the automation `controllers`, `bend`, `pressure`, `key_pressure` and `parameters` (see `automation`), and `unset`, the automation fields to take away whole. Any other field is refused. A clip replaces the track's earlier clip for that section.

| Field | Values |
|---|---|
| `position` | `bar:beat:tick`, counted from 1 at the start of the section. A beat is the note value of the time signature's lower number (a quarter in 4/4, an eighth in 6/8); a quarter note is 480 ticks. The tick is from 0 to one tick short of a beat (0–479 when the beat is a quarter note); `5:3:240` is the and of beat 3 in bar 5. |
| `pitch` | A note name with octave, C4 = 60 (`C4`, `F#3`, `Bb5`), or a MIDI number 0–127. On a drum track use General MIDI drum numbers (36 kick, 38 snare, 42 closed hi-hat, 46 open hi-hat, 49 crash, 51 ride, 37 rim). |
| `duration` | `1n 2n 4n 8n 16n 32n`, dotted `4n.`, triplet `8t`, or a whole number of ticks (a number, not text). |
| `velocity` | 1–127, whole. Default 90. |
| `release_velocity` | Optional, 0–127 (default 64, the neutral release): how the note is let go. |
| `lyric` | Optional: a note lyric, text the MIDI file carries on this note (a lyric event), copied with the clip wherever it plays. End it with a space when a word ends there, and with a newline when a line ends there. Words a voice sings are lyrics: see `lyrics`. |

**Use ticks for a played feel.** Note names like `4n` and tick 0 put every note on the grid. Give `position` with a tick offset (`1:1:7`) and `duration` in ticks (`444`). A negative tick can move the start back by up to one tick less than a beat (−479 in 4/4 or −239 in 6/8). For example, `2:1:-6` is six ticks before bar 2. See `performance`.

**Whole numbers.** Use integers for ticks, velocities, controller values and mix settings. For fractional values check the field rules in `automation`, `channel`, `tempo` and `mix`. For instance, `fine_tuning` accepts fractional cents and `coarse_tuning` takes whole semitones.

Milliseconds to ticks: `ticks = ms × bpm × 480 / 60000`. At 120 BPM one tick is about 1 ms.

## Limits that matter

- **No note before a section starts.** The earliest position is `1:1:0`.
- **A note may run past its section's end** into what follows, written in the clip where it starts. Past the end of the song it is cut when it plays. Section starting values apply even under a ringing note. Portamento control (84) gets no starting value (see `automation`).
- **Same-pitch notes may overlap**, nest or start together on one track; the file keeps each note as written, from its start to its end.
- **Occurrences share clips.** Use occurrence settings to vary the performance, or an independent section with `copy_of` to vary the writing. See `structure` and `tempo`.
- **Bends stay within the track's bend range**: ±2 semitones unless the track sets `bend_range` (see `mix`).
- **Drum tracks.** The first plays on MIDI channel 10; each other drum track gets its own channel as a drum part (a Roland GS message). A track cannot change between drums and a pitched instrument.
- **15 tracks besides the first drum track** can play in the MIDI file. With more, tracks that play nothing (no notes, no automation) give up their channel but keep texts and system exclusive; if more than 15 still play, the export fails (`TOO_MANY_TRACKS`) until one is deleted or emptied, or tracks are combined.

## What the export adds by itself

A starting mix per instrument, an automatic sustain pedal on pianos, program changes and channels. See `mix`.

## Checking your work

After writing, read back with `get_state` and check:

- same-pitch notes overlap only where meant (a synth may end the sound at the first one's end);
- notes are not all on tick 0 and not all the same velocity;
- nothing is outside the instrument's sensible range;
- the clip's `automation` lists the curves you meant.

Then ask the person to listen in the studio.
