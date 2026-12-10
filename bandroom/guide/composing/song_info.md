# Song info

`set_song_info` changes the song's title, its key and time signature at bar 1, where in the song the time signature or the key changes, and the song's other information carried in the MIDI file: copyright, markers, cue points and the like. Give only what should change.

A list is always the whole list, and it replaces what is on the song's bars; an empty list removes them. What is kept but not played stays (see below).

```json set_song_info
{"time_sig": "4/4", "time_sig_changes": [{"bar": 9, "time_sig": "3/4"}, {"bar": 13, "time_sig": "4/4"}],
 "key_changes": [{"bar": 17, "key": "D"}]}
```

| Field | Meaning |
|---|---|
| `title` | The song's name. |
| `key` | The key at bar 1: `C`, `G`, `F#`, `Bb`, ... or minor `Am`, `F#m`, `Bbm`, ... |
| `time_sig` | The time signature at bar 1: `4/4`, `3/4`, `6/8`, `12/8`, `5/4`, ... (a numerator of 1–255 over 1, 2, 4, 8, 16, 32, 64 or 128). |
| `time_sig_changes` | The whole list of time signature changes: `bar` (counted over the whole song, from 2) and `time_sig`. Each holds until the next one. An empty list removes them. |
| `key_changes` | The whole list of key changes: `bar` and `key`. An empty list removes them. |
| `copyright` | The copyright notice, as text. |
| `sequence_number` | A number 0-65535 that identifies this song among others. |
| `smpte_offset` | Where the song starts on an SMPTE clock (for video): `frame_rate` (24, 25, 29.97 or 30) and `hours`, `minutes`, `seconds`, `frames`, `fractional_frames` (hundredths of a frame), each 0 when left out. |
| `markers` | The whole list of markers: `bar` (over the whole song), `beat` and `tick` (optional) and `text`, in time order. Each section's name is already a marker; these are added. An empty list removes them. |
| `cue_points` | The whole list of cue points (where something happens: a sound effect, a scene), the same shape as `markers`. |
| `texts` | The whole list of text events on the song, the same shape as `markers`. |
| `system_exclusive` | The whole list of system exclusive messages, each at a position, with a `message` by name or its `data` (below). An empty list removes them. |
| `sequencer_specific` | The whole list of sequencer-specific meta events: a position and `data`, the bytes after the length (a manufacturer ID first, one byte or three starting with 0; each 0–255), for a program that reads them. An empty list removes them. |
| `unset` | Names of `copyright`, `sequence_number` or `smpte_offset` to take away, or of a list above to take away whole, what is kept but not played included. |

The result shows `title`, `key`, `time_sig`, `time_sig_changes`, `key_changes`, `bar_count`, the length in `seconds`, and the other fields that are set. `get_state` with `detail="song"` shows the same.

A track carries its own `program_name`, `device_name`, `texts`, `system_exclusive` and `sequencer_specific`: see `set_track` in `tools`.

## System exclusive

A system exclusive message talks to the synthesizer itself rather than to one channel. Send a reset message by name, or give a message's bytes:

```json set_song_info system_exclusive
[{"bar": 1, "message": "gs_reset"}, {"bar": 9, "data": [65, 16, 66, 18, 64, 3, 0, 1, 17, 43]}]
```

| `message` | What it does |
|---|---|
| `gs_reset` | Roland GS reset: the synthesizer starts from GS's defaults, with GS's sounds and effects. The studio plays this way without one. |
| `gm_on` | General MIDI 1 System On: the synthesizer starts from General MIDI's defaults and plays only what General MIDI has (below). |

- A reset message sets the whole synthesizer to a format's basic settings, undoing everything sent before it: Bandroom sends the instruments, tuning, `gs` settings and effects once, at the start. Put one first in the song's list at bar 1 (no beat or tick), where it goes out before all of them; one anywhere else, or on a track, undoes them for the rest of the song. A song should hold only one.
- Others go as `data`: General MIDI 2 System On, GM System Off, Yamaha XG System On. What a synthesizer then makes of Bandroom's GS messages and bank selects is up to it; this guide describes only the two above. The studio's synthesizer resets to General MIDI 2 or XG on those, and to GS on GM System Off. Bytes that are one of the two are kept by its name.
- A GS device wants 50 ms after GS Reset or GM System On before the next message (General MIDI 2 gives a device 100 ms after GM2 System On), but the file sends the song's settings right after it, at the same moment. On such a device they may be lost, and the song can sound worse than with none; the studio is not affected. Leave it out unless the file is for a synthesizer that needs one. The studio shows beside the revision which systems the song resets to.
- After `gm_on` a GS synthesizer ignores bank selects and NRPNs, and the studio's also ignores GS messages: instrument variations, sounds from other soundfonts, a second drum track, the song's effects, the tracks' `gs` settings and clips' `parameters` may not be heard as written.
- `data` is the bytes between F0 and F7, the manufacturer ID first (one byte, or three starting with 0), each 0–127; the file gets them as given, so a Roland message needs its own checksum.
- Bandroom picks each track's channel when it writes the file, and it can change as tracks come and go, so a message that addresses a part (`40 1x ...`) cannot be aimed at a track. For a track's own part use `gs` (see `channel`).
- A track takes the same entries as the song. At a position they go out in list order, before the channel messages there; a track's go out after the song's. At bar 1 the song's go out before Bandroom's own effect messages, and a track's before its instrument, mix and `gs` settings; those win where they set the same thing.
- The song's effects and a track's `gs` settings are already GS messages (see `mix` and `channel`); write `data` for anything else.

