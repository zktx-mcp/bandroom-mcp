# Using the Bandroom tools

Read `words` for unfamiliar terms. The same tools cover controls with and without a Studio editor. Read the current work and intended target before acting.

Use `get_works` to find filenames. Only `open_work(file)` changes the selected work for this connection. Wait for `join` or the default `get_state` without a filename before editing the new target. To read a reference without changing that target, pass its `file` to `join`, `get_state`, `get_tags`, `get_selection`, `get_history`, `check_midi`, `listen` or `get_save_points`. A tab change has no effect on this choice.

## The tools

| Tool | Use |
|---|---|
| `join` | Read your agent id, role, song summary, project, filename, work ID and work lock first. |
| `get_state` | Read the song, settings, clips, notes or performed bars. See “Reading the song”. |
| `get_selection` | Tracks and bars marked with Select bars or Shift. See `directions`. |
| `get_guide` | The overview with project manual status, an installed proposal by `manual`, this guide by topic, or every setting of one block of the synthesizer by `block` (and by `type` where its settings depend on its type): the effects, `gs`, `xg`, `synthesizer`, `generators`, `master`, `key_tuning`, `user_drum_set` and `drum_keys`. |
| `update_manual` | Record the person's `decision` on one `manual` with its `offer` from `get_guide`. See the guide overview. |
| `set_structure` | Edit the sections and their order, and copy sections or some of their bars. See `structure`. |
| `set_song_info` | Change the title, the starting tempo, key and time signature, what the song sends to the whole synthesizer, and what else the MIDI file carries. See `song_info`. |
| `set_effects` | Choose the song's effects: reverb, chorus, delay and equalizer (see `mix`), and the insertion and XG effects (see `effects`). |
| `get_sounds`, `get_voices` | The soundfonts and one's sounds, with `keys` the keys each has a zone for (see `instruments`); the voicebanks and vocoders in `resources/` (see `lyrics`). |
| `download_singing_engine` | With the person’s explicit consent in conversation, pass `download_offer` from `get_voices` as `consent` to start one background download. Explain the offer first. See `singing`. |
| `set_soundfont` | Write down the person's answer whether a soundfont follows General MIDI (`general_midi`). See `instruments`. |
| `create_track` | Give an `instrument`, with a `port` and `channel` to choose its MIDI channel (see `channel`), or set `kind` to `"vocal"` with optional `voice`, `voice_color`, `vocoder`, `pronunciation` and `lexicons`. Both take `mix` (see `lyrics`). |
| `set_track` | Rename a track with `new_name` or adjust its mix. For instruments set the sound, style, names, texts, `port`, `channel`, `setup_channels`, `instrument_at_start`, bend range, tuning, `gs`, `xg`, `synthesizer`, `mode_messages`, `channel_messages`, `track_end`, `system_exclusive` and `sequencer_specific` (see `channel`). For vocals set `voice`, `voice_color`, `vocoder`, `pronunciation` and `lexicons`. Notes and kept audio stay. |
| `delete_track` | Delete a track: an instrument track and its clips, a vocal track and its words, expression and audio. |
| `write_clips` | Write notes and automation: one clip per section on one instrument track. |
| `patch_midi` | Change, delete or copy single written notes, points, messages and marks, or a range of them, with `edits`. The rest stays. See `editing`. |
| `check_midi` | What the song's messages do that may not be meant, found without sound: overlaps, silent notes, values that change under a held note. See `editing`. |
| `write_lyrics` | Write a vocal track's words apart from the notes and fit them to one instrument track's melody. See `lyrics`. |
| `write_expression` | Write how a vocal track sings its notes: level, pitch gestures, the voice's tone and single sounds, note by note, also from what its guide plays (`track`, `melody`, `notes`, `replace`). See `expression`. |
| `sing` | Ask a Studio tab for this unlocked work to render a vocal track you own, as the person's Sing does; no audio comes back. See `singing`. |
| `create_tag`, `set_tag`, `delete_tag`, `restore_tag`, `write_memo`, `delete_memo`, `restore_memo`, `get_tags` | Tags on parts of the song and memos under them, for the person and the agents to talk about the music. See `tags`. |
| `get_history` | The latest changes: who changed what, and when. See `history`. |
| `get_transcription` | Check this connection’s current or last `run` and result separately from readiness and controls for WAV analysis. See `transcription`. |
| `download_transcription` | With explicit consent in conversation, pass the current transcription `download_offer` as `consent` for one background attempt. |
| `transcribe` | Start local background analysis of a project WAV. Keep this connection open and check `get_transcription` later for the new MIDI draft. No score change or audio reply. |
| `get_separation` | Check readiness and this connection’s current or last separation run. See `transcription`. |
| `download_separation` | With explicit consent in conversation, pass the current separation `download_offer` as `consent` for one background attempt. |
| `separate_stems` | Start local separation of a mono or stereo project WAV. Keep this connection open and check `get_separation` for the four WAV paths. |
| `listen_source` | Request a source or stem excerpt by seconds, independently of analysis. Explain possible provider disclosure first. |
| `import_midi` | Preview or import the MIDI or RMIDI file the person named. See “MIDI files”. |
| `export_midi` | When the person asks for a MIDI file. See “MIDI files”. |
| `export_wav` | On request save one WAV in `exports/` under the work’s name. Give song `bars`, instrument or vocal `tracks`, or both. Omit both for the whole mix. A track list includes exactly those tracks even if muted. Otherwise saved mutes apply. See `listening`. |
| `listen` | The common audio output of song `bars`, as WAV audio after the JSON; the person can play the same in the studio. See `listening`. |
| `get_works`, `get_save_points` | List work files or inspect one work’s save points without switching. |
| `create_work`, `open_work`, `save_point`, `copy_work` | Main agent on request only. Create a song, switch works, mark a moment or copy the selected work in full or from a point. See `history`. |

