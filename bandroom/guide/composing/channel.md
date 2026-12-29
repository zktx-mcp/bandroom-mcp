# Channel settings: tuning, GS and XG part settings, drum parts, single messages, order and track ends

Only instrument tracks use MIDI channels. Vocal tracks do not count toward the channel limit (see `tools`). Besides the instrument, mix and bend range (see `mix`), an instrument track can set channel tuning, GS and XG part settings, what the studio's synthesizer alone has, channel mode messages, single channel messages and where its MIDI track ends. All are `set_track` settings, and all but the lists of placed messages can also be given to `create_track`. Every placed entry has an address: `section`, the `bar` counted in it, optional `beat` and `tick` (see Addresses in `structure`).

## Tuning

```json set_track
{"track": "Pad2", "fine_tuning": 7, "coarse_tuning": -12, "modulation_depth_range": 0.5}
```

| Setting | Values | Meaning |
|---|---|---|
| `fine_tuning` | −100 to 100 cents, decimals allowed | Tunes the track a little sharp or flat. A copy of a part tuned 5–10 cents away from the original sounds wider and thicker. |
| `coarse_tuning` | −64 to 63 semitones, whole | Plays every note that many semitones higher or lower: −12 is an octave down. The notes you write stay as they are. |
| `modulation_depth_range` | 0 to 127.9921875 semitones, decimals allowed | The vibrato depth asked for when `modulation` is at 127: 0.5 asks for a quarter tone up and down. How far the pitch moves depends on the synthesizer and sound. The performed read shows it in cents, as `modulationDepth` (see `performed`). |

- A setting you never set is not sent, and the synthesizer uses its own (in tune, and its own vibrato depth). `unset: ["fine_tuning"]` (or the others) takes a setting away again.
- `get_state` with `detail="track"` shows them.
- In the MIDI file, explicit settings are sent at the start of the track as registered parameters. Fine tuning uses RPN 1, coarse tuning RPN 2 and modulation depth range RPN 5. The export sends bend range (RPN 0) when it differs from 2 semitones. Fine tuning uses 14 bits, so 100 cents comes out just under 100.
- Check the performed values after a system reset. Bandroom does not resend these settings after a reset.
- They hold from the start until a `settings` entry of the track or a reset changes them (see Settings from a bar on below). A `bend` curve glides, a `modulation` curve moves the vibrato within the `modulation_depth_range`, `transpose` moves a whole section (see `structure`), and a `master` entry tunes every track but drums (see `song_info`).
- Drum channels commonly ignore channel tuning. To tune one drum, use the drum pitch NRPNs (`[24, n]`, `[25, n]`; see `automation`).

## Settings from a bar on

A `settings` entry in the track's `system_exclusive` changes settings at a place in the song. It sends what it gives and nothing else:

```json set_track system_exclusive
[{"section": "A", "bar": 5, "settings": {"fine_tuning": -14, "gs": {"scale_tuning": [0, 0, 0, 0, -14, 0, 0, 0, 0, 0, 0, -12]}}}, {"section": "B", "bar": 1, "settings": {"fine_tuning": 0}}]
```

