# Channel settings: tuning and mode messages

Each track plays on its own MIDI channel. Besides the instrument, the mix and the bend range (see `mix`), a track can tune its channel and send channel mode messages. Both are `set_track` settings; the tuning settings can also be given to `create_track`.

## Tuning

```json set_track
{"track": "Pad2", "fine_tuning": 7, "coarse_tuning": -12, "modulation_depth_range": 0.5}
```

| Setting | Values | Meaning |
|---|---|---|
| `fine_tuning` | −100 to 100 cents, decimals allowed | Tunes the track a little sharp or flat. A copy of a part tuned 5–10 cents away from the original sounds wider and thicker. |
| `coarse_tuning` | −64 to 63 semitones, whole | Plays every note that many semitones higher or lower: −12 is an octave down. The notes you write stay as they are. |
| `modulation_depth_range` | 0 to 127 semitones, decimals allowed | How far the pitch wavers when `modulation` (vibrato) is at 127. 0.5 is a quarter tone up and down. |

- A setting you never set is not sent, and the synthesizer uses its own (in tune, and its own vibrato depth). `reset: ["fine_tuning"]` (or the others) takes a setting away again.
- `get_state` with `detail="track"` shows them.
- In the MIDI file they are registered parameters at the start of the track: fine tuning (RPN 1), coarse tuning (RPN 2) and modulation depth range (RPN 5), next to the bend range (RPN 0). Fine tuning is a 14-bit number, so 100 cents comes out a hair under (99.99).
- They hold for the whole song.
- Drum channels commonly ignore channel tuning, the studio's synthesizer among them. To tune one drum, use the drum pitch NRPNs (`[24, n]`, `[25, n]`; see `automation`).

## Mode messages

Channel mode messages change how the channel plays from a position in the song on. `set_track(track, mode_messages=[...])` takes the whole list each time, in time order; an empty list removes them.

```json set_track mode_messages
[{"bar": 1, "message": "mono_on"}, {"bar": 17, "message": "poly_on"}, {"bar": 33, "beat": 3, "message": "all_notes_off"}]
```

| `message` | Controller | What happens |
|---|---|---|
| `mono_on` | 126 | One note at a time: a new note takes over from the one sounding, like a solo synth or a wind instrument. `channels` (0–16, default 1) is the number of channels, as MIDI asks; 0 means as many as the synthesizer has voices. |
| `poly_on` | 127 | Back to several notes at once (the usual). |
| `all_notes_off` | 123 | Ends every note still on, as if its key were let go; the sound may ring out (release, pedal). |
| `all_sound_off` | 120 | Silences the channel at once, ringing sound included. |
| `reset_all_controllers` | 121 | Returns bend, both kinds of pressure, modulation, expression and the pedals (sustain, portamento, sostenuto, soft) to rest, as MIDI's recommended practice RP-015 asks. Volume, pan, effect sends, the sound controllers 70–79, the instrument, tuning, bend range and NRPN values stay. |
| `omni_off`, `omni_on` | 124, 125 | Whether a receiving device listens to this channel only or to all channels. For files meant for hardware devices. |

- `bar` counts over the whole song; `beat` and `tick` are optional. Several messages may share a position; they go out in list order.
- Messages stay on their bars when sections change, like instrument changes; one past the end of a shortened song is kept but not sent (listed in `not_played`).
- Every section already starts with the controllers the track uses back at their defaults (see `automation`); `reset_all_controllers` is for anything else, such as a file meant for a device.
- `get_state` with `detail="track"` shows `mode_messages`; the studio marks them under the piano roll.
