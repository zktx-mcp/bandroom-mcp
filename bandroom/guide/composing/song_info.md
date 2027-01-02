# Song info

`set_song_info` changes the song's title, starting values and MIDI metadata such as copyright, markers and cue points. Give only what should change.

A list is always the whole list, and it replaces what plays; an empty list removes that. What is kept but not played stays (see below). Every entry has an address: `section`, the `bar` counted in it, and optionally `beat` and `tick` (see Addresses in `structure`), so it moves with its section. Entries may come in any order.

```json set_song_info
{"title": "Late Train", "bpm": 90, "key": "D", "time_sig": "4/4"}
```

| Field | Meaning |
|---|---|
| `title` | The song's name. |
| `key` | The key the song starts in, until a section writes another. Use `C`, `G`, `F#`, `Bb`, ... or minor `Am`, `F#m`, `Bbm`, ... |
| `bpm` | The tempo the song starts at, until a section writes another, in quarter notes per minute. |
| `time_sig` | Default for new sections. Use `4/4`, `3/4`, `6/8`, `12/8`, `5/4`, ... (a numerator of 1–255 over 1, 2, 4, 8, 16, 32, 64 or 128). |
| `copyright` | The copyright notice, as text. |
| `sequence_number` | A number 0-65535 that identifies this song among others. |
| `smpte_offset` | Where the song starts on an SMPTE clock (for video): `frame_rate` (24, 25, 29.97 or 30) and `hours`, `minutes`, `seconds`, `frames`, `fractional_frames` (hundredths of a frame), each 0 when left out. |
| `metronome` | What the time signature events say of the click: `clocks_per_click` (MIDI clocks in a click, 24 to a quarter note; 24 when left out) and `notated_32nds_per_quarter` (8), each 0–255. A section or a signature change can say its own (see `structure`). No note and no timing depends on it. |
| `track_end` | Where the file's first track, the song's own (its tempo, signatures, markers and messages), ends: an address, or a section's end (the bar after its last). Left out, it ends with the song. It never changes how long the song plays (see Track ends in `channel`). |
| `markers` | The whole list of markers: an address and `text`. These are separate from section markers. An empty list removes the playing entries in this list. A section with `marker` set to `""` sends no marker of its own, as on MIDI import. |
| `cue_points` | The whole list of cue points (where something happens: a sound effect, a scene), the same shape as `markers`. |
| `texts` | The whole list of text events on the song, the same shape as `markers`. |
| `system_exclusive` | The whole list of what the song sends to the whole synthesizer, each at an address: a reset, effects, tunings and drum kits by name, or bytes (below). An empty list removes them. |
| `sequencer_specific` | The whole list of sequencer-specific meta events: an address and `data`, the bytes after the length (a manufacturer ID first, one byte or three starting with 0; each 0–255), for a program that reads them. An empty list removes them. |
| `file_events` | Raw meta events and file packets. For byte formats and single edits see `tools` and `editing`. |
| `channel_prefixes` | The whole list of MIDI channel prefixes (FF 20): an address and `channel`, 1–16, with a `port` when it is not port 1. The song's texts after one are about that channel, up to the next prefix, for a program that reads them; no sound changes. An empty list removes them. |
| `synthesizer` | Settings of the studio's own synthesizer for the whole song (below). |
| `unset` | Names of `copyright`, `sequence_number`, `smpte_offset`, `metronome`, `synthesizer` or `track_end` to take away, or of a list above to take away whole, what is kept but not played included. |

The heading shows the opening `bpm`, `key` and `time_sig` as they play. The reply and song detail give `starting_values` with the stored values. The stored signature is the default for new sections. Edit section grids, tempo and key changes with `set_structure` (see `structure` and `tempo`).

An instrument track can carry its own `program_name`, `device_name`, `midi_instrument_name`, `file_author`, `texts`, `system_exclusive`, `sequencer_specific` and `channel_prefixes` (see `set_track` in `tools`).

## System exclusive

A system exclusive message talks to the synthesizer itself rather than to one channel. Each entry has an address and one thing it sends: a reset message by name, something the whole synthesizer keeps, or a message's bytes:

```json set_song_info system_exclusive
[{"section": "Intro", "bar": 1, "message": "gs_reset"}, {"section": "Intro", "bar": 1, "key_tuning": {"program": 0, "keys": [{"key": "E4", "cents": -14}]}}, {"section": "A", "bar": 5, "data": [65, 16, 66, 18, 64, 3, 0, 1, 17, 43]}]
```

| Entry | What it sends |
|---|---|
| `message` | A reset message by name (below). |
| `effects` | Effects from there on, as `set_effects` takes them (see `effects`). |
| `master` | The whole song's `volume`, `balance`, `fine_tuning` and `coarse_tuning`. |
| `key_tuning` | The pitch of single keys, wherever a program plays. |
| `user_drum_set` | A drum kit put together key by key from other kits. |
| `synthesizer` | The studio synthesizer's own settings, from there on (see the section on them below). |
| `data` | Any other message, by its bytes. |

