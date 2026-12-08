# Using the Bandroom tools

Read `words` first if a term here is new to you.

## The tools

| Tool | Use |
|---|---|
| `join` | Call first. Tells you your agent id, your role and a short summary of the song. |
| `get_state` | Read the song: the whole song in brief, one section, or one track's clip in a section (see "Reading the song"). |
| `get_selection` | The tracks and bars the person selected in the studio. Call it when they say "this part" or "here". |
| `get_guide` | This guide. |
| `set_structure` | Set the song's structure: sections with bar counts and the chords of each section. Replaces the whole structure each time. |
| `set_song_info` | Change the title, key and time signature, and where the time signature or key changes. See `song_info`. |
| `set_tempo` | Set the tempo changes: instant or gradual. See `tempo`. |
| `set_effects` | Choose the reverb and chorus the whole song uses. See `mix`. |
| `create_track` | Add a track with an instrument, and optionally its mix. |
| `set_track` | Change a track's instrument, style, mix settings or pitch-bend range. The notes stay. |
| `write_clips` | Write notes and automation: one clip per section on one track. |
| `get_history` | The latest changes: who changed what, and whether each is still part of the song. |
| `revert` | Undo the last change, or put the song back as it was after an earlier one. See `history`. |
| `export_midi` | Write the song as it was after an earlier change (`at_revision`) to a file. The latest song is always in `common.mid` already. |

Every change is recorded in order; each result carries its `revision`. Never edit the files in `.bandroom/`.

**Your role.** `join` returns `role`. Only `main` can change the song. With the `player` role you can read, and tell the person what you would change. Every track is owned by the main agent.

**Errors** are `{code, message, where, hint}`: `where` points at the clip, note or field. Read `errors` for the ones you are likely to meet.

## Reading the song

| `get_state` with | Returns |
|---|---|
| `detail="summary"` (default) | `form` and `sections` (name, bars, the bar each starts at), `chords` per section, starting `bpm`, `tempo_map`, length in `seconds`, `effects`, and each track's instrument, `style`, `mix`, `bend_range` and the sections it plays. |
| `detail="section"`, `section` | That section's chords and, per track, how many notes and which `automation` its clip has. |
| `detail="notes"`, `section`, `track` | The notes as `[position, pitch, duration, velocity]` (duration in ticks), for checking. At most 400; `truncated` says if there were more. On a drum track the pitch is the drum number. |
| `detail="clip"`, `section`, `track` | The clip exactly as it was written, with lyrics, release velocities and automation. |

- **Before changing a clip, read it with `detail="clip"`.** Change that and send all of it back. A clip rebuilt from `detail="notes"` loses its automation, lyrics and release velocities.
- To send the structure again, take `sections` and `chords` from the summary as they are (`start_bar` is ignored), not from `form`.
- `section` and `track` go with a `detail`; with the summary they are refused. `get_state` shows the song as it is now; an earlier state cannot be read (see `history`).
- Read little: one track and one section at a time.

## Building a song

1. `set_structure`: the sections and the chords. Clips cannot be written before the structure exists.
2. `create_track` for each instrument.
3. `write_clips` for each track: `track` and `clips`, a list with one clip per section, one or several sections per call. If any clip in a call is wrong, nothing from that call is written; fix what the error points at and send the call again.
4. Check the result's `written`: per section, `notes` (how many), `range` (lowest to highest; drum numbers on a drum track), `lyrics` (how many) and `automation` should be what you meant.

`common.mid` in the project folder is rewritten after every change. If the song cannot be exported (more than 15 pitched tracks that play), the change is still recorded and the result carries an `export_warning`.

## History

`revert()` undoes the last change in effect, yours or the person's; `revert(to_revision=N)` puts the whole song as it was after revision N. A revert can itself be undone. Read `history` first.

## Structure: sections and chords

```json
{"sections": [{"name": "Intro", "bars": 4}, {"name": "A", "bars": 8}, {"name": "A", "bars": 8}],
 "chords": {"Intro": "C | Am | F | G", "A": "C | Am | F G | C | F | Dm7:3 G7:1 | C | C"}}
```

- **Names**: letters, digits and underscore, starting with a letter (`Verse1`, `Pre_Chorus`). **Bars**: 1–256.
- A name used twice is the same section: its clips and chords are shared, and it must have the same length each time.
- **Chords** are one text per section name. `|` separates bars (one at the very start or end is ignored). Several chords in a bar share it evenly; `Dm7:3 G7:1` gives each chord its beats: then give them for every chord in that bar, adding up to the bar. A number after `:` is read as beats, so write `G7`, not `G:7`. Chords may cover fewer bars than the section has, not more (`BAD_CHORDS`). The chord names themselves are not checked; they are read by you, the person and the automatic piano pedal (see "What the export adds").
- **`sections` is always the whole list.** `chords`, when you pass it, replaces all chords: a section missing from it loses its chords. Leave `chords` out to keep it (a section made shorter keeps its first bars). `tempo_map` likewise: left out, the tempo changes are kept.
- **Tempo changes stay on their bars.** They do not move with the music when sections are added, removed or resized: an ending ritardando stays where the old ending was. The result then carries a `tempo_warning`; move them with `set_tempo`, or pass `tempo_map` in the same call. If a kept change no longer fits a shorter song, the call is refused (`BAD_TEMPO`) until you pass `tempo_map`.
- The song's title, key and time signature, and changes of time signature or key at a bar, are set with `set_song_info` (see `song_info`).