- It takes `bend_range`, `fine_tuning`, `coarse_tuning`, `modulation_depth_range`, `gs`, `xg` and `synthesizer`, with values as `set_track` takes them, and `octave_tuning`, which only an entry takes.
- `{}` sends the track's own settings again: what the track itself sets of tuning, `bend_range`, `gs`, `xg` and `synthesizer`. Of what entries before it set and the track does not, it takes back four things, each only while it still holds: `bend_range` to 2, `octave_tuning` to 0, the `synthesizer` settings to their defaults, and a part `pan` to the mix. A pan a curve has set since then stays, and so does a `gs` `scale_tuning` given after the `octave_tuning`. The mix's pan goes out on the track's channel, as the whole mix does, so it does not reach the track's part while `data` has that part listen to another channel or none: end a part `pan` there by a number, for example `{"gs": {"pan": 64}}`.
- Anything else an earlier entry set stays until something else sets it, as `scale_tuning` does in B above: give its value to take it back (all 0), or `{}` where the track has one of its own.
- It works while notes and key bends hold. `fine_tuning`, `coarse_tuning`, `modulation_depth_range` and `bend_range` reach every part that receives the track's channel; `octave_tuning`, `gs`, `xg` and `synthesizer` reach only the track's own part (see the last section).
- `octave_tuning` is twelve whole numbers from −100 to 99 cents, C to B, for example `{"octave_tuning": [0, 0, 0, 0, -14, 0, 0, 0, 0, 0, 0, -12]}`. It tunes the same table as `gs` `scale_tuning`, over a wider span and in General MIDI too, and the later of the two holds.
- `bend_range` changes how far a full bend reaches from there on. Bends stay the semitones you wrote: each one is sent for the range in force where it plays, and a bend that still holds is sent again so its pitch does not jump. A new bend wider than the range in force anywhere it plays is refused, and so is a new range narrower than a bend that plays in it; what the track gives at other places does not matter. A point the song does not play is held to the widest range the track gives. A bend already written that a change of structure or a reset message leaves too wide is kept, plays as far as the range goes, and is listed while its track has a channel (`TOO_MANY_TRACKS` in `errors`): `tracks_beyond_bend_range` in write answers, `bends_beyond_range` in `detail="track"`, and a note on the track in the studio.
- `synthesizer` takes the settings of the last table below, a value for each; `null` only for `interpolation` and `retrigger`, which then follow the song's. A changed `key_shift` ends the notes the track is sounding (a drum track's go on), so place it where they have ended.
- After a reset in the middle of the song, put `{}` at the same place to give the track its settings back. A reset takes the instrument and the mix too: select the instrument again with an `instrument_changes` entry there, and give the mix as `controllers` points of the clip. With that entry beside it, `{}` also makes a drum track's channel its drum part again.
- After a reset message, General MIDI System Off given as `data` included (see `song_info`), the bend range is the studio synthesizer's 2 semitones until an entry gives another, whatever the track's own is. Bends that held end there and do not come back.
- A `drum_map` or `part_mode` in an entry can select a kit anew, by number alone: another map takes the part to its standard kit, and in XG and General MIDI 2 a kit chosen by name can give way to another file's. Select the instrument there too. An entry without one leaves the kit as it is.

## GS part settings

A Roland GS synthesizer keeps settings for each part (channel) that no channel message reaches. `gs` sets them for the track's part; Bandroom addresses them to whichever channel the track plays on. `unset: ["gs"]` takes them all away.

What a channel message already sets is set that way instead (instrument, `mix`, tuning, `bend_range`), but `pan`, for the random placement no channel message has, and `poly`. The receive channel, tone map and part key shift have no name here: send them as `data` (see the last section).

```json set_track
{"track": "Keys", "gs": {"scale_tuning": [0, 0, 0, 0, -14, 0, 0, 0, 0, 0, 0, -12], "velocity_sense_depth": 80, "eq": false}}
```

| Setting | Values | Meaning |
|---|---|---|
| `pan` | `random`, 1–127 | Where the part plays: `random` puts each note at a place of its own (see Random pan below). |
| `poly` | `true`, `false` | `false` plays one note at a time, as `mono_on` does, `true` several. Unlike the mode messages it does not end the notes that sound. |
| `scale_tuning` | twelve numbers, −64 to 63 cents | Each note name C, C#, ... B tuned in every octave: just intonation, maqam and other scales. All 0 is equal temperament. |
| `velocity_sense_depth` | 0–127 | How much velocity changes the loudness; 64 is the sound's own. |
| `velocity_sense_offset` | 0–127 | Moves every velocity up or down; 64 is none. |
| `assign_mode` | `single`, `limited_multi`, `full_multi` | How repeated notes of the same pitch overlap. The studio engine starts at `full_multi`. The receiving synthesizer and later messages determine what you hear. |
| `cc1_controller`, `cc2_controller` | 0–95 | Which controller numbers act as the part's two free controllers (default 16 and 17). |
| `<source>_to_<destination>` | see below | How far a controller moves a part of the sound. |
| `eq` | `true`, `false` | Whether the song's equalizer (see `mix`) works on this track; on by default. |
| `efx` | `true`, `false` | Whether the track goes through the GS insertion effect; off by default. `set_effects` chooses the effect as `gs_insertion` (see `effects`), which every track with this on shares. |
| `drum_map` | 1, 2 | Drum tracks only: the drum map the track plays from (see Drum parts below). |

