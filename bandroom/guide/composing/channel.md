# Channel settings: tuning, GS and XG part settings, drum parts and mode messages

Only instrument tracks use MIDI channels. Vocal tracks do not count toward the channel limit (see `tools`). Besides the instrument, mix and bend range (see `mix`), an instrument track can set channel tuning, GS and XG part settings, what the studio's synthesizer alone has, and channel mode messages. All are `set_track` settings, and all but the mode messages can also be given to `create_track`.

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
- Check the performed values after a system reset. Bandroom does not resend these settings after `reset_all_controllers`.
- They hold from the start until a `settings` entry of the track or a reset changes them (see Settings from a bar on below). A `bend` curve glides, a `modulation` curve moves the vibrato within the `modulation_depth_range`, `transpose` moves a whole occurrence (see `structure`), and a `master` entry tunes every track but drums (see `song_info`).
- Drum channels commonly ignore channel tuning. To tune one drum, use the drum pitch NRPNs (`[24, n]`, `[25, n]`; see `automation`).

## Settings from a bar on

A `settings` entry in the track's `system_exclusive` changes settings at a place in the song. It sends what it gives and nothing else:

```json set_track system_exclusive
[{"bar": 9, "settings": {"fine_tuning": -14, "gs": {"scale_tuning": [0, 0, 0, 0, -14, 0, 0, 0, 0, 0, 0, -12]}}}, {"bar": 17, "settings": {"fine_tuning": 0}}]
```

- It takes `fine_tuning`, `coarse_tuning`, `modulation_depth_range`, `gs` and `xg`, with values as `set_track` takes them. `{}` sends the track's own settings again: its tuning, `bend_range`, `gs` and `xg`.
- What an earlier entry set stays until something else sets it, as `scale_tuning` does at bar 17 above: give its value to take it back (all 0), or `{}` where the track has one of its own.
- It works while notes and key bends hold. Tuning reaches every part that receives the track's channel, `gs` and `xg` the track's own part (see the last section).
- After a reset in the middle of the song, put `{}` at the same place to give the track its settings back. A reset takes the instrument and the mix too: select the instrument again with an `instrument_changes` entry there, and give the mix as `controllers` points of the clip. With that entry beside it, `{}` also makes a drum track's channel its drum part again.
- Bends are worked out over the track's one `bend_range`, so an entry takes no other; `{}` sends it again.
- A `drum_map` or `part_mode` in an entry can select a kit anew, by number alone: another map takes the part to its standard kit, and in XG and General MIDI 2 a kit chosen by name can give way to another file's. Select the instrument there too. An entry without one leaves the kit as it is.

## GS part settings

A Roland GS synthesizer keeps settings for each part (channel) that no channel message reaches. `gs` sets them for the track's part; Bandroom addresses them to whichever channel the track plays on. `unset: ["gs"]` takes them all away.

What a channel message already sets is set that way instead (instrument, `mix`, tuning, `bend_range`, mode messages). Random pan, key range, key shift, pitch offset, the receive switches, tone map and output assign are not offered; the mix's pan would undo random pan.

```json set_track
{"track": "Keys", "gs": {"scale_tuning": [0, 0, 0, 0, -14, 0, 0, 0, 0, 0, 0, -12], "velocity_sense_depth": 80, "eq": false}}
```

| Setting | Values | Meaning |
|---|---|---|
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

## XG part settings

`xg` sets what a Yamaha XG synthesizer keeps for the track's part, the same way. Use it for a song that starts with `xg_on` (see `song_info`):

```json set_track
{"track": "Keys", "xg": {"velocity_sense_depth": 80, "dry_level": 100, "cc1_to_filter_cutoff": 36}}
```