**Changing one repeat only.** Give that occurrence a new name that starts as a copy:

```json
{"sections": [{"name": "Intro", "bars": 4}, {"name": "A", "bars": 8}, {"name": "A2", "bars": 8, "copy_of": "A"}]}
```

`copy_of` names a section the song has now. The new section starts with every track's clip and the chords of the old one; then rewrite only what should differ. Without `copy_of` a new section is empty on every track. To rename a section, add the new name with `copy_of` and leave the old name out. `copy_of` is for the call that creates the section: when you send the list again later, leave it out.

**Removing a section.** A section whose clips still hold notes or automation cannot leave the song. Empty them first (`write_clips` with `"notes": []` and no automation on each track that plays it), or rename it as above. A section cannot be made shorter than where its notes start, nor leave a running note past the song's end. There is no tool to delete or rename a track; leave an unwanted track's clips empty.

## Writing notes

```json
{"section": "A", "kind": "notes", "notes": [
  {"position": "1:1:0", "pitch": "C4", "duration": "4n", "velocity": 90}
]}
```

A clip takes exactly `section`, `kind` (always `"notes"`), `notes`, and the automation `controllers`, `bend` and `pressure` (see `automation`). Any other field is refused. A clip replaces the track's earlier clip for that section.

| Field | Values |
|---|---|
| `position` | `bar:beat:tick`, counted from 1 at the start of the section. A beat is the note value of the time signature's lower number (a quarter in 4/4, an eighth in 6/8); a quarter note is 480 ticks. The tick is from 0 to one tick short of a beat (0–479 when the beat is a quarter note); `5:3:240` is the and of beat 3 in bar 5. |
| `pitch` | A note name with octave, C4 = 60 (`C4`, `F#3`, `Bb5`), or a MIDI number 0–127. On a drum track use General MIDI drum numbers (36 kick, 38 snare, 42 closed hi-hat, 46 open hi-hat, 49 crash, 51 ride, 37 rim). |
| `duration` | `1n 2n 4n 8n 16n 32n`, dotted `4n.`, triplet `8t`, or a whole number of ticks (a number, not text). |
| `velocity` | 1–127, whole. Default 90. |
| `release_velocity` | Optional, 0–127 (default 0): how the note is let go. |
| `lyric` | Optional: the syllable sung on the note, at most 32 characters. End it with a space when a word ends there, and with a newline when a line ends there. |

**Use ticks for a played feel.** Note names like `4n` and tick 0 put every note on the grid. Give `position` with a tick offset (`1:1:7`) and `duration` in ticks (`444`). A negative tick, down to one tick short of a beat back (−479), places a note just before a beat without arithmetic: `2:1:-6` is six ticks before bar 2. See `performance`.

**Whole numbers.** Ticks, velocities, controller values and mix settings are whole numbers; round them. Only `bend` values and `bpm` take decimals.

Milliseconds to ticks: `ticks = ms × bpm × 480 / 60000`. At 120 BPM one tick is about 1 ms.

## Limits that matter

- **No note before a section starts.** The earliest position is `1:1:0`. A note meant to land slightly early on a section's first beat starts at `1:1:0`.
- **A note may run past its section's end** into what follows, written in the clip where it starts. It must end by the end of the song wherever that section plays. Controllers reset at the next section's start (see `automation`), also under a note still ringing from this section, even where the next section has no clip on the track.
- **Same-pitch notes may overlap** on one track when they end in the order they start (otherwise `NESTED_NOTES`); the file keeps them all.
- **Repeats are identical.** A section that plays twice plays the same clip, timing and dynamics included. To vary one, use `copy_of` (above).
- **Tempo belongs to the song, not to a clip** (see `tempo`). A repeated section can play at a different tempo each time.
- **Bends stay within the track's bend range**: ±2 semitones unless the track sets `bend_range` (see `mix`).
- **One drum track.** All drum tracks share one MIDI channel, so a second one's mix and automation collide with the first's. A track cannot change between drums and a pitched instrument.
- **15 pitched tracks** at most can play in the MIDI file, plus the drums. When a song has more, the tracks that play nothing (no notes, no automation) are left out of the file; if more than 15 still play, the export fails with `TOO_MANY_TRACKS` until one is emptied or parts are combined.

## What the export adds by itself

You do not write these; the MIDI file and the studio's playback get them.

- **A starting mix per instrument**: volume, pan and reverb send (CC7, CC10, CC91) for every mix setting the track does not set itself (see `mix`).
- **Sustain pedal (CC64) on acoustic and electric pianos**: lifted and pressed again at the start of every bar and at every chord change inside a bar. Write the chords, or the pedal blurs chords that change mid-bar. A clip with its own `sustain` curve gets no automatic pedal (see `automation`).
- **Program changes and channels**: drums on channel 10, other tracks on their own channels.

These are ordinary MIDI data; the person can change or delete them in a DAW.

## The person's selection

The person can drag over tracks and bars in the studio and then say "make this part …". `get_selection` returns what they selected; `directions` explains its fields and how to carry out what they ask.

## Checking your work

After writing, read back with `get_state` and check:

- same-pitch notes overlap only where meant (many synths cut the later one at the first one's end);
- notes are not all on tick 0 and not all the same velocity;
- nothing is outside the instrument's sensible range;
- the clip's `automation` lists the curves you meant.

Then ask the person to listen in the studio.
