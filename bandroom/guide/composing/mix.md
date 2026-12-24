# The mix: volume, pan and effects

Balance instruments and rendered vocals across the song. An instrument's starting levels and its automation can both affect the result. A vocal has its own volume and pan, independent of the instrument that guides it.

## Mixing in the studio

In **Track**, a name focuses a part. In **Mix**, the person clicks names to pick or drop parts. Shift+click picks a range. Cmd/Ctrl+Shift+click adds a range. If nothing is picked when Mix opens, it starts with the focused part. Returning to Track with one part picked focuses it. These picks never specify bars. `get_selection` reads bars marked on instrument lanes. Ask which parts the person means if only the Mix picks would tell you.

- One part offers volume and pan, plus reverb, chorus and delay sends for an instrument only.
- Several instruments or vocals in any combination offer **Linked volume**. The slider or a picked row's volume scales the levels from when the parts were picked. Changing the Mix picks or receiving a different volume from another edit resets those bases. Levels round to integers, with a minimum of 1 for positive results. A factor of zero takes the group to zero. Parts starting at zero stay there and cannot drive the group. Raising the group stops when its highest reaches 127.
- Base levels apply across the song. Moving them leaves written curves intact. During playback a track's level previews where its base controls the result. If the song sends raw `system_exclusive` bytes (`data`), instrument levels are heard after release. Vocal levels still preview. A named reset alone does not impose that limit.
- A change saved on release is one `mix_set` edit for all affected parts, including locked tracks. Escape during the adjustment cancels. Only the person has this operation. Read the relevant levels again before editing. Mutes are saved separately and never change the mix.

## Editing through MCP

For an instrument, only the main agent can change an existing track's mix with `set_track`, and only on a track it owns. For a vocal, use `write_lyrics` under the ownership rules in `lyrics`. Read `get_state` with `detail="lyrics"` first. Write the whole part back, including its voice choices and current fit. For a current fit, use the melody identity from `detail="melody"` and convert the returned syllable pieces to the `[end, notes]` input in `lyrics`. If a fit is stale, do not drop or refit it just to change the mix. The person can adjust the level in Mix without rewriting the lyrics. Preserve each explicit level named in `own_mix` at its value in `mix` unless changing it. An omitted level returns to its default. Mix changes alone preserve the fit and current render. Check the saved balance with `listen` when permitted.

## Track settings

Each instrument track has five mix settings: volume, pan, and the reverb, chorus and delay sends. `create_track` and `set_track` take them as `mix` (this is a `set_track` call; `create_track` also needs `instrument`):

```json set_track
{"track": "Strings", "mix": {"volume": 78, "pan": 40, "reverb": 85, "chorus": 20}}
```

| Setting | Values | Meaning |
|---|---|---|
| `volume` | 0–127 | The track's volume in the song. Balance the tracks with this; shape phrases with velocity and expression. |
| `pan` | 0–127 | 0 far left, 64 center, 127 far right. Keep bass, kick and the lead near the center; spread the rest so instruments in the same register do not sit on top of each other. |
| `reverb` | 0–127 | How much of the track goes to the reverb: more for strings, pads and choirs, little for bass and kick. A drier track sounds closer. |
| `chorus` | 0–127 | Chorus send: widens guitars, electric pianos and pads. 0 unless you set it. |
| `delay` | 0–127 | Delay send: echoes for a lead, a guitar or a synth line. 0 unless you set it. |

- A mix setting you do not set uses the instrument's default (for example: bass centered with almost no reverb, guitar to the left, cello to the right, strings and choirs with more reverb). `get_state` with `detail="track"` shows the track's `mix` settings, each its own or the instrument's default, and `detail="performed"` what the synthesizer holds, curves included; a track's own result also lists `own_mix`, the mix settings the track sets itself. An omitted chorus or delay send reads as 0 in `mix`. Setting it explicitly to 0 also writes the controller message.
- With `set_track`, give only the mix settings to change; `null` for a setting returns it to the default. A call that would change nothing is refused with `NO_CHANGE`.
- These are the starting values for the whole song. For a mix setting that changes during a section, write a `volume`, `pan`, `reverb`, `chorus` or `delay` curve in the clip; the next occurrence starts from the mix unless a curve takes over at its start.
- `bend_range` (semitones, default 2, from 0 to 127.99; a fraction is sent as cents, so at most two decimals) is how far the track's pitch bends reach. Widen it for slides and dives; it cannot be made narrower than a bend already written on the track. The track's tuning is in `channel`.

## The song's effects

Every instrument track's `reverb`, `chorus` and `delay` sends go into one reverb, one chorus and one delay for the whole song. `set_effects` chooses them and sets the song's equalizer:

