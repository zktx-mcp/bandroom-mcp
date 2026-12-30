# Using the Bandroom tools

Read `words` first if a term here is new to you.

## The tools

| Tool | Use |
|---|---|
| `join` | Read your agent id, role, song summary and active file and opening ID first. |
| `get_state` | Read the song, settings, clips, notes or performed bars. See “Reading the song”. |
| `get_selection` | Tracks and bars marked with Shift. See `directions`. |
| `get_guide` | The overview with project manual status, an installed proposal by `manual`, this guide by topic, or every setting of one block of the synthesizer by `block` (and by `type` where its settings depend on its type): the effects, `gs`, `xg`, `synthesizer`, `generators`, `master`, `key_tuning`, `user_drum_set` and `drum_keys`. |
| `update_manual` | Record the person's `decision` on one `manual` with its `offer` from `get_guide`. See the guide overview. |
| `set_structure` | Edit the sections and their order, and copy sections or some of their bars. See `structure`. |
| `set_song_info` | Change the title, the starting tempo, key and time signature, what the song sends to the whole synthesizer, and what else the MIDI file carries. See `song_info`. |
| `set_effects` | Choose the song's effects: reverb, chorus, delay and equalizer (see `mix`), and the insertion and XG effects (see `effects`). |
| `get_sounds`, `get_voices` | The soundfonts and one's sounds, with `keys` the keys each has a zone for (see `instruments`); the voicebanks and vocoders in `resources/` (see `lyrics`). |
| `set_soundfont` | Write down the person's answer whether a soundfont follows General MIDI (`general_midi`). See `instruments`. |
| `create_track` | Give an `instrument`, with a `port` and `channel` to choose its MIDI channel (see `channel`), or set `kind` to `"vocal"` with optional `voice`, `voice_color`, `vocoder`, `pronunciation` and `lexicons`. Both take `mix` (see `lyrics`). |
| `set_track` | Change a track's `new_name` and mix; an instrument track's instrument, `port`, `channel`, `setup_channels` and `instrument_at_start` (`channel`), style, bend range, tuning, `gs`, `xg`, `synthesizer`, `mode_messages`, `channel_messages` and `track_end` (`channel`), its names and texts (below), `system_exclusive`, `sequencer_specific`; a vocal track's `voice`, `voice_color`, `vocoder`, `pronunciation` and `lexicons`. Notes and kept audio stay. |
| `delete_track` | Delete a track: an instrument track and its clips, a vocal track and its words, expression and audio. |
| `write_clips` | Write notes and automation: one clip per section on one instrument track. |
| `patch_midi` | Change, delete or copy single written notes, points, messages and marks, or a range of them, with `edits`. The rest stays. See `editing`. |
| `check_midi` | What the song's messages do that may not be meant, found without sound: overlaps, silent notes, values that change under a held note. See `editing`. |
| `write_lyrics` | Write a vocal track's words apart from the notes and fit them to one instrument track's melody. See `lyrics`. |
| `write_expression` | Write how a vocal track sings its notes: level, pitch gestures, the voice's tone and single sounds, note by note, also from what its guide plays (`track`, `melody`, `notes`, `replace`). See `expression`. |
| `sing` | Ask an open studio page to render a vocal track you own, as the person's Sing does; no audio comes back. See `singing`. |
| `create_tag`, `set_tag`, `delete_tag`, `restore_tag`, `write_memo`, `delete_memo`, `restore_memo`, `get_tags` | Tags on parts of the song and memos under them, for the person and the agents to talk about the music. See `tags`. |
| `get_history` | The latest changes: who changed what, and when. See `history`. |
| `export_midi` | When the person asks for a MIDI file. See “MIDI files”. |
| `export_wav` | When the person asks for the finished song as audio: the whole common audio output written under the work’s name in `exports/`. See `listening`. |
| `listen` | The common audio output of song `bars`, as WAV audio after the JSON; the person can play the same in the studio. See `listening`. |
| `get_works`, `get_save_points` | List work files or inspect one work’s save points without switching. |
| `create_work`, `open_work`, `save_point`, `copy_work` | Main agent on request only. Create a song, switch works, mark a moment or copy the active work in full or from a point. See `history`. |

A recorded edit returns its `revision`. An answer to a call that identified you, an error too, may also carry `changes_by_others`; a call refused with `TOO_MANY_CALLS` or not identified carries none and uses none up (see `history`). Keep song changes inside the tools. Never edit `.bandroom/` or `work/`.

**Your role.** `join` returns `role`: every call through these tools is the main agent's (`ai.main`, role `main`), which makes structure, song info, effects and track changes. You must own the track for `write_clips`, `patch_midi`, `write_lyrics`, `write_expression`, `set_track` and `delete_track`. A new track is the main agent's; the person can lock it in the studio (owner `human`) and unlock it again, and a locked track refuses your content edits with `NOT_OWNER`. The person can change any track. `sing` needs the vocal track's ownership; the instrument track it follows is only read. Rebar is a structure edit and can preserve performance ticks on any track, a locked one too.