`get_guide(block="master")`, `"key_tuning"` and `"user_drum_set"` list the settings and values of each.

### Reset messages

| `message` | What it does |
|---|---|
| `gs_reset` | Roland GS reset: the synthesizer starts from GS's defaults, with GS's sounds and effects. Without any reset the studio's synthesizer plays in GS too; `get_state` with `detail="performed"` shows it (`system`; see `performed`). |
| `gm_on` | General MIDI 1 System On: the synthesizer starts from General MIDI's defaults and plays only what General MIDI has (below). |
| `gm2_on` | General MIDI 2 System On: sound variations are chosen by `bank_lsb` at bank 121 and drum kits at bank 120. NRPNs are ignored, so clips' `parameters` do nothing. |
| `xg_on` | Yamaha XG System On: sound variations are chosen by `bank_lsb`, drum kits by bank 127 (the studio's synthesizer plays a sound found at bank 126, XG's sound effects, as a pitched one), and XG's effects play instead of GS's (see `effects`). |

- A system reset can clear earlier settings. To initialize the song, put the reset first in the song list at bar 1, beat 1, tick 0 of the first section. Bandroom sends the starting instruments, tuning, `gs` and `xg` settings and effects at the beginning. A later reset does not automatically resend them: a `settings` entry of `{}` in a track's own list there sends that track's settings again, an `instrument_changes` entry its instrument (see `channel`), and an `effects` entry sets the effects from there (see `effects`). Check the values after the reset with `detail="performed"`.
- The song's system decides which bank finds a sound. After changing it, read each track's `sound` with `detail="performed"`: a soundfont's own numbers may find another sound there, or none.
- Any other reset goes as `data`, such as GM System Off, `[126, 127, 9, 2]`, after which the studio's synthesizer starts from GS's defaults; another device may go back to settings of its own. It takes back what the four do, bends that hold and the bend range included (see `channel`). Bytes that are one of the four are kept by its name.
- A GS device wants 50 ms after GS Reset or GM System On before the next message (General MIDI 2 gives a device 100 ms after GM2 System On), but the file sends the song's settings right after it, at the same moment. On such a device they may be lost, and the song can sound worse than with none; the studio is not affected. Leave it out unless the file is for a synthesizer that needs one. Open **Studio status** beside **Play** to see the systems the synthesizer reports and where they change.
- After `gm_on` a GS synthesizer ignores bank selects and NRPNs. Instrument variations, sounds from other soundfonts, a second drum track, the song's effects, the tracks' `gs` settings and clips' `parameters` may not be heard as written. The performed read shows the effects, the receiving parts and each part's `sound` and held values.
- `data` is the bytes between F0 and F7, the manufacturer ID first (one byte, or three starting with 0), each 0–127; the file gets them as given, so a Roland message needs its own checksum.
- A message addressing a part (`40 1x ...`) names it by number, so it stays on that part when a track is given another channel. For a track's own part use `gs` or `xg`, which follow the track; for a part that listens to another's channel, see Setting one layer alone in `channel`.
- An entry goes to port 1, or to the `port` it gives (`"port": 2`): a second device of a larger setup needs its reset, effects and `master` there. In the file the entry stands behind an event that names its port. The studio's synthesizer is one for all ports, so there `message`, `effects`, `master`, `key_tuning`, `user_drum_set` and `synthesizer` act on the whole song whichever port they go to, and only the parts a `data` message addresses are those of its port (see Ports and channels in `channel`).
- An instrument track's own list takes `message`, `data`, `settings` and, on a drum track, `drum_keys` (see `channel`). Within each instrument track, `message` and `data` at a place go out in list order before its channel messages, `drum_keys` right after a change of instrument there, because a new kit sets its keys anew, and `settings` after both, except the drum part they choose: it goes out before the instrument. A `tick_order` changes that (see Order at one tick in `channel`). At the opening, the conductor track puts the song’s entries before the effects `set_effects` chose. Each instrument track puts its own `message` and `data` before its instrument, mix, `gs` and `xg` settings. Check the combined result if different tracks send messages at the same tick.
- What has a name here or in `mix`, `effects` and `channel` is better written by name: it is checked, and it can be read back. Write `data` for anything else.

### Master settings

```json set_song_info system_exclusive
[{"section": "Intro", "bar": 1, "master": {"fine_tuning": -32, "coarse_tuning": 0}}, {"section": "Outro", "bar": 5, "master": {"volume": 12000}}]
```

`volume` is 0–16383 (the start), `balance` −8192 to 8191 (0 center), `fine_tuning` −100 to 100 cents and `coarse_tuning` −64 to 63 semitones. Tuning leaves drums alone, and none of them reaches sung lines or what those send into the effects. A value stays until the next entry or a reset.