A recorded edit returns its `revision`. An answer to a call that identified you, an error too, may also carry `changes_by_others`; a call refused with `TOO_MANY_CALLS` or not identified carries none and uses none up (see `history`). Keep song changes inside the tools. Never edit `.bandroom/` or `works/`.

**Your role.** `join` returns `role`: every call through these tools is the main agent's (`ai.main`, role `main`), which makes structure, song info, effects and track changes. You must own each track you write with `write_clips`, `patch_midi`, `write_lyrics`, `write_expression`, `set_track` or `delete_track`. A track you only read or copy from can be locked. Tracks made with `create_track` belong to the main agent. Imported tracks start locked (owner `human`). Only the person can lock or unlock tracks in Studio. A locked track refuses your content edits with `NOT_OWNER`. The person can change any track in an unlocked work. With `work_locked` true, both authors must leave the music and track locks intact. Only the person can unlock the work. See `history` for the operations that remain available. `sing` needs the vocal track's ownership; the instrument track it follows is only read. Rebar is a structure edit and can preserve performance ticks on any track, a locked one too.

See `errors` for refusals and next steps.

## Reading the song

| `get_state` with | Returns |
|---|---|
| `detail="summary"` (default) | The song at a glance: `title`, `key`, opening `bpm` and `time_sig`, `bar_count`, `revision`, `sections` in playing order (`section`, its `id`, the song's `start_bar`, `bars`), `seconds`; each track's `instrument` (a vocal track's `kind` instead) and its `owner` if not the main agent; `agents`, `tag_count`, `file` and `work` (the filename and work ID), `project` and `work_locked`. Names are never shortened; `read_more` says where the rest is. |
| `detail="song"` | All song info (see `song_info`), `chords`, `effects`, the `library`, `lyrics` summaries (`track`, fit `state`, optional `guide`, `voice` and `vocoder`), `shared_addresses` (the tracks that can play from what the song's entries set, as written and with no reset followed, see `song_info`; a track's detail has its own entries') and any `not_played`. |
| `detail="track"`, `track` | An instrument track: all that `set_track` sets (`style`, `mix` its mix settings with the instrument's defaults, `own_mix` its own keys, `unsent_mix` the defaults it does not send), where its MIDI goes (`port`, `channel`, and `other_channels` and `shares_channel` when it has any; see `channel`), `owner`, its sections, and `instruments`: each instrument reference it names, its own and its `instrument_changes` (kept ones too), with what is written for it (see `instruments`). A vocal track: `kind`, `owner`, `mix`, `own_mix`, what sings it. |
| `detail="section"`, `section` | That section as written: bars, time signatures, tempo, key, transposition, marker and chords, and each instrument clip as `write_clips` reports it: notes, `range`, `note_lyrics`, `automation`. Clips are summarized only while the section is in the order: for a section set aside, `clips` is empty and `detail="clip"` still reads what is kept, but `write_clips` takes it only once the section is back in the order. |
| `detail="notes"`, `section`, `track` | Compiled notes on the section grid as `[position, pitch, duration, velocity]`. Duration is in ticks. Drum pitches are numbers. This view precedes transposition and clipping at the song end. |
| `detail="performed"`, `bars`, optional `track` or `conductor` | What plays over those song bars (`"9"` or `"9-12"`): where each is written, transitions, time, tempo, key, and what the synthesizer holds. Beside the bars, the `channels` each track sends to. With a track, or `conductor=true` for the song's own track, also what is written there, each item with its target for `patch_midi` (`written`), and the messages from that editing part or the song, in file order, with their sources (`sent`). See `performed`. |
| `detail="clip"`, `section`, `track` | The clip exactly as it was written, with note lyrics, release velocities and automation; its `not_played` part stays, sent back or not. |
| `detail="lyrics"`, `track`, optional `bars` | A vocal track’s words, fit, expression, render and latest request; with `bars`, only what is sung there of them. See `lyrics`. |
| `detail="melody"`, `track` | The notes an instrument track plays, numbered, with their velocities, and the `melody` a fit and an expression are written with. See `lyrics`. |

- **To correct a few notes, points or messages, use `patch_midi`** (see `editing`): it leaves the rest of the clip or list alone.
- **Before rewriting a clip, read it with `detail="clip"`.** A clip rebuilt from `detail="notes"` loses its automation, note lyrics and release velocities.
- Use the editable data from a read, never the entire reply. For `write_clips` send the edited `clip` inside `clips`. A null clip means there is none yet. For `set_structure` identify the row by `name` and give the fields to change. For a whole list, retain unrelated entries. An address names the `section` and the `bar` within it. Song bars count over the work for selections, listening, reads and range edits. See `structure` and `editing`.
- Each `detail` takes only the arguments in its row; others are refused (`BAD_ARGUMENT`). `get_state` shows the song as it is now; an earlier state cannot be read (see `history`).
- Read little: one track and one section at a time.

## Building a song

1. `set_structure`: the sections and the chords. Clips cannot be written before the structure exists.
2. `create_track` for each instrument.
3. `write_clips` for each instrument track with notes or automation. Give `track` and `clips`, a list with one clip per section, one or several sections per call. If any clip is wrong, nothing from that call is written; fix what the error points at and send it again.
4. Check the result's `written`: per section, `notes` (how many), `range` (lowest to highest; drum numbers on a drum track), `note_lyrics` (how many) and `automation` should be what you meant.
5. For a sung part, create a vocal track (`kind` `"vocal"`), write its words with `write_lyrics` and fit them to the melody (see `lyrics`). How it is sung beyond the voice's own way is `write_expression` (see `expression`); a sound for its guide that plays like a voice is there too.

## MIDI files

Use `import_midi(path="references/idea.mid", preview=true)` on the file the person identifies. The `path` can be absolute or relative to this project. Use a regular `.mid`, `.midi` or `.rmi` file. A preview reads a temporary copy without recording a change or installing sounds. It gives the file format and division, bar count, opening tempo, track numbers, programs, note counts and ranges. The first program and any preceding bank bytes on that part are written values. A null bank or bank LSB is unknown. A standalone program uses the channel’s existing bank. Only the performed read establishes what the receiver chose. The `off_grid` fraction measures note starts against sixteenths or the requested grid. Continue from `next` with `first`.

**Before adding parts to an existing arrangement**, check each selected preview part's `port` and `channel` against each existing instrument's `get_state(detail="track", track=...)`. Include its `setup_channels` (an omitted port follows the track) and `other_channels`. Check selected parts against one another too. A matching number on a different port is a different destination. `shares_channel` describes existing sharing only.

Name the matching parts and destinations and explain the effect before writing. On a shared channel the draft's program, controllers and overlapping notes can affect existing voices, even on locked tracks. For example, a piano program on port 1 channel 1 can change later cello notes there. Keep intentional sharing. If sharing could change the requested result, proceed only within the creator's delegation. Omit a conflicting part only if authorized, or pause and ask when unclear. Never silently move a track or change a lock. See `channel`.

Check the receiving sections with `get_state(detail="section", section=...)`. Imports keep the written pitches. A section's `transpose` shifts pitched notes on playback and export, including aligned drafts. Drums keep their pitches. Explain any shift before importing. Check `not_played` for pitches outside MIDI range and compare the performed read with the written notes.

- To import, omit `preview`. Omit `tracks` for the whole file or give preview part numbers. A selection keeps the chosen parts, their shared metadata and the adopted musical maps. It leaves the other parts out, including when you export and open the result again. You can select a metadata-only part by number. One `midi_imported` change keeps the name of the original copy under `imports/` and its `sha256`. The original stays untouched. Each new track is locked to `human`. Read the tracks and add your own parts. Only the person can unlock imported parts in Studio.
- In a new song each sequence starts as one section. Supply `sections` in playing order, for example `[{"name":"Verse","bars":4},{"name":"Bridge","bars":2}]`, to divide it yourself. Keep each independent pattern in its own section. Repeated names in the file do not link clips. An optional `quantize="16n"` moves note starts to the nearest grid line that fits the sequence, keeping duration. Omit `quantize` to preserve timing.
- Over an existing arrangement, the tracks normally start at the beginning, aligned by quarter notes. For an expressly requested recording alignment, see `transcription_origin` in `transcription` instead. If the imported passage is longer, the reply tells you how many bars are needed. An omitted part’s notes do not set that length. For each conflicting map give `tempo`, `meter` or `key` as `"song"` or `"file"`. Keys are compared as written, before section transposition. A file with no key signature leaves the song’s key alone. Choosing the file replaces changes only in the imported span, starting at the first written key for key changes. When the keys agree and you omit `key`, the song keeps its key declarations in that span. If it has none there, the file supplies them. Use `key="song"` to leave the file’s keys out. Later song changes, including one exactly at the file end, stay at their original ticks. The last adopted value carries on until a change. Meter adoption redraws barlines, including on locked tracks. Replacing a raw tempo or key on a locked part needs the person to unlock it first. Check the creator’s intent and the result before continuing.
- Read `midi_file` in the song detail and `file_track` in a track detail. A single file track can have several editing parts and a separate part for shared metadata. The preview’s `file_track` counts from zero in the source. In the work it identifies a group of parts that export together. Group zero belongs to the song’s own track. The numbers can change on import, even for a whole file. Format 2 patterns play in file order with separate clocks and default to 120 BPM and 4/4 when unspecified. They export from zero. Simultaneous tracks can require format 1, including tracks created before importing the file. Read the export warnings.
- An embedded SF2 or DLS bank goes into `resources/` unless identical content is already there. Check `get_sounds` with the path returned in `soundfont`. Written bank numbers stay intact. The receiver loads the bank with its file offset, shown on the pinned resource as `bank_offset`. Use `check_midi` and the performed read to check actual selections. A receiver can ignore a bank or choose another source. A Studio RMIDI download needs the files and a successful standalone verification.

To export only part of the arrangement use `export_midi(tracks=["Piano","Bass"])` with instrument track names. The song timing and shared file metadata accompany the selection. In a format 1 selection or overlay, the tempo map goes on the first track, even when it has a name. Where several tracks set a value at the same tick, the last value in file order applies. Read the warnings for controls on shared channels. You can combine this with `at_revision` using names from that revision.

Edits stay in the work file. Export a separate MIDI file only on request. `export_midi` writes MIDI named for the selected work in `exports/`, or with `at_revision` that revision in `exports/at-NNNNNN/`. Its `revision` is the one the file holds, even when the song changes while it is written. If a file is already there, only the person's Replace in a dialog on their computer replaces it; otherwise the answer is `EXPORT_FAILED`, saying why (see `errors`).

A MIDI file has no place for `key_bend` curves, `synthesizer` settings and the reverb type `spessa1`. The answer's `not_in_file` names each one the song has, such as `synthesizer.gain`, `Lead.system_exclusive.synthesizer.gain` (one an entry places) or `Lead.key_bend`: tell the person that the file plays without them.

For instrument track metadata use `create_track` or `set_track` with `program_name`, `device_name`, `midi_instrument_name` (the instrument's name when omitted) and `file_author` (the agents who wrote its clips when omitted, `""` to send none). Use `set_track` to place `texts` on an instrument track. Each entry has a `text` and its `kind` can also indicate a `lyric`, `marker` or `cue`. An `instrument_changes` entry can give its own `program_name` and `midi_instrument_name`.

### File timing and raw events

A quarter is always 480 score ticks. Fractions such as `1:1:1/2` are exact. For a fractional duration or an entry's `tick`, use a string like `"3/2"`. Tempo and key events include `file_track` and `tick_order` when imported. Edit the mark itself if it overrides the starting value.

Read `get_state(detail="section", section="A")` for short bars. Each entry in `partial_bars` gives a bar number and its length in score ticks at a meter change. A separate `file_stop` pair gives the short last bar of a file or independent pattern. Both are read-only. Extending that sequence completes its short last bar. Meter cuts and other patterns keep their own lengths.

A longer arrangement keeps the original MIDI track ends. To include the new silence when reopening the file, change `track_end` or remove it with `unset=["track_end"]`. Use `set_track` on the part holding the end after the person unlocks it, or `set_song_info` for the song’s track. See Track ends in `channel`.

Use `get_state(detail="performed", track="Piano", bars="1")` and the `written` target with `patch_midi` to edit a single event. For a raw event, the target names `file_events`. Use `set_track` or `set_song_info` to replace that whole list. Keep unrelated entries and their order. Give the section address and optional `tick_order` of each. The start of the bar just after the last can hold closing events.

- `{"section":"A","bar":1,"meta":96,"data":[0,255]}` gives a meta type in 0–127 and raw bytes in 0–255. End of Track uses `track_end`. Keep original text bytes when the encoding is unknown. A nonzero Set Tempo (81) affects playback and export. Use `tempo_map` for tempo edits and `set_structure` for meter changes.
- `packet` is `start` for an F0 packet, `continue` for an F7 continuation or `escape` for standalone F7 data. Give `data` after the length, including any terminating 247. A complete SysEx goes in `system_exclusive` without the framing bytes. The receiver gets only complete supported messages. Check `undelivered` in `check_midi` for incomplete or unsupported packets.
- On a track, use `note_on` or `note_off` with a note number and `velocity` for separate endpoints. A closing `controller` takes a `value`. A `channel_message` takes its numeric `data` as `program_change` (program), `pitchwheel` (signed bend), `aftertouch` (pressure) or `polytouch` (key, pressure). A `port` can route packets and channel events, and a `channel` can route channel events.

## Writing notes

```json write_clips clip
{"section": "A", "kind": "notes", "notes": [
  {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}
]}
```

A clip takes exactly `section`, `kind` (always `"notes"`), `notes`, the automation `controllers`, `bend`, `pressure`, `key_pressure`, `key_bend` and `parameters` (see `automation`), and `unset`, the automation fields to take away whole. Any other field is refused. A clip replaces the track's earlier clip for that section.

| Field | Values |
|---|---|
| `position` | `bar:beat:tick`, counted from 1 at the start of the section. A beat is the note value of the time signature's lower number (a quarter in 4/4, an eighth in 6/8); a quarter note is 480 ticks. The tick can be a fraction such as `1:1:1/2`. Its magnitude must be less than a beat (480 ticks for a quarter note). `5:3:240` is the and of beat 3 in bar 5. |
| `pitch` | A note name with octave, C4 = 60 (`C4`, `F#3`, `Bb5`), or a MIDI number 0–127. On a drum track the number picks the drum. In a kit of a General MIDI soundfont these are General MIDI's (36 kick, 38 snare, 42 closed hi-hat, 46 open hi-hat, 49 crash, 51 ride, 37 rim); any other kit has its own (see `instruments`). |
| `duration` | `1n 2n 4n 8n 16n 32n`, dotted `4n.`, triplet `8t`, or a whole tick count as a number or an exact fraction as a string such as `"3/2"`. |
| `velocity` | 1–127, whole. Default 90. |
| `release_velocity` | Optional, 0–127 (default 64, the neutral release): how the note is let go. |
| `lyric` | Optional: a note lyric, text the MIDI file carries on this note (a lyric event). End it with a space when a word ends there, and with a newline when a line ends there. Words a voice sings are lyrics: see `lyrics`. |
| `channel`, `port` | Optional: the MIDI channel the note goes to, 1–16, and its port when that is another, for a note that is to sound apart from the rest of the track (see Ports and channels in `channel`). Left out, the track's own. |
| `tick_order`, `end_tick_order` | Optional whole numbers, 0 when left out: when the note's start and its end go out among what the track sends at their ticks (see Order at one tick in `channel`). |

**Timing.** A duration such as `4n` sets length independently of the start. To offset an attack, give `position` a tick offset such as `1:1:7`. For finer control over length use ticks such as `444`. A negative tick moves the start back by less than a beat. For example, `2:1:-6` is six ticks before bar 2. See `performance`.

**Whole numbers.** Use integers for velocities, controller values and mix settings. For fractional values check the field rules in `automation`, `channel`, `tempo` and `mix`. Milliseconds to ticks: see `performance`.

## Limits that matter

- **No note before a section starts.** The earliest position is `1:1:0`.
- **A note may run past its section's end** into what follows, written in the clip where it starts. Past the end of the song it is cut when it plays.
- **Same-pitch notes may overlap**, nest or start together on one track; the file keeps each note as written, from its start to its end.
- **A section plays once.** Music that comes again is another section, made with `copy_of`, which you then edit by itself. See `structure`, and `directions` for the vocals to check first.
- **Values last.** A pedal, bend, controller, tempo or key goes on until something else is written, across sections too. See `automation` and `tempo`.
- **Bends stay within the bend range**: ±2 semitones unless the track sets `bend_range` (see `mix`) or an entry gives another where the bend plays (see `channel`).
- **Drum tracks.** Automatic assignment tries channel 10 first. For setup on another channel see Ports and channels in `channel`. A track cannot change between drums and a pitched instrument.
- **Channels.** A new instrument track made with `create_track` takes a free MIDI channel, on a further port when port 1 is full, or the `port` and `channel` you give. Vocals use none. The studio plays every port. Some other players play port 1 alone, or all ports on the same 16 channels: tell the person when `detail="track"` shows a `port` above 1 (see `channel`).

## What the export adds by itself

An instrument track made with `create_track` normally sends its starting instrument, mix, port and names. Imported parts start with `instrument_at_start: false`. Written program changes still play. Enabling the starting instrument on an imported part adds no default mix or automatic drum or pitched part setting. Check `file_track` and `unsent_mix` in track detail, then check `sent.messages` and receiver values in the performed read. See `mix` and `channel`.

## Checking your work

Read back the affected settings, notes and automation. Use `check_midi` on the relevant bars to locate overlaps, silent attacks or changes under held notes. Check `not_checked` for missing evidence. These findings can describe intentional music. Even spacing and equal velocities are valid choices.

For a sound's key and velocity zones, give `get_sounds` a `program` or `search` together with `keys=true`. A zone alone cannot tell you whether the note sounded. Use the performed read to check message order, routing and receiver values, then listen when possible. Report the change and any limits.
