# The mix: volume, pan and effects

Where each instrument sits and what room the song is in. Two layers: each track's own settings, and the effects the whole song shares (reverb, chorus, delay, equalizer).

## Track settings

Each track has five mix settings: volume, pan, and the reverb, chorus and delay sends. `create_track` and `set_track` take them as `mix` (this is a `set_track` call; `create_track` also needs `instrument`):

```json set_track
{"track": "Strings", "mix": {"volume": 78, "pan": 40, "reverb": 85, "chorus": 20}}
```

| Setting | Values | Meaning |
|---|---|---|
| `volume` | 0–127 | The track's volume in the song. Balance the tracks with this; shape phrases with velocity and expression. |
| `pan` | 0–127 | 0 far left, 64 center, 127 far right. Keep bass, kick and the lead near the center; spread the rest so instruments in the same register do not sit on top of each other. |
| `reverb` | 0–127 | How much of the track goes to the reverb: more for strings, pads and choirs, little for bass and kick. A drier track sounds closer. |
| `chorus` | 0–127 | Chorus send: widens guitars, electric pianos and pads. 0 unless you set it. |
| `delay` | 0–127 | Delay send: echoes for a lead, a guitar or a vocal line. 0 unless you set it. |

- A mix setting you do not set uses the instrument's default (for example: bass centered with almost no reverb, guitar to the left, cello to the right, strings and choirs with more reverb). `get_state` with `detail="track"` shows the track's `mix` settings, each its own or the instrument's default, and `detail="performed"` what the synthesizer holds, curves included; a track's own result also lists `own_mix`, the mix settings the track sets itself.
- With `set_track`, give only the mix settings to change; `null` for a setting returns it to the default. A call that would change nothing is refused with `NO_CHANGE`.
- These are the starting values for the whole song. For a mix setting that changes during a section, write a `volume`, `pan`, `reverb`, `chorus` or `delay` curve in the clip; at the next section the track returns to its mix.
- `bend_range` (semitones, default 2, from 0 to 127.99; a fraction is sent as cents, so at most two decimals) is how far the track's pitch bends reach. Widen it for slides and dives; it cannot be made narrower than a bend already written on the track. The track's tuning is in `channel`.

## The song's effects

Every track's `reverb`, `chorus` and `delay` sends go into one reverb, one chorus and one delay for the whole song. `set_effects` chooses them and sets the song's equalizer:

```json set_effects
{"reverb": {"type": "hall1", "time": 90, "level": 70}, "chorus": {"type": "chorus2", "level": 50}}
```

Reverb:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `room1` `room2` `room3` `hall1` `hall2` `plate` `delay` `panning_delay` | The space. Rooms are small and close, halls large (a GS synthesizer starts with hall2), plate is bright and dense. `delay` and `panning_delay` are echoes rather than a room. |
| `time` | 0–127 | How long the tail rings. Each type has its own: room1 80, room2 56, room3 72, hall1 72, hall2 64, plate 88. |
| `level` | 0–127 | How loud the reverb returns overall. Every type starts at 64. |
| `damping` | 0–7 | How much of the highs are removed before the reverb; higher is darker and softer. Room1 3, room2 and hall1 4, the others 0. |
| `pre_delay` | 0–127 | A gap before the reverb starts, which keeps the dry sound clear in front of a long tail. |
| `character` | 0–7 | The reverb's algorithm, numbered as the types; the type sets it. |
| `delay_feedback` | 0–127 | How often the echoes of `delay` and `panning_delay` repeat. |

Chorus:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `chorus1` `chorus2` `chorus3` `chorus4` `feedback_chorus` `flanger` `short_delay` `short_delay_feedback` | Chorus 1–4 go from light to deep (a GS synthesizer starts with chorus3). |
| `level` | 0–127 | How loud the chorus returns. Every type starts at 64. |
| `rate`, `depth` | 0–127 | How fast and how far the pitch wavers. |
| `feedback`, `delay` | 0–127 | Feedback makes it more metallic; delay sets the offset of the doubled sound. |
| `damping` | 0–7 | Highs removed before the chorus. |
| `to_reverb`, `to_delay` | 0–127 | How much of the chorus goes on into the reverb and the delay. |