| Setting | Values | Meaning |
|---|---|---|
| `velocity_sense_depth`, `velocity_sense_offset` | 0–127 | As in GS. |
| `assign_mode` | `single`, `multi` | Whether a key struck again ends its earlier note or sounds beside it. |
| `dry_level` | 0–127 | How loud the track sounds beside its effects; 127 is full. It works only in XG while `xg_variation` is connected as `system` (see `effects`). |
| `cc1_controller`, `cc2_controller` | 0–95 | As in GS. |
| `<source>_to_<destination>` | as in GS | The same six sources; the destinations are `pitch`, `filter_cutoff`, `amplitude`, `lfo1_pitch`, `lfo1_filter` and `lfo1_amplitude`. `bend` to `pitch` is the track's `bend_range` and `modulation` to `lfo1_pitch` its `modulation_depth_range`. |
| `part_mode` | `drum`, `drum_setup1` to `drum_setup16` | Drum tracks only (see Drum parts below). |

- Set controller depths (`<source>_to_<destination>`) in `gs` or in `xg`, not in both: the synthesizer keeps one table of them, and an XG message clears what GS messages set there. `xg` is sent last.
- XG scale tuning is not offered, because the studio's synthesizer does not play it; `gs` `scale_tuning` works in XG too.

## Drum parts

A drum track plays as a drum part from the start: the first on channel 10, the others by a GS message. Choose the part yourself when single keys of its kit are to change, or when the song plays in XG:

- `gs` `drum_map`: drum map 1 or 2 (GS).
- `xg` `part_mode`: `drum`, which no `xg_setup` reaches, or `drum_setup1` to `drum_setup16`, whose keys `xg_setup` changes. An XG device asks for the kit itself by a drum bank, which can change the kit you hear in the studio (see `instruments`).

`drum_keys` reaches every track on that map or setup, so tracks on the same one share what it sets. The studio's synthesizer keeps one number for GS and XG together: `gs_map` 1 is `part_mode` `drum`, `gs_map` 2 is `xg_setup` 1, and `xg_setup` 2 to 16 have no GS map. Give a track one of its own to keep its keys to itself, which holds until a reset. One that chooses none starts on `gs_map` 1; in XG the track on MIDI channel 10 starts on `xg_setup` 1. `shared_addresses` in `get_state` names the tracks that can be on one as the song is written, so it is no proof that a key is a track's alone: it does not follow messages given as `data`, nor any reset, `gs_reset`, `gm_on`, `gm2_on` and `xg_on` included. A reset puts every part back on what the system starts it with, and from there `drum_keys` can reach a track the list does not name. Give each drum track its kit and map back there (an `instrument_changes` entry and a `settings` entry of `{}`; see Settings from a bar on), and look at the performed read after the reset: `drumMap` is the number each part holds, `gs_map` as it is and `xg_setup` plus 1, and values such as `drum 38 level` are what it holds for a key.

What a key does goes in the track's `system_exclusive` as `drum_keys`, with the map or setup the track plays from, for example `{"bar": 1, "drum_keys": {"gs_map": 1, "keys": [{"key": 46, "assign_group": 1}, {"key": 42, "assign_group": 1}]}}` (or `"xg_setup": 1`):

| Setting | Values | Meaning |
|---|---|---|
| `assign_group` | 0–127 | Keys with the same number cut each other off, as an open hi-hat and a closed one do; 0 is no group. |
| `note_off` | `true`, `false` | Whether the end of the written note ends the sound. |
| `note_on` | `true`, `false` | Whether the key sounds at all. |
| `pitch` | −60 to 67 | With `gs_map` only: steps of half a semitone (of a whole one on a kit with `bank_lsb` 1). |
| `level`, `pan`, `to_reverb`, `to_chorus`, `to_delay` | 0–127 | With `gs_map` only. |

- A key's pitch, level, pan and sends can also be curves of a clip: `parameters` with an `nrpn` (see `automation`), which move over time and reach this track alone, in GS and XG. General MIDI 1 and 2 ignore NRPNs: in GM2 use `drum_keys` with `gs_map`.
- Selecting a kit sets its keys to the kit's own. An entry at the bar of an `instrument_changes` entry is sent after it; one before it is lost with the change.
- To choose which kit's sound each key plays, make a `user_drum_set` (see `song_info`).

## The studio synthesizer's settings of a track