```json set_effects
{"reverb": {"type": "hall1", "time": 90, "level": 70}, "chorus": {"type": "chorus2", "level": 50}}
```

Reverb:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `room1` `room2` `room3` `hall1` `hall2` `plate` `delay` `panning_delay` | The space. Rooms are small and close, halls large, plate is bright and dense. `delay` and `panning_delay` are echoes rather than a room. |
| `time` | 0–127 | How long the tail rings. Each type has its own: room1 80, room2 56, room3 72, hall1 72, hall2 64, plate 88. |
| `level` | 0–127 | How loud the reverb returns overall. Every type starts at 64. |
| `damping` | 0–7 | How much of the highs are removed before the reverb; higher is darker and softer. Room1 3, room2 and hall1 4, the others 0. |
| `pre_delay` | 0–127 | A gap before the reverb starts, which keeps the dry sound clear in front of a long tail. |
| `character` | 0–7 | The reverb's algorithm, numbered as the types; the type sets it. |
| `delay_feedback` | 0–127 | How often the echoes of `delay` and `panning_delay` repeat. |

Chorus:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `chorus1` `chorus2` `chorus3` `chorus4` `feedback_chorus` `flanger` `short_delay` `short_delay_feedback` | Chorus 1–4 go from light to deep. |
| `level` | 0–127 | How loud the chorus returns. Every type starts at 64. |
| `rate`, `depth` | 0–127 | How fast and how far the pitch wavers. |
| `feedback`, `delay` | 0–127 | Feedback makes it more metallic; delay sets the offset of the doubled sound. |
| `damping` | 0–7 | Highs removed before the chorus. |
| `to_reverb`, `to_delay` | 0–127 | How much of the chorus goes on into the reverb and the delay. |

Delay:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `delay1` `delay2` `delay3` `delay4` `pan_delay1` `pan_delay2` `pan_delay3` `pan_delay4` `delay_to_reverb` `pan_repeat` | Plain echoes, echoes that move between left and right, echoes fed into the reverb. |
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

- Changing an effect type keeps your explicit settings. For instance, after you set `time: 90` and switch to `plate`, the MIDI still sends `time: 90` after the type. Give `null` for an individual setting to remove that override.
- Give only what should change. `unset: ["reverb"]` (or `"chorus"`, `"delay"`, `"eq"`) removes the stored settings for that effect before applying new ones from the same call. Passing `reverb: null` alone does not clear it.
- A call that would change nothing is refused with `NO_CHANGE`.
- Read `get_state` with `detail="song"` for the settings you wrote. Read `detail="performed"` for available values after the synthesizer processes messages, including events at the start of the requested bar. The studio draws the same series for `gsReverb`, `gsChorus`, `gsDelay` and `gsEq`. See `performed`.
- The track sends and the song’s effect settings are separate. Check the held values after a reset and see `channel` for the track’s `gs.eq` setting.
- The settings travel in the MIDI file as Roland GS messages. A synthesizer that does not follow GS uses its own effects instead.

## How to use it

- **One room for the song.** Pick the reverb for the style: a small room or plate for an intimate or dry sound, a hall with a longer `time` for ballads and orchestral pieces.
- **Depth comes from the sends.** More `reverb` puts an instrument further back: pads and strings far, the lead and piano nearer, bass and kick almost dry.
- **Width comes from pan.** Spread instruments that share a register to opposite sides; keep the low end and the lead in the middle.
- **Balance with `volume`, not with velocity.** Velocity also changes the tone; `volume` only the volume.
- Each drum track has its own channel and so its own mix (the first plays on channel 10).

## What the export adds by itself

You do not write these; the MIDI file and the studio's playback get them.

- **Starting mix**. Each assigned channel gets volume (CC7), pan (CC10) and reverb send (CC91). The initial mix sends chorus (CC93) and delay (CC94) when set. Automation can also send these controllers.
- **Sustain pedal (CC64)**. The starting instrument determines automatic pedalling for the track (programs 0–5 on pitched tracks). In occurrences with playable notes, the pedal lifts at bar and chord starts and returns shortly afterward. A `sustain` curve in that clip takes over. Rebar keeps automatic lifts in `pedal_lifts`. The export releases the automatic pedal at the occurrence end. Unset the section field to follow the chart and bars throughout.
- **Instrument and channel**. Assigned tracks get an instrument name, bank selects (CC0, CC32), program changes and any explicit tuning. See `channel` for bend range and `tools` for channel allocation.

These are ordinary MIDI data; the person can change or delete them in a DAW.