### Key tuning

`key_tuning` retunes single keys of one `program` (0–127, as a sound's `program` reads): each of `keys` has a `key` (a pitch name or number) and `cents` from that key's own pitch. It reaches every track that plays that program number, whatever its bank or soundfont, drum kits included. A key you do not name keeps its pitch. The pitch given takes the place of the one a track's `coarse_tuning` or `key_shift` moves the key to: `cents` 0 gives such a key its own pitch, not the shifted one, and only a reset takes the tuning away. Two cases still move it by `coarse_tuning`: melodic tracks while the song's `synthesizer` has `pitch_based_key_shift` on, and a drum track's own in XG. To tune the same note name in every octave of one track, use `gs` `scale_tuning` or a `settings` entry's `octave_tuning` (see `channel`).

### A drum kit of your own

`user_drum_set` fills GS user drum set 1 or 2, key by key, with sounds of other kits:

```json set_song_info system_exclusive
[{"section": "Intro", "bar": 1, "user_drum_set": {"set": 1, "keys": [{"key": 38, "source_program": 25, "source_key": 40, "pitch": -2}, {"key": 42, "source_program": 0, "source_key": 42, "level": 90}]}}]
```

- A drum track plays set 1 with the instrument `{"program": 64, "drums": true}` and set 2 with program 65. A soundfont of the song that has a kit of its own at that number plays that kit instead, and an instrument with a `bank_lsb` of 1 (the SC-55's map) finds no user set. Nor does any track in XG or GM2, though the entry is taken there. `sound` in `detail="performed"` tells which it is.
- `source_program`, `source_key` and `source_map` say by number which kit's which key sounds: the numbers alone, never a soundfont. The synthesizer looks for them in the soundfonts the song's tracks play from, the default one first, and decides as the key is struck. When it finds no such kit, it uses the kit it falls back to.
- The other settings (`pitch` in steps of half a semitone, of a whole one when `source_map` is 1, `level`, `pan`, `to_reverb`, `to_chorus`, `to_delay`, `assign_group`, `note_off`, `note_on`) are of that key in the set.
- A track hears a set as it was when its instrument was last selected. For an entry after the start, give the track an `instrument_changes` entry at or after it with the same instrument.
- `get_state` with `detail="performed"` gives `user_drum_keys`: for each key the song struck, the sound it really came from. The written numbers do not tell you that, so read it there before you say which kit a key plays.

`shared_addresses`, in the answers and in the song and track reads, names the tracks that can play from what an entry sets, as the song is written: every track with an instrument at a retuned program or a user drum set, or on that drum map or setup. GS and XG share those maps, and a drum track that chooses none has one too (see Drum parts in `channel`). It does not follow messages given as `data`, nor any reset, the four named ones included: a reset takes the parts off the instruments, maps and setups the tracks chose, and an entry after it can then reach a track that is not named. What each part really plays from at a bar, after a reset too, is in `detail="performed"`: its `sound` and `drumMap`.

### General MIDI 2 effect messages

The song's effects go out as GS or XG messages, which a General MIDI 2 device need not follow. For such a device send its own messages as `data`, one parameter each: `[127, 127, 4, 5, 1, 1, 1, 1, slot, parameter, value]`.

| Slot | Parameter |
|---|---|
| 1, reverb | 0 type, 1 time |
| 2, chorus | 0 type, 1 rate, 2 depth, 3 feedback, 4 send to reverb |

Reverb type 4 with a time of 70, and chorus type 2:

```json set_song_info system_exclusive
[{"section": "Intro", "bar": 1, "message": "gm2_on"}, {"section": "Intro", "bar": 1, "data": [127, 127, 4, 5, 1, 1, 1, 1, 1, 0, 4]}, {"section": "Intro", "bar": 1, "data": [127, 127, 4, 5, 1, 1, 1, 1, 1, 1, 70]}, {"section": "Intro", "bar": 1, "data": [127, 127, 4, 5, 1, 1, 1, 1, 2, 0, 2]}]
```

- General MIDI 2 has reverb types 0–4 and 8 and chorus types 0–5. Keep to those for a device: only the studio's synthesizer takes more (reverb 5–7 and chorus 6 and 7, the GS types `mix` lists, counted from 0; reverb 8 is its `plate`).
- General MIDI 2 has them sent as playback starts or in a break of the music, not under notes that sound.
- The studio's synthesizer sets its GS `reverb` and `chorus` with them. A device can hear a value differently, so go by its own manual for the file.
- A type brings values of its own for the other settings, so send it before them. The next `set_effects` value, `effects` entry or type replaces what these set, and a reset clears it.
- The studio's synthesizer takes them in General MIDI 1 too, where it ignores GS and XG messages; another device may not.
- What `set_effects` sets goes out after the song's entries at the opening. Leave `reverb` and `chorus` unset there when you send these.

## The studio synthesizer's own settings

`synthesizer` sets what no MIDI message carries, for the whole song here and for one track with `set_track` (see `channel`):

```json set_song_info synthesizer
{"gain": 0.8, "interpolation": "sinc32", "reverb_gain": 1.3}
```

- Levels: `gain` and `pan` of all instrument tracks together, and `reverb_gain`, `chorus_gain`, `delay_gain` and `variation_gain` of what the tracks send into each effect. What the GS insertion effect sends on (its own `to_reverb`, `to_chorus`, `to_delay`) is not scaled, so a reverb gain of 0 does not silence that; set the reverb's own `level` for all of it (see `effects`). `effects: false` stops every effect. What vocal tracks send into the effects goes by the four send gains and by `effects` as well. `gain` and `pan` move neither a vocal track's sung line nor what it sends: when `gain` moves the band, set the vocal track's own `mix` `volume` to match, which its sends follow (see `mix`).
- Pitch: `key_shift` (semitones) and `fine_tuning` (cents), both without drums; `pitch_based_key_shift` makes `coarse_tuning` (a track's and `master`'s) bend each sample instead of choosing another key's, and leaves `key_shift` as it is.
- Playing: `retrigger` (a key struck again ends its earlier note), `interpolation` (how smoothly samples are read), `custom_vibrato` (the vibrato NRPNs play the synthesizer's own vibrato).
- `get_guide(block="synthesizer")` lists the values each takes, where it starts and what it does, the numbers of `custom_vibrato` too.
- They hold from the start of the song. To change one on the way, place it in `system_exclusive`: `{"section": "B", "bar": 5, "synthesizer": {"reverb_gain": 0.5}}`, with a value for each it gives, holds from bar 5 of B until another entry changes it. No reset changes them. An entry gives only what changes, so to go back give the value from before.
- A change of `key_shift` or `pitch_based_key_shift` on the way ends every note that sounds, so place it where notes have ended.
- The studio, `listen` and `export_wav` play them. No MIDI or RMIDI file carries them, so `export_midi` lists them in `not_in_file`. Where the file matters, choose what MIDI has: `master` or the track volumes for the level, `coarse_tuning` for a track's key.
- `get_state` with `detail="performed"` shows them as the synthesizer holds them: in `synthesizer_settings`, or among the bars when an entry changes them.

## How positions follow the time signature

- The time signature gives the number of beats in a full bar and the note value of each beat. A full bar of `6/8` has six eighth-note beats of 240 ticks. An imported bar can end early, even partway through a beat. Check `partial_bars` and `file_stop` in section detail (see `tools`).
- Positions in a clip (`bar:beat:tick`) count bars from the start of the section, each bar in its own time signature. In a section whose second bar is `3/4`, `2:3:0` is that bar's last beat and `2:4:0` is refused.
- Chord beats (`Dm7:2 G7:1`) add up to the beats of their own bar.
- Tempo and key marks and the entries of song and track lists count bars, beats and ticks the same way, on their section's bars. They keep their address through ordinary structure edits.

## What is kept but not played

Playing fewer bars of a section, or leaving a section out of the order, keeps what is written there. It plays again when the song has its place again. See `structure` for the rules after rebar. A section left out of the order keeps its grid, clips, chords, marks, tags and what the song and its tracks place in it. Notes that start in the song and ring past its end stop there in playback, with their written lengths intact.

A whole write of a song or track list replaces its entries that play and keeps those that do not, where they are, even one a rebar left silent at an address the song has (`kept_silent`, see `structure`). You can send those entries back as read. `unset` clears a whole list. Charts, tempo and key marks and signature changes keep what is beyond the bars their section plays, and clip replacement keeps notes and curve points at positions that no longer play. A clip unsets only its automation fields, so edit kept notes once their section plays their place again.

`get_state` counts items kept but not played in `not_played_count`. Song and instrument track detail list `not_played` when applicable. Clip detail gives it alongside the whole written clip. Every write, a tag or memo write included, answers what it leaves kept: a structure edit all of it, any other write what it newly keeps and what is kept in the lists or clips it wrote. Check `returned` for items reported as playable again. Longer lists may be summarized by `count`, the song's own `song` count, `by_track` (a count per track name) and `read_more`. When two lines' labels read alike but belong to different tracks or to the song, each label ends with whose it is, before the colon: `Keys@Bridge@A (track Keys): notes[0]`, or `(song)`. Check `get_tags` for surviving ranges and the reasons given in `missing` when any bars are absent.

A signature edit that would remove a beat or tick used by authored material returns `TIME_SIG_RESOLUTION_REQUIRED`. Read `structure` for the available resolutions.