Controllers: a source is `modulation`, `bend`, `channel_pressure`, `key_pressure`, `cc1` or `cc2`; a destination is `pitch` (semitones, −24 to 24), `filter_cutoff`, `amplitude`, `lfo1_rate`, `lfo2_rate` (−64 to 63, 0 is no change) or `lfo1_pitch`, `lfo1_filter`, `lfo1_amplitude`, `lfo2_pitch`, `lfo2_filter`, `lfo2_amplitude` (vibrato, wah and tremolo depth: 0–127, 0 is none). For example `channel_pressure_to_lfo1_pitch: 40` brings in vibrato as the player presses harder, and `cc1_to_filter_cutoff: 36` opens the filter with controller 16. Bend to pitch is the track's own `bend_range` instead. `modulation_to_lfo1_pitch` is GS's own vibrato depth for the modulation wheel, beside the track's `modulation_depth_range`; set one of them.

- A setting you never set is not sent; the synthesizer keeps its own. `null` returns one to it.
- The MIDI file sends these GS messages at the start of the track after its instrument and registered parameters. A later system reset can change what the synthesizer holds.
- A synthesizer that does not follow GS ignores them. The studio's takes them in every system but General MIDI 1.

### Random pan

`mix` `pan` is the base for the whole song. `pan` in `gs` (or `xg`, in a song in XG) is what the song says from its place on, and is sent after the mix's there. Random from the first note, left of center from A, random again from B:

```json set_track
{"track": "Keys", "gs": {"pan": "random"}, "system_exclusive": [{"section": "A", "bar": 1, "settings": {"gs": {"pan": 40}}}, {"section": "B", "bar": 1, "settings": {"gs": {"pan": "random"}}}]}
```

- It holds, a number as `random` does, until the next pan sent: a point of a `pan` curve (see `automation`), a later `pan` in an entry, a reset message, or `{}` on a track without a part `pan`. A curve, the mix and `{}` send theirs on the track's channel, which the track's part does not take while `data` has it listen elsewhere (see the last section): end it there by a number in an entry.
- Once ended it does not come back by itself: give `random` again where it should start again.
- 0 is not taken, because a part's 0 means random. For hard left use `mix` `pan` 0 or a `pan` curve point of 0.
- General MIDI 1 ignores it. Elsewhere the performed read shows `randomPan` 1 while it holds, beside the number the part's `pan` last held. That is the setting. Each note gets its place when it starts, and no read tells which; a drum key whose own `pan` (see `drum_keys` below) is not 64 goes by that instead. Do not count on the places being the same, or other ones, the next time the song plays.

## XG part settings

`xg` sets what a Yamaha XG synthesizer keeps for the track's part, the same way. Use it for a song that starts with `xg_on` (see `song_info`):

```json set_track
{"track": "Keys", "xg": {"velocity_sense_depth": 80, "dry_level": 100, "cc1_to_filter_cutoff": 36}}
```

| Setting | Values | Meaning |
|---|---|---|
| `velocity_sense_depth`, `velocity_sense_offset` | 0–127 | As in GS. |
| `assign_mode` | `single`, `multi` | Whether a key struck again ends its earlier note or sounds beside it. |
| `pan`, `poly` | as in GS | The same part settings; `xg` is sent after `gs`. |
| `dry_level` | 0–127 | How loud the track sounds beside its effects; 127 is full. It works only in XG while `xg_variation` is connected as `system` (see `effects`). |
| `cc1_controller`, `cc2_controller` | 0–95 | As in GS. |
| `<source>_to_<destination>` | as in GS | The same six sources; the destinations are `pitch`, `filter_cutoff`, `amplitude`, `lfo1_pitch`, `lfo1_filter` and `lfo1_amplitude`. `bend` to `pitch` is the track's `bend_range` and `modulation` to `lfo1_pitch` its `modulation_depth_range`. |
| `part_mode` | `drum`, `drum_setup1` to `drum_setup16` | Drum tracks only (see Drum parts below). |

