# The mix: volume, pan, reverb and chorus

Where each instrument sits and what room the song is in. Two layers: each track's own settings, and the reverb and chorus the whole song shares.

## Track settings

Each track has four mix settings: volume, pan, and the reverb and chorus sends. `create_track` and `set_track` take them as `mix` (this is a `set_track` call; `create_track` also needs `instrument`):

```json set_track
{"track": "Strings", "mix": {"volume": 78, "pan": 40, "reverb": 85, "chorus": 20}}
```

| Setting | Values | Meaning |
|---|---|---|
| `volume` | 0–127 | The track's volume in the song. Balance the tracks with this; shape phrases with velocity and expression. |
| `pan` | 0–127 | 0 far left, 64 center, 127 far right. Keep bass, kick and the lead near the center; spread the rest so instruments in the same register do not sit on top of each other. |
| `reverb` | 0–127 | How much of the track goes to the reverb: more for strings, pads and choirs, little for bass and kick. A drier track sounds closer. |
| `chorus` | 0–127 | Chorus send: widens guitars, electric pianos and pads. 0 unless you set it. |

- A mix setting you do not set uses the instrument's default (for example: bass centered with almost no reverb, guitar to the left, cello to the right, strings and choirs with more reverb). `get_state` with `detail="track"` shows a track's `mix` as it actually plays; a track's own result also lists `own_mix`, the mix settings the track sets itself.
- With `set_track`, give only the mix settings to change; `null` for a setting returns it to the default. A call that would change nothing is refused with `NO_CHANGE`.
- These are the starting values for the whole song. For a mix setting that changes during a section, write a `volume`, `pan`, `reverb` or `chorus` curve in the clip; at the next section the track returns to its mix.
- `bend_range` (semitones, default 2, from 0 to 127.99; a fraction is sent as cents, so at most two decimals) is how far the track's pitch bends reach. Widen it for slides and dives; it cannot be made narrower than a bend already written on the track. The track's tuning is in `channel`.

## The song's reverb and chorus

Every track's `reverb` and `chorus` sends go into one reverb and one chorus for the whole song. `set_effects` chooses them:

```json set_effects
{"reverb": {"type": "hall1", "time": 90, "level": 70}, "chorus": {"type": "chorus2", "level": 50}}
```

Reverb:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `room1` `room2` `room3` `hall1` `hall2` `plate` `delay` `panning_delay` | The space. Rooms are small and close, halls large (hall2 is the default), plate is bright and dense. `delay` and `panning_delay` are echoes rather than a room. |
| `time` | 0–127 | How long the tail rings. Each type has its own: room1 80, room2 56, room3 72, hall1 72, hall2 64, plate 88. |
| `level` | 0–127 | How loud the reverb returns overall. Every type starts at 64. |
| `damping` | 0–7 | How much of the highs are removed before the reverb; higher is darker and softer. Room1 3, room2 and hall1 4, the others 0. |
| `pre_delay` | 0–127 | A gap before the reverb starts, which keeps the dry sound clear in front of a long tail. |

Chorus:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `chorus1` `chorus2` `chorus3` `chorus4` `feedback_chorus` `flanger` `short_delay` `short_delay_feedback` | Chorus 1–4 go from light to deep (chorus3 is the default). |
| `level` | 0–127 | How loud the chorus returns. Every type starts at 64. |
| `rate`, `depth` | 0–127 | How fast and how far the pitch wavers. |
| `feedback`, `delay` | 0–127 | Feedback makes it more metallic; delay sets the offset of the doubled sound. |

- A type brings its own value for every setting you have not set. **Settings you set stay when you change the type**: after `time: 90`, switching to `plate` still plays with `time: 90`. Give `null` for a setting to return it to the type's own value.
- Give only what should change. `reset: ["reverb"]` (or `"chorus"`) returns the whole effect, type and settings, to the default; settings given for it in the same call are applied after the reset. Passing `reverb: null` does nothing; use `reset`.
- A call that would change nothing is refused with `NO_CHANGE`.
- `get_state` with `detail="song"` shows the type in use and the settings you made; a setting you have not made is at the type's own value above.
- A track hears no chorus until its own `chorus` send is above 0.
- The settings travel in the MIDI file as Roland GS messages. The studio plays them; another synthesizer may use its own reverb and chorus instead.

## How to use it

- **One room for the song.** Pick the reverb for the style: a small room or plate for an intimate or dry sound, a hall with a longer `time` for ballads and orchestral pieces.
- **Depth comes from the sends.** More `reverb` puts an instrument further back: pads and strings far, the lead and piano nearer, bass and kick almost dry.
- **Width comes from pan.** Spread instruments that share a register to opposite sides; keep the low end and the lead in the middle.
- **Balance with `volume`, not with velocity.** Velocity also changes the tone; `volume` only the volume.
- Each drum track has its own channel and so its own mix (the first plays on channel 10).

## What the export adds by itself

You do not write these; the MIDI file and the studio's playback get them.

- **A starting mix per instrument**: volume, pan and reverb send (CC7, CC10, CC91) for every mix setting the track does not set itself (above).
- **Sustain pedal (CC64) on acoustic and electric pianos**: lifted and pressed again at the start of every bar and at every chord change inside a bar. Write the chords, or the pedal blurs chords that change mid-bar. A clip with its own `sustain` curve gets no automatic pedal (see `automation`).
- **Instrument, bank and channel**: each track's instrument name (a meta event a DAW shows), its bank select (CC0, CC32) and program change, and its tuning and bend range as registered parameters; the first drum track on channel 10, other tracks on their own channels.

These are ordinary MIDI data; the person can change or delete them in a DAW.