See `errors` for refusals and next steps.

## Reading the song

| `get_state` with | Returns |
|---|---|
| `detail="summary"` (default) | The song at a glance: `title`, `key`, opening `bpm` and `time_sig`, `bar_count`, `revision`, `sections` in playing order (`section`, its `id`, the song's `start_bar`, `bars`), `seconds`; each track's `instrument` (a vocal track's `kind` instead) and its `owner` if not the main agent; `agents`, `tag_count`, `work` (the active work's ID). Names are never shortened; `read_more` says where the rest is. |
| `detail="song"` | All song info (see `song_info`), `chords`, `effects`, the `library`, `lyrics` summaries (`track`, fit `state`, optional `guide`, `voice` and `vocoder`), `shared_addresses` (the tracks that can play from what the song's entries set, as written and with no reset followed, see `song_info`; a track's detail has its own entries') and any `not_played`. |
| `detail="track"`, `track` | An instrument track: all that `set_track` sets (`style`, `mix` its mix settings with the instrument's defaults, `own_mix` its own keys, `unsent_mix` the defaults it does not send), where its MIDI goes (`port`, `channel`, and `other_channels` and `shares_channel` when it has any; see `channel`), `owner`, its sections, and `instruments`: each instrument reference it names, its own and its `instrument_changes` (kept ones too), with what is written for it (see `instruments`). A vocal track: `kind`, `owner`, `mix`, `own_mix`, what sings it. |
| `detail="section"`, `section` | That section as written: bars, time signatures, tempo, key, transposition, marker and chords, and each instrument clip as `write_clips` reports it: notes, `range`, `note_lyrics`, `automation`. Clips are summarized only while the section is in the order: for a section set aside, `clips` is empty and `detail="clip"` still reads what is kept, but `write_clips` takes it only once the section is back in the order. |
| `detail="notes"`, `section`, `track` | Compiled notes on the section grid as `[position, pitch, duration, velocity]`. Duration is in ticks. Drum pitches are numbers. This view precedes transposition and clipping at the song end. |
| `detail="performed"`, `bars`, optional `track` or `conductor` | What plays over those song bars (`"9"` or `"9-12"`): where each is written, transitions, time, tempo, key, and what the synthesizer holds. Beside the bars, the `channels` each track sends to. With a track, or `conductor=true` for the song's own track, also what is written there, each item with its target for `patch_midi` (`written`), and every message its MIDI track sends there with the item it comes from (`sent`). See `performed`. |
| `detail="clip"`, `section`, `track` | The clip exactly as it was written, with note lyrics, release velocities and automation; its `not_played` part stays, sent back or not. |
| `detail="lyrics"`, `track`, optional `bars` | A vocal track’s words, fit, expression, render and latest request; with `bars`, only what is sung there of them. See `lyrics`. |
| `detail="melody"`, `track` | The notes an instrument track plays, numbered, with their velocities, and the `melody` a fit and an expression are written with. See `lyrics`. |

- **To correct a few notes, points or messages, use `patch_midi`** (see `editing`): it leaves the rest of the clip or list alone.
- **Before rewriting a clip, read it with `detail="clip"`.** Change that and send all of it back. A clip rebuilt from `detail="notes"` loses its automation, note lyrics and release velocities.
- Lists, clips and section fields can be sent back as read. An entry names its place by `section` and the `bar` in it; song bars (`bars`, `start_bar`) are for reading and listening.
- Each `detail` takes only the arguments in its row; others are refused (`BAD_ARGUMENT`). `get_state` shows the song as it is now; an earlier state cannot be read (see `history`).
- Read little: one track and one section at a time.

## Building a song

1. `set_structure`: the sections and the chords. Clips cannot be written before the structure exists.
2. `create_track` for each instrument.
3. `write_clips` for each instrument track with notes or automation. Give `track` and `clips`, a list with one clip per section, one or several sections per call. If any clip is wrong, nothing from that call is written; fix what the error points at and send it again.
4. Check the result's `written`: per section, `notes` (how many), `range` (lowest to highest; drum numbers on a drum track), `note_lyrics` (how many) and `automation` should be what you meant.
5. For a sung part, create a vocal track (`kind` `"vocal"`), write its words with `write_lyrics` and fit them to the melody (see `lyrics`). How it is sung beyond the voice's own way is `write_expression` (see `expression`); a sound for its guide that plays like a voice is there too.

## MIDI files

Edits change the song, not a file: no MIDI file is written until someone asks for one. `export_midi` writes MIDI named for the active work in `exports/`, or with `at_revision` that revision in `exports/at-NNNNNN/`. Its `revision` is the one the file holds, even when the song changes while it is written. If a file is already there, only the person's Replace in a dialog on their computer replaces it; otherwise the answer is `EXPORT_FAILED`, saying why (see `errors`).

A MIDI file has no place for `key_bend` curves, `synthesizer` settings and the reverb type `spessa1`. The answer's `not_in_file` names each one the song has, such as `synthesizer.gain`, `Lead.system_exclusive.synthesizer.gain` (one an entry places) or `Lead.key_bend`: tell the person that the file plays without them.

What else the file says of an instrument track is yours to write with `set_track` (and `create_track`, but `texts`): `program_name`, `device_name` and `midi_instrument_name` (its instrument's name when left out), `file_author` (the text naming who wrote it, the agents of its clips when left out; `""` sends none), and `texts` placed on it, each a `text`, or a `lyric`, `marker` or `cue` by its `kind`. An `instrument_changes` entry can give its own `program_name` and `midi_instrument_name`.

## Writing notes

```json write_clips clip
{"section": "A", "kind": "notes", "notes": [
  {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}
]}
```

A clip takes exactly `section`, `kind` (always `"notes"`), `notes`, the automation `controllers`, `bend`, `pressure`, `key_pressure`, `key_bend` and `parameters` (see `automation`), and `unset`, the automation fields to take away whole. Any other field is refused. A clip replaces the track's earlier clip for that section.

| Field | Values |
|---|---|
| `position` | `bar:beat:tick`, counted from 1 at the start of the section. A beat is the note value of the time signature's lower number (a quarter in 4/4, an eighth in 6/8); a quarter note is 480 ticks. The tick is from 0 to one tick short of a beat (0–479 when the beat is a quarter note); `5:3:240` is the and of beat 3 in bar 5. |
| `pitch` | A note name with octave, C4 = 60 (`C4`, `F#3`, `Bb5`), or a MIDI number 0–127. On a drum track the number picks the drum. In a kit of a General MIDI soundfont these are General MIDI's (36 kick, 38 snare, 42 closed hi-hat, 46 open hi-hat, 49 crash, 51 ride, 37 rim); any other kit has its own (see `instruments`). |
| `duration` | `1n 2n 4n 8n 16n 32n`, dotted `4n.`, triplet `8t`, or a whole number of ticks (a number, not text). |
| `velocity` | 1–127, whole. Default 90. |
| `release_velocity` | Optional, 0–127 (default 64, the neutral release): how the note is let go. |
| `lyric` | Optional: a note lyric, text the MIDI file carries on this note (a lyric event). End it with a space when a word ends there, and with a newline when a line ends there. Words a voice sings are lyrics: see `lyrics`. |
| `channel`, `port` | Optional: the MIDI channel the note goes to, 1–16, and its port when that is another, for a note that is to sound apart from the rest of the track (see Ports and channels in `channel`). Left out, the track's own. |
| `tick_order`, `end_tick_order` | Optional whole numbers, 0 when left out: when the note's start and its end go out among what the track sends at their ticks (see Order at one tick in `channel`). |

**Use ticks for a played feel.** Note names like `4n` and tick 0 put every note on the grid. Give `position` with a tick offset (`1:1:7`) and `duration` in ticks (`444`). A negative tick can move the start back by up to one tick less than a beat (−479 in 4/4 or −239 in 6/8). For example, `2:1:-6` is six ticks before bar 2. See `performance`.

**Whole numbers.** Use integers for ticks, velocities, controller values and mix settings. For fractional values check the field rules in `automation`, `channel`, `tempo` and `mix`. Milliseconds to ticks: see `performance`.

## Limits that matter

- **No note before a section starts.** The earliest position is `1:1:0`.
- **A note may run past its section's end** into what follows, written in the clip where it starts. Past the end of the song it is cut when it plays.
- **Same-pitch notes may overlap**, nest or start together on one track; the file keeps each note as written, from its start to its end.
- **A section plays once.** Music that comes again is another section, made with `copy_of`, which you then edit by itself. See `structure`, and `directions` for the vocals to check first.
- **Values last.** A pedal, bend, controller, tempo or key goes on until something else is written, across sections too. See `automation` and `tempo`.
- **Bends stay within the bend range**: ±2 semitones unless the track sets `bend_range` (see `mix`) or an entry gives another where the bend plays (see `channel`).
- **Drum tracks.** The first takes MIDI channel 10; on another channel a kit is made a drum part (a Roland GS message; see Ports and channels in `channel`). A track cannot change between drums and a pitched instrument.
- **Channels.** A new track takes a free MIDI channel, on a further port when port 1 is full, or the `port` and `channel` you give. Vocals use none. The studio plays every port. Some other players play port 1 alone, or all ports on the same 16 channels: tell the person when `detail="track"` shows a `port` above 1 (see `channel`).

## What the export adds by itself

A starting instrument and mix, channels and names. With `instrument_at_start: false`, the track skips the starting instrument and sends only explicit mix levels. See `mix`.

## Checking your work

After writing, run `check_midi` over the bars (see `editing`). It finds same-pitch notes that overlap, notes that start no voice and values that change under a held note, among others. Change what is not meant. Then read back with `get_state` and check:

- notes are not all on tick 0 and not all the same velocity;
- nothing is outside the instrument's sensible range (`get_sounds` with `keys=true` gives the keys the sound has a zone for, see `instruments`);
- the clip's `automation` lists the curves you meant.

Then ask the person to listen in the studio.