## How positions follow the time signature

- A bar has as many beats as its time signature says, and a beat is the time signature's lower number: in `6/8` a bar has six eighth-note beats of 240 ticks.
- Positions in a clip (`bar:beat:tick`) count bars from the start of the section, each bar in its own time signature. In a section whose second bar is `3/4`, `2:3:0` is that bar's last beat and `2:4:0` is refused.
- Chord beats (`Dm7:2 G7:1`) add up to the beats of their own bar. Tempo changes (`set_tempo`) take a `beat` within their bar.
- The changes stay on their bars when sections are added, removed or resized, as tempo changes do. Move them with `set_song_info`.

## Shortening deletes nothing

A shorter song or section, a section left out of `sections`, or a time signature with fewer beats deletes nothing. What it has no place for is kept but not played:

- anything placed on bars or beats the song no longer has: a change, marker, text or message here, a track's instrument change, mode message, text or message, a tempo change;
- notes and automation points of a clip on bars or beats its section no longer has, and chords on such bars or beats;
- the clips and chords of a section left out of the song, and the tags on it (they show as `missing`).

It plays again when the song reaches that place again, or when a section left out is given again under its name: that is the same section, with its clips, chords and tags. A note that would ring past the end of the song is cut there when it plays; the clip keeps its length. A point or tempo change that is not played is left out of its curve or the tempo: the ones played move from one to the next as written, skipping it, and after the last one played its value holds (a curve's until its section ends). Look at the curves and ramps of the bars and beats a change cuts.

The results of `set_structure`, `set_song_info`, `set_tempo` and `set_track` list what is kept in `not_played`, as `markers[1] at bar 9`, `Lead.mode_messages[0] at bar 5`, `tempo_map[2] at bar 9`, `chords.A: bars 5-8`, `Piano@A: notes[4-9], bend.points[2]`, `Piano@B: all (section B is out of the song)` or `tag bridge`. That of `set_structure` lists in `returned` what plays again, under the names it has now, and the tags found again (`tag bridge`). The `get_state` summary counts what is kept (`not_played_count`); `detail="song"` or `detail="track"` lists it, and `detail="clip"` shows a clip whole with its `not_played` part, a clip of a section left out too.

What you write replaces only what the song plays, as the call leaves it (a call that also changes the time signature brings back, or puts out of reach, the beats it adds or takes); what is kept stays, because you cannot write a position the song does not have. What you send back as you read it, kept entries included, is taken as it is:

- a whole list here or in `set_track`, or a whole `tempo_map`; `unset` takes a list here or in `set_track` away whole, what it keeps included;
- `chords` for a section: bars past its end stay; a bar you write keeps after its chords those on beats it has lost, on their beats. Its chords fill the bar (`N.C.`, no chord, then fills the gap; a bar written empty becomes `N.C.`), or, giving their beats, reach the first kept one, as read;
- a clip in `write_clips`: notes and points kept in it stay, sent back or left out; a new one at a place the section does not have is refused (`BAD_POSITION`, `COMPILE_ERROR`).

To remove kept tempo changes, chords, notes or points, give the song that place again, then write without them.

## Repeated sections

A section that plays more than once shares one clip, so it must have the same time signatures at every occurrence. A change that would give one occurrence a different time signature is refused (`TIME_SIG_CONFLICT`), a structure change too, when an occurrence moves onto bars with another time signature (time signature changes stay on their bars): give that occurrence its own name first, with `copy_of` in `set_structure` (see `tools`).

## What is refused

- `TIME_SIG_CONFLICT`: a repeated section would differ, after a time signature or structure change.
- `BAD_TIME_SIG`, `BAD_KEY`: a change is not `{bar, time_sig}` or `{bar, key}`; its bar is 1, past the end or out of order; an unknown key; a time signature outside what `time_sig` above takes.
- `BAD_META`: copyright, names or texts that are not text; a sequence number outside 0-65535; an SMPTE value out of range; no sequencer-specific bytes or bytes outside 0–255; markers, cue points, texts or sequencer-specific events out of time order or at a bar or beat the song does not have.
- `BAD_SYSTEM_EXCLUSIVE`: an entry without exactly one of `message` and `data`, an unknown `message`, no bytes or bytes outside 0–127.
- `NO_CHANGE`: everything given is already so.

## In the MIDI file

The conductor track carries a time signature event wherever the time signature changes and a key signature event at each key change. The key is information for people and notation programs; it does not change any note.

At its start it carries the sequence number, the title, the copyright and the SMPTE offset, in that order; then the markers, cue points, texts, sequencer-specific events and system exclusive messages at their positions. Anything placed on bars whose position is no longer in the song (the song got shorter, or its bar fewer beats) is kept and sent again when the position comes back.