- Set controller depths (`<source>_to_<destination>`) in `gs` or in `xg`, not in both: the synthesizer keeps one table of them, and an XG message clears what GS messages set there. `xg` is sent last.
- XG scale tuning is not offered, because the studio's synthesizer does not play it; `gs` `scale_tuning` and an entry's `octave_tuning` work in XG too.

## Drum parts

A drum track plays as a drum part from the start: the first on channel 10, the others by a GS message. Choose the part yourself when single keys of its kit are to change, or when the song plays in XG:

- `gs` `drum_map`: drum map 1 or 2 (GS).
- `xg` `part_mode`: `drum`, which no `xg_setup` reaches, or `drum_setup1` to `drum_setup16`, whose keys `xg_setup` changes. An XG device asks for the kit itself by a drum bank, which can change the kit you hear in the studio (see `instruments`).

`drum_keys` reaches every track on that map or setup, so tracks on the same one share what it sets. The studio's synthesizer keeps one number for GS and XG together: `gs_map` 1 is `part_mode` `drum`, `gs_map` 2 is `xg_setup` 1, and `xg_setup` 2 to 16 have no GS map. Give a track one of its own to keep its keys to itself, which holds until a reset. One that chooses none starts on `gs_map` 1; in XG the track on MIDI channel 10 starts on `xg_setup` 1. `shared_addresses` in `get_state` names the tracks that can be on one as the song is written, so it is no proof that a key is a track's alone: it does not follow messages given as `data`, nor any reset, `gs_reset`, `gm_on`, `gm2_on` and `xg_on` included. A reset puts every part back on what the system starts it with, and from there `drum_keys` can reach a track the list does not name. Give each drum track its kit and map back there (an `instrument_changes` entry and a `settings` entry of `{}`; see Settings from a bar on), and look at the performed read after the reset: `drumMap` is the number each part holds, `gs_map` as it is and `xg_setup` plus 1, and values such as `drum 38 level` are what it holds for a key.

What a key does goes in the track's `system_exclusive` as `drum_keys`, with the map or setup the track plays from, for example `{"section": "Intro", "bar": 1, "drum_keys": {"gs_map": 1, "keys": [{"key": 46, "assign_group": 1}, {"key": 42, "assign_group": 1}]}}` (or `"xg_setup": 1`):

| Setting | Values | Meaning |
|---|---|---|
| `assign_group` | 0–127 | Keys with the same number cut each other off, as an open hi-hat and a closed one do; 0 is no group. |
| `note_off` | `true`, `false` | Whether the end of the written note ends the sound. |
| `note_on` | `true`, `false` | Whether the key sounds at all. |
| `pitch` | −60 to 67 | With `gs_map` only: steps of half a semitone (of a whole one on a kit with `bank_lsb` 1). |
| `pitch_coarse`, `pitch_fine` | −64 to 63 | With `xg_setup` only: semitones, and cents beside them. |
| `level`, `to_reverb`, `to_chorus` | 0–127 | The key's level and sends. |
| `pan` | 0–127 | Moves the key from where the track's pan puts it: 1 is farthest left, 64 leaves it there, 127 is farthest right. 0 gives every hit a place of its own. |
| `to_delay`, `to_variation` | 0–127 | `to_delay` with `gs_map` only, `to_variation` with `xg_setup` only. |

