# Channel settings: tuning, GS part settings and mode messages

Only instrument tracks use MIDI channels. Vocal tracks do not count toward the channel limit (see `tools`). Besides the instrument, mix and bend range (see `mix`), an instrument track can set channel tuning, GS part settings and channel mode messages. All are `set_track` settings. The tuning and GS settings can also be given to `create_track`.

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
- Drum channels commonly ignore channel tuning. To tune one drum, use the drum pitch NRPNs (`[24, n]`, `[25, n]`; see `automation`).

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
| `efx` | `true`, `false` | Whether the track goes through the GS insertion effect; off by default. The effect itself is chosen with a `system_exclusive` message (see `song_info`). |

Controllers: a source is `modulation`, `bend`, `channel_pressure`, `key_pressure`, `cc1` or `cc2`; a destination is `pitch` (semitones, −24 to 24), `filter_cutoff`, `amplitude`, `lfo1_rate`, `lfo2_rate` (−64 to 63, 0 is no change) or `lfo1_pitch`, `lfo1_filter`, `lfo1_amplitude`, `lfo2_pitch`, `lfo2_filter`, `lfo2_amplitude` (vibrato, wah and tremolo depth: 0–127, 0 is none). For example `channel_pressure_to_lfo1_pitch: 40` brings in vibrato as the player presses harder, and `cc1_to_filter_cutoff: 36` opens the filter with controller 16. Bend to pitch is the track's own `bend_range` instead. `modulation_to_lfo1_pitch` is GS's own vibrato depth for the modulation wheel, beside the track's `modulation_depth_range`; set one of them.

- A setting you never set is not sent; the synthesizer keeps its own. `null` returns one to it.
- The MIDI file sends these GS messages at the start of the track after its instrument and registered parameters. A later system reset can change what the synthesizer holds.
- A synthesizer that does not follow GS ignores them.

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