Delay:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `delay1` `delay2` `delay3` `delay4` `pan_delay1` `pan_delay2` `pan_delay3` `pan_delay4` `delay_to_reverb` `pan_repeat` | Plain echoes (a GS synthesizer starts with delay1), echoes that move between left and right, echoes fed into the reverb. |
| `time` | 1–115 | The center echo's time: 0.1 ms at 1 up to 1 s at 115, in growing steps (97 is 340 ms). |
| `left_ratio`, `right_ratio` | 1–120 | The left and right echoes' times, in 24ths of `time`: 24 is the same time, 12 half, 120 five times. |
| `center_level`, `left_level`, `right_level` | 0–127 | How loud each echo is. |
| `level` | 0–127 | How loud the delay returns. |
| `feedback` | −64 to 63 | How often the echoes repeat; below 0 they come back with the phase turned. |
| `damping` | 0–7 | Highs removed before the delay. |
| `to_reverb` | 0–127 | How much of the delay goes on into the reverb. |

Equalizer, for the whole song:

| Setting | Values | Meaning |
|---|---|---|
| `low_frequency` | `200` or `400` | Where the low shelf works, in Hz. |
| `low_gain` | −12 to 12 | dB added below it; 0 is flat. |
| `high_frequency` | `3000` or `6000` | Where the high shelf works, in Hz. |
| `high_gain` | −12 to 12 | dB added above it. |

- A type brings its own value for every setting you have not set. **Settings you set stay when you change the type**: after `time: 90`, switching to `plate` still plays with `time: 90`. Give `null` for a setting to return it to the type's own value.
- Give only what should change. `unset: ["reverb"]` (or `"chorus"`, `"delay"`, `"eq"`) returns the whole effect to the default (a flat `eq`); settings given for it in the same call are applied after that. Passing `reverb: null` does nothing; use `unset`.
- A call that would change nothing is refused with `NO_CHANGE`.
- `get_state` with `detail="song"` shows the settings you made; `detail="performed"` shows what the studio's synthesizer holds (`gsReverb`, `gsChorus`, `gsDelay`, `gsEq`; see `performed`), and the person sees the same values in the studio's view of the whole song.
- A track hears no chorus or delay until its own `chorus` or `delay` send is above 0. The equalizer works on every track whose `gs.eq` is not turned off (see `channel`).
- The settings travel in the MIDI file as Roland GS messages. A synthesizer that does not follow GS uses its own effects instead.

## How to use it

- **One room for the song.** Pick the reverb for the style: a small room or plate for an intimate or dry sound, a hall with a longer `time` for ballads and orchestral pieces.
- **Depth comes from the sends.** More `reverb` puts an instrument further back: pads and strings far, the lead and piano nearer, bass and kick almost dry.
- **Width comes from pan.** Spread instruments that share a register to opposite sides; keep the low end and the lead in the middle.
- **Balance with `volume`, not with velocity.** Velocity also changes the tone; `volume` only the volume.
- Each drum track has its own channel and so its own mix (the first plays on channel 10).

## What the export adds by itself

You do not write these; the MIDI file and the studio's playback get them.

- **A starting mix per instrument**: volume, pan and reverb send (CC7, CC10, CC91) for every mix setting the track does not set itself (above); the chorus and delay sends (CC93, CC94) only when set.
- **Sustain pedal (CC64) on acoustic and electric pianos**: lifted and pressed again at the start of every bar and at every chord change inside a bar. Write the chords, or the pedal blurs chords that change mid-bar. A `sustain` curve in the clip takes over, even one whose points are all kept but not played (see `automation`). Rebar keeps automatic lifts in `pedal_lifts`, and the pedal releases at the performed occurrence end. Unset the section field to follow the chart and bars throughout.
- **Instrument, bank and channel**: each track's instrument name (a meta event a DAW shows), its bank select (CC0, CC32) and program change, and its tuning and bend range as registered parameters; the first drum track on channel 10, other tracks on their own channels.

These are ordinary MIDI data; the person can change or delete them in a DAW.