`synthesizer` sets what no MIDI message carries for the track's channel, from the start to the end of the song:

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

## Mode messages

Channel mode messages change how the channel plays from a position in the song on. `set_track(track, mode_messages=[...])` takes the whole list each time, in time order; an empty list removes those on the song's bars, and `unset=["mode_messages"]` the list whole, those kept past a shortened song included.

```json set_track mode_messages
[{"bar": 1, "message": "mono_on"}, {"bar": 17, "message": "poly_on"}, {"bar": 33, "beat": 3, "message": "all_notes_off"}]
```

| `message` | Controller | What happens |
|---|---|---|
| `mono_on` | 126 | One note at a time: a new note takes over from the one sounding, like a solo synth or a wind instrument. `channels` (0–16, default 1) is the number of channels, as MIDI asks; 0 means as many as the synthesizer has voices. Every count is sent, but a receiver may act on only some: under General MIDI 2 a melodic part takes it only with `channels` 1, and the studio's synthesizer ignores the other counts there. |
| `poly_on` | 127 | Back to several notes at once (the usual). |
| `all_notes_off` | 123 | Ends every note still on, as if its key were let go; the sound may ring out (release, pedal). |
| `all_sound_off` | 120 | Silences the channel at once, ringing sound included. |
| `reset_all_controllers` | 121 | Returns bend, both kinds of pressure, modulation, expression and the pedals (sustain, portamento, sostenuto, soft) to rest, as MIDI's recommended practice RP-015 asks. Volume, pan, effect sends, the sound controllers 70–79, the instrument, tuning, bend range and NRPN values stay. |
| `omni_off`, `omni_on` | 124, 125 | Whether a receiving device listens to this channel only or to all channels, on hardware that switches. Either one also ends every note still on, like `all_notes_off`; the studio's synthesizer does only that and keeps receiving this channel alone. |

- `bar` counts over the whole song; `beat` and `tick` are optional. Several messages may share a position; they go out in list order.
- Messages stay on their bars when sections change, like instrument changes; one past the end of a shortened song is kept but not sent (see `song_info`).
- Bandroom writes section starting values for controllers used in clips except portamento control (84). See `automation`. A `reset_all_controllers` message is a separate event on the channel.
- `get_state` with `detail="track"` shows `mode_messages`; the studio marks them under the piano roll.

## Two parts on one channel, or a part on none

A track sends on its MIDI channel, and the synthesizer's part of the same number plays it. For two sounds on the same notes, a second track with a copy of the clips is enough and keeps a mix of its own. To have a part listen to another channel, or to none, from a bar on, send the message as `data`:

```json set_song_info system_exclusive
[{"bar": 9, "data": [65, 16, 66, 18, 64, 18, 2, 0, 44]}, {"bar": 17, "data": [65, 16, 66, 18, 64, 18, 2, 1, 43]}]
```

From bar 9 the part of channel 2 plays channel 1 beside channel 1's own part, and from bar 17 its own channel again.

- GS: `[65, 16, 66, 18, 64, P, 2, C, S]`. `P` is 16 plus the part's number: the channel itself for channels 1–9, 0 for channel 10, the channel less 1 for 11–16. `C` is the channel to receive, less 1, or 16 for none. `S` is 128 less the remainder of 66 + `P` + `C` divided by 128, and 0 when that gives 128.
- XG: `[67, 16, 76, 8, N, 4, C]`. `N` is the part's channel less 1, `C` the channel to receive less 1, or 127 for none.
- The first drum track is on channel 10; the others take 1–9 and 11–16 in track order. `receivers` in `detail="performed"` gives each track's parts, counted from 0: part 1 is channel 2's. Read it again after adding or deleting tracks, since the channels can move.
- The part starts with the sound, mix and settings it has at that bar. From there it takes every message of the channel it listens to: notes, curves and pedals, and also an instrument change, mix values and tuning sent later. `gs` and `xg` settings go to one part, the one with the number of the track's channel. A track whose channel no part receives is not heard.
- A reset gives every part its own channel back. General MIDI 1 ignores these messages.