- A key's pitch, level, pan and sends can also be curves of a clip: `parameters` with an `nrpn` (see `automation`), which move over time and reach this track alone, in GS and XG. General MIDI 1 and 2 ignore NRPNs: in GM2 use `drum_keys`.
- Selecting a kit sets its keys to the kit's own. An entry at the place of an `instrument_changes` entry is sent after it; one before it is lost with the change.
- `drum_keys` reaches the parts that play from that map or setup when it is sent. At one place each track sends all it has before the next, in the order the tracks were created: a track that selects its kit after the entry has the kit's own keys, and a note of an earlier track at that same tick has already started without it. `tick_order` does not change that: it orders what one track sends. To set the keys for every track that shares them, put the entry in the last of those tracks, one tick before their first hit (or, at the song's start, let the hits it should shape start at least a tick later), and check `drum 38 level` and the like for each track in the performed read.
- To choose which kit's sound each key plays, make a `user_drum_set` (see `song_info`).

## The studio synthesizer's settings of a track

`synthesizer` sets what no MIDI message carries for the track's channel, from the start of the song until a `settings` entry changes it:

```json set_track synthesizer
{"key_shift": 12, "pan": -0.3, "interpolation": "sinc32"}
```

| Setting | Values | Meaning |
|---|---|---|
| `gain` | 0 or more | The track's level, times the song's: 1 leaves it, 0.5 is 6 dB softer. |
| `pan` | −1 to 1 | Moves the sound from where the track's pan puts it. |
| `key_shift` | −127 to 127 semitones | Moves the keys the track plays, a drum track's too: another key is another drum. |
| `fine_tuning` | cents | Tunes the track beside its own `fine_tuning`. |
| `interpolation` | `linear`, `nearest`, `hermite`, `sinc32`, `sinc128` | How samples are read between their points. Not set, the track follows the song's. |
| `retrigger` | `true`, `false` | Whether a key struck again ends its earlier note. Not set, the track follows the song's. |

- Only the studio, `listen` and the WAV file have them. `export_midi` lists them in `not_in_file`, because no other synthesizer can be told. Prefer `mix` volume and pan, `coarse_tuning` and `fine_tuning`, which the MIDI file carries.
- `null` returns a setting to the synthesizer's own, and `unset: ["synthesizer"]` all of them. The song's own are in `song_info`.
- To change one during the song, place it: `{"section": "B", "bar": 1, "settings": {"synthesizer": {"gain": 0.5}}}` (see Settings from a bar on above). It holds from there, through any reset message, until another entry changes it or `{}` returns the track's own. The performed read shows it among the bars.

## Mode messages

Channel mode messages change how the channel plays from a position in the song on. `set_track(track, mode_messages=[...])` takes the whole list each time, in any order; an empty list removes those that play, and `unset=["mode_messages"]` the list whole, those kept but not played included.

```json set_track mode_messages
[{"section": "Intro", "bar": 1, "message": "mono_on"}, {"section": "B", "bar": 1, "message": "poly_on"}, {"section": "Outro", "bar": 5, "beat": 3, "message": "all_notes_off"}]
```

| `message` | Controller | What happens |
|---|---|---|
| `mono_on` | 126 | One note at a time: a new note takes over from the one sounding, like a solo synth or a wind instrument. `channels` (0–16, default 1) is the number of channels, as MIDI asks; 0 means as many as the synthesizer has voices. Every count is sent, but a receiver may act on only some: under General MIDI 2 a melodic part takes it only with `channels` 1, and the studio's synthesizer ignores the other counts there. |
| `poly_on` | 127 | Back to several notes at once (the usual). |
| `all_notes_off` | 123 | Ends every note still on, as if its key were let go; the sound may ring out (release, pedal). |
| `all_sound_off` | 120 | Silences the channel at once, ringing sound included. |
| `reset_all_controllers` | 121 | Returns bend, both kinds of pressure, modulation, expression and the pedals (sustain, portamento, sostenuto, soft) to rest, as MIDI's recommended practice RP-015 asks. Volume, pan, effect sends, the sound controllers 70–79, the instrument, tuning, bend range and NRPN values stay. |
| `omni_off`, `omni_on` | 124, 125 | Whether a receiving device listens to this channel only or to all channels, on hardware that switches. Either one also ends every note still on, like `all_notes_off`; the studio's synthesizer does only that and keeps receiving this channel alone. |
| `local_control` | 122 | Whether a keyboard's own keys play its sound: `on` is `true`, or `false` to play only what arrives by MIDI. For a hardware instrument that receives the file. The studio's synthesizer has no keys and does nothing with it. |

- Several messages may share a place; they go out in list order.
- Messages move with their section, like instrument changes; one whose place the song does not have now is kept but not sent (see `song_info`).
- No value comes back by itself after `reset_all_controllers`: write the ones the music needs from there.
- `get_state` with `detail="track"` shows `mode_messages`; the studio marks them under the piano roll.

## Single channel messages

`channel_messages` sends one message for each entry, exactly as written, for what no other setting writes: a bank select or program change alone, a registered or non-registered parameter step by step, a data increment, or a bend by the wheel's own number. Everything that has a field of its own (`instrument_changes`, tuning, `bend_range`, a clip's curves) is better written there, because it is checked and shown by name.

```json set_track channel_messages
[{"section": "A", "bar": 5, "controller": 101, "value": 0}, {"section": "A", "bar": 5, "controller": 100, "value": 1}, {"section": "A", "bar": 5, "controller": 96, "value": 0},
 {"section": "B", "bar": 1, "program": 5, "program_name": "EP soft"}, {"section": "B", "bar": 2, "pitch_bend": -4096}, {"section": "B", "bar": 3, "pitch_bend": 0}]
```

Each entry gives exactly one of these beside its address (and `tick_order`):

| Entry | What it sends |
|---|---|
| `controller` and `value` (0–127) | One of controllers 0 and 32 (bank select), 6 and 38 (data entry), 96 and 97 (data increment and decrement), 98 and 99 (NRPN number), 100 and 101 (RPN number). Other controllers are a clip's `controllers`, and 120–127 are `mode_messages`. |
| `program` | A program change, 0–127. |
| `pitch_bend` | The wheel's own number, −8192 to 8191, 0 at rest. A clip's `bend` is in semitones; this one is not, so it is not sent again when the bend range changes. |

- To choose a program in another bank, send controller 0, controller 32 and then `program`, at one place and in that order: MIDI has a bank select wait for the next program change, and a `program` alone stay in the bank selected last. For a sound the song names, `instrument_changes` sends all three.
- `program_name` goes with a `program` or a bank select: the name the MIDI file gives the program there, right before that message. Where a bank select and a `program` make one choice, give it to the first of them, so that it stands before the whole choice.
- The list is whole each time, as the others are. A wrong entry gives `BAD_CHANNEL_MESSAGE`.
- A `program` here chooses a sound by numbers alone. The studio's synthesizer looks for it in the soundfont of the sound the track plays then, or, after a bank select of yours with controller 32, in the song's default soundfont. It plays another sound where that one has none at the numbers, so read `sound` in `detail="performed"`. `instrument_changes` chooses a sound by name and soundfont.
- Data entry for RPN 0 sets the bend range the track's bends are written for from there on. Data increment and decrement (96, 97) are sent as written. The studio's synthesizer does not act on them and other devices may, so what they change cannot be read back; after a step of the bend range, an export says from where bends may differ on such a device.
- Send data entry as controller 6 and then 38, both each time, `"value": 0` for 38 when there is no fine part. In MIDI a new 6 sets the fine part to 0, and Bandroom writes bends for that range. The studio's synthesizer keeps the last 38 instead: with RPN 0 selected, 6 at 1, 38 at 50 and then 6 at 2 leave it at 2.5 semitones, and bends reach further there than written. The same holds for a 38 sent before its 6. Compare `bend range` among the bars of `detail="performed"` with the steps in its `sent`. The `bend_range` of a track or a `settings` entry sends both.
- Parameter numbers stay selected on the channel. A clip's `parameters` and the track's settings always select their own first, so they never write into yours, but they do change the selection: put a selection and its data entry at one place.

## Order at one tick

What a track sends at one tick goes out in this order: texts, `sequencer_specific`, `system_exclusive`, an instrument change, `drum_keys`, mode messages, `settings`, channel messages, curves, note ends, note lyrics, note starts. Entries of one list keep the order given. At the seam of two sections, a value a curve reaches at the end of the first goes before all that the next has there. That is usually what you want: a new sound, pedal or bend is there before the note.

To change it, give `tick_order`, a whole number, 0 when left out. Lower goes first, whatever the kind. Every placed entry takes it, a note (for its start; `end_tick_order` for its end) and a curve point (its fourth item):

```json write_clips clip
{"section": "A", "kind": "notes",
 "notes": [{"position": "1:1:0", "pitch": "C4", "duration": "2n"}, {"position": "1:3:0", "pitch": "E4", "duration": "2n", "tick_order": -1}],
 "controllers": [{"controller": "sustain", "points": [["1:1:0", 127, "step", 1], ["1:3:0", 0, "step"]]}]}
```

Here the pedal goes down right after the first note starts, and the second note starts before the pedal is lifted. At the song's start, the instrument, mix and settings the track itself has go out at order 0 too, so a note there with a negative `tick_order` starts before them, without the track's sound and levels. The order holds inside a track. Between tracks, the song's own track goes first, then the tracks in the order they were created.

## Track ends

Every track of a MIDI file has an end (its End of Track), after its last event. Bandroom puts it where the song ends. `track_end` puts a track's own elsewhere, for a file whose tracks must be of different lengths:

```json set_track track_end
{"section": "Outro", "bar": 9}
```

- It is an address, or a section's end as here (the bar after its last, beat 1, tick 0). It moves with its section, and `unset: ["track_end"]` removes it. The song's own track has one too, in `set_song_info`.
- It may leave silence after the last note, or end long before the other tracks do. It is a mark in the file: it stops no note, sends nothing, and changes neither other tracks nor how long the song plays.
- A track cannot end before its last event. A `track_end` before one, or an event newly written after it, is refused (`BAD_TRACK_END`), naming the event. When a change of the structure or the song's settings puts an event after it, the file ends the track with that event. What is after the end then may be edited, moved nearer or taken away. Until you move or `unset` the end, nothing more may be written there, and nothing there may be moved later or made longer, even where a later event stands already. Answers and reads say so: `track_ends_unmet` in write answers, `track_end_unmet` in track and song detail, with `track_end`, `at` and the `event`.
- `detail="performed"` with `track` gives where the track ends as `end` in `sent` (see `performed`).

## Two parts on one channel, or a part on none

A track sends on its MIDI channel, and the synthesizer's part of the same number plays it. For two sounds on the same notes, a second track with a copy of the clips is enough and keeps a mix of its own. To have a part listen to another channel, or to none, from a bar on, send the message as `data`:

```json set_song_info system_exclusive
[{"section": "A", "bar": 1, "data": [65, 16, 66, 18, 64, 18, 2, 0, 44]}, {"section": "B", "bar": 1, "data": [65, 16, 66, 18, 64, 18, 2, 1, 43]}]
```

From A the part of channel 2 plays channel 1 beside channel 1's own part, and from B its own channel again.

- GS: `[65, 16, 66, 18, 64, P, 2, C, S]`. `P` is 16 plus the part's number: the channel itself for channels 1–9, 0 for channel 10, the channel less 1 for 11–16. `C` is the channel to receive, less 1, or 16 for none. `S` is 128 less the remainder of 66 + `P` + `C` divided by 128, and 0 when that gives 128.
- XG: `[67, 16, 76, 8, N, 4, C]`. `N` is the part's channel less 1, `C` the channel to receive less 1, or 127 for none.
- The first drum track is on channel 10; the others take 1–9 and 11–16 in track order. `receivers` in `detail="performed"` gives each track's parts, counted from 0: part 1 is channel 2's. Read it again after adding or deleting tracks, since the channels can move.
- The part starts with the sound, mix and settings it has at that bar. From there it takes every message of the channel it listens to: notes, curves and pedals, and also an instrument change, mix values and tuning sent later. `gs`, `xg` and `synthesizer` settings go to one part, the one with the number of the track's channel. A track whose channel no part receives is not heard.
- A reset gives every part its own channel back. General MIDI 1 ignores these messages.

### Setting one layer alone

A part that listens to another part's channel can still be set by itself, by messages addressed to the part. For example, part 2 (channel 2) from A as a layer of the track on channel 1: it listens from the bar on, and gets its own sound (String Ensemble 1), level 60 and pan 100. The messages are placed on that track, with a `tick_order` that puts them after what else it sends there:

```json set_track system_exclusive
[
  {"section": "A", "bar": 1, "tick_order": 1, "data": [65, 16, 66, 18, 64, 18, 2, 0, 44]},
  {"section": "A", "bar": 1, "tick_order": 1, "data": [65, 16, 66, 18, 64, 18, 0, 0, 48, 126]},
  {"section": "A", "bar": 1, "tick_order": 1, "data": [65, 16, 66, 18, 64, 18, 25, 60, 89]},
  {"section": "A", "bar": 1, "tick_order": 1, "data": [65, 16, 66, 18, 64, 18, 28, 100, 46]}
]
```

1. **Choose the part.** Read `detail="performed"`: a part in no track's `receivers` is free. One a track plays on loses that track's own notes to it while it listens elsewhere.
2. **Make the bytes.** GS: `[65, 16, 66, 18, 64, Q, A, V, S]`, with `Q` (16, 32 or 64 plus the part's number, counted as `P` above), address `A` and value `V` from the table. `S` is 128 less the remainder of 64 + `Q` + `A` + every value divided by 128, and 0 when that gives 128: above, 64 + 18 + 25 + 60 = 167, remainder 39, so 89. XG: `[67, 16, 76, 8, N, A, V]`, with no check byte.
3. **Place them.** Among what is sent at one tick, `data` goes before the instrument, the mix, tuning and curves, and the layer takes those from the channel it listens to. So where the track sends an instrument or a value too (the start of the song, an `instrument_changes` entry, `{}`, a point of a curve), put the layer's messages on that track, as here, with `tick_order` 1, and give the notes that start there `tick_order` 2 (see Order at one tick). Nothing has to move in time. In the song's own list they would go before all that the track sends there. Later instruments and values of the track replace the layer's again.
4. **Check.** The performed read lists the part in that track's `receivers`, and its `parts` give the sound and values it holds from there. Moving, adding or deleting tracks can move the channels, so read it again after that.

| What | GS `Q`, `A` | GS `V` | XG `A` | XG `V` |
|---|---|---|---|---|
| sound | 16+, 0 | two values: bank 0–127, program 0–127 | 1, 2, 3 | bank MSB, bank LSB, program: a message each, the program last |
| key shift | 16+, 22 | 64 plus semitones (40–88) | 8 | as in GS |
| level | 16+, 25 | 0–127 | 11 | 0–127 |
| pan | 16+, 28 | 1–127, 0 random | 14 | as in GS |
| chorus, reverb, delay | 16+, 33, 34, 44 | 0–127 | 18, 19, 20 | 0–127 (20 is the variation) |
| fine tuning | 16+, 42 | two values: `T` is 8192 plus cents × 81.92 (−100 to 100), rounded to a whole number and no more than 16383; first `T` divided by 128 without its fraction, then the remainder. +12.5 cents is `T` 9216: 72, 0 | | |
| vibrato rate, depth, delay | 16+, 48, 49, 55 | 0–127, 64 is the sound's own | 21, 22, 23 | as in GS |
| filter cutoff, resonance | 16+, 50, 51 | as above | 24, 25 | as in GS |
| attack, decay, release | 16+, 52, 53, 54 | as above | 26, 27, 28 | as in GS |
| bend range | 32+, 16 | 64 plus semitones (64–88) | 35 | as in GS |
| tone map | 64+, 0 | as bank LSB, taken at the part's next instrument | | |
| portamento, its time | | | 103, 104 | 0 off or 1 on; 0–127 |

- Bends of the track are worked out for its own bend range. A layer with another range bends by another distance.
- In a song that sends `data`, a track's mix moved in the studio is heard only once the person lets go, not while it moves.
- For a layer that keeps a mix of its own through every section, a second track with a copy of the clips is simpler.
