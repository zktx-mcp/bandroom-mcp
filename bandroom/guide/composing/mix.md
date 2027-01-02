# The mix: volume, pan and effects

Balance instrument tracks and rendered vocal tracks across the song. An instrument's starting levels and its automation can both affect the result. A vocal track has its own volume, pan and effect sends, independent of the instrument track that guides it.

## Mixing in the studio

In **Track**, a name focuses a track. In **Mix**, the person clicks names to pick or drop tracks. Shift+click picks a range. Cmd/Ctrl+Shift+click adds a range. If nothing is picked when Mix opens, it starts with the focused track. Returning to Track with one track picked focuses it. These picks never specify bars. `get_selection` reads the marked tracks and bars. Ask which tracks the person means if only the Mix picks would tell you. In either view the padlock changes the track’s AI edit lock, and the speaker changes its mute. Both leave the selection alone.

- One track, instrument or vocal, offers volume and pan, and behind **FX sends** its reverb, chorus and delay sends. A line under the sends says which of the song's effects each one reaches where the playhead is, or that it reaches nothing.
- Several tracks of either kind in any combination offer **Linked volume**. The slider or a picked row's volume scales the levels from when the parts were picked. Changing the Mix picks or receiving a different volume from another edit resets those bases. Levels round to integers, with a minimum of 1 for positive results. A factor of zero takes the group to zero. Parts starting at zero stay there and cannot drive the group. Raising the group stops when its highest reaches 127.
- Base levels apply across the song. Moving them leaves written curves intact. During playback a track's level previews where its base controls the result. If the song sends raw `system_exclusive` bytes (`data`), instrument levels are heard after release. Vocal levels still preview. A named reset alone does not impose that limit.
- A change saved on release is one `mix_set` edit for all affected parts, including locked tracks. Escape during the adjustment cancels. Only the person has this operation. Read the relevant levels again before editing. Mutes are saved separately and never change the mix.

## Editing through MCP

Only the main agent can change an existing track's mix with `set_track`, and only on a track it owns, instrument or vocal. A vocal track takes the same five levels; give only the ones to change, `null` returns one to its default (volume 100, pan 64, reverb 40, chorus 0, delay 0). Its words, fit, voice choices and kept render stay as they are. Check the saved balance with `listen`.

## Track settings

Each track, instrument or vocal, has five mix settings: volume, pan, and the reverb, chorus and delay sends. `create_track` and `set_track` take them as `mix`. This is a `set_track` call; `create_track` also needs an `instrument` for an instrument track, or `kind: "vocal"` and no `instrument` for a vocal one:

```json set_track
{"track": "Strings", "mix": {"volume": 78, "pan": 40, "reverb": 85, "chorus": 20}}
```

| Setting | Values | Meaning |
|---|---|---|
| `volume` | 0–127 | The track's volume in the song. Balance the tracks with this; shape phrases with velocity and expression. |
| `pan` | 0–127 | 0 far left, 64 center, 127 far right. A vocal track is fully left from 32 down and fully right from 96 up, as an instrument is unless its soundfont or its own settings also place it; levels between are the places on the way. Panning can separate instruments in the same register. |
| `reverb` | 0–127 | How much of the track goes to the reverb. A drier track can sound closer. |
| `chorus` | 0–127 | Chorus send: widens guitars, electric pianos and pads. 0 unless you set it. |
| `delay` | 0–127 | Delay send: echoes for a lead, a guitar or a synth line. 0 unless you set it. |

- The `mix` read fills in defaults for settings you leave out. An instrument track takes the instrument's: for a sound chosen from a General MIDI soundfont that of its family (for example: bass centered with almost no reverb, guitar to the left, cello to the right, strings and choirs with more reverb), for a drum kit the drums' own, and for any other sound volume 100, pan 64 and reverb 40 (see `instruments`). A vocal track has the defaults above, never its guide's levels. `get_state` with `detail="track"` shows a track's `mix` settings, each its own or the default, and lists as `own_mix` those the track sets itself. An omitted chorus or delay send reads as 0 in `mix`; one set to 0 is also in `own_mix`. For an instrument track, `detail="performed"` shows what the synthesizer holds, curves included, and a send set to 0 also writes its controller message. A vocal track's mix writes no MIDI message: it is heard in Play, `listen` and `export_wav`, and no MIDI or RMIDI file has it.
- Each track keeps its own levels, and a channel has one of each: what the tracks that share it hear is the level sent last there, whichever track sent it. So changing one track's level can change them all, or nothing where a later track sends its own; no other track's written level moves. For imported parts and tracks with `instrument_at_start: false`, `unsent_mix` lists the levels shown in `mix` that the track omits from its starting messages. The channel keeps whatever level it has until a message changes it. A track's `setup_channels` get its mix too (see `channel`).
- With `set_track`, give only the mix settings to change. A `null` value removes the explicit setting. Whether a default goes out depends on the track’s setup below. A call that would change nothing is refused with `NO_CHANGE`.
- These are the starting values for the whole song. For a mix setting that changes during a section, write a `volume`, `pan`, `reverb`, `chorus` or `delay` curve in the clip. Its last value goes on into the next sections, so end it with the value they should have. A vocal track has no clips, so its five levels hold for the whole song. The song's effects can still change during it (see `effects`), for every track that sends to them.
- `pan` here is a number, the base of the whole song. On an instrument track, to place each note at random, from the first note or from a place on, set the part's `pan` to `random` (see Random pan in `channel`, which says what ends it).
- An instrument track also takes `bend_range` beside `mix`; a vocal track has none. It (semitones, from 0 to 127.99; a fraction is sent as cents, so at most two decimals) is how far the track's pitch bends reach. `detail="track"` shows it only where the track gives one. A track that gives none sends none and has 2, or what another track on its channel gives; giving 2 sends it, which counts on a shared channel. `unset: ["bend_range"]` takes it away. Widen it for slides and dives; it cannot be made narrower than a bend already written on the track, by a new number or by `unset`. A `settings` entry changes it during the song (see `channel`, with the track's tuning).

## The song's effects

Every track's `reverb`, `chorus` and `delay` sends go into one reverb, one chorus and one delay for the whole song. `set_effects` chooses them and sets the song's equalizer, which shapes the instrument tracks only.

- A vocal track sends into the same effects as the instruments, whether an instrument plays or not. Its saved audio stays dry: what it sends is mixed in Play, `listen` and `export_wav`, so a change of its mix or of the effects needs no new render. The equalizer, the insertion effects and a part's own settings do not shape it.
- The same send number sends the same share of a vocal track as of an instrument whose sends nothing else sets: at 127 about a fifth goes to the reverb or the chorus, and all of it to the delay. The soundfont, an NRPN or a drum's own send can change an instrument's share, and an insertion effect replaces it (see `effects`). A sound's own character also decides how wet it seems, so judge the balance by listening.
- When the sends alone leave the reverb or chorus too subtle, two settings of the song reach further. `reverb_gain` and `chorus_gain` multiply what the instrument and vocal tracks send, and what a soundfont sends by itself at a send of 0, but not what a GS insertion effect sends on. Each is a value to set, not a step: `set_song_info` with `{"synthesizer": {"reverb_gain": 2}}` sends twice as much as the starting 1 does (see `song_info`). The effect's own `level` below (in XG its `return`, see `effects`) sets how loud everything sent to it comes back. Both change the other tracks too: read the value held now in `detail="performed"` first, and compare with `listen` before and after.
- `detail="performed"` says which effect each send reaches, as `reverb send reaches`, `chorus send reaches` and `delay send reaches` (see `performed`). An insertion effect changes this for the instrument track that goes through it (see `effects`).
- Muting a track stops what it sends; what the effects already hold of it rings out.

The reverb, chorus, delay and equalizer play unless the song chooses the XG system, which has effects of its own; those, the insertion effects and effects that change during the song are in `effects`.

```json set_effects
{"reverb": {"type": "hall1", "time": 90, "level": 70}, "chorus": {"type": "chorus2", "level": 50}}
```

Reverb:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `room1` `room2` `room3` `hall1` `hall2` `plate` `delay` `panning_delay` `spessa1` | The space. Rooms are small and close, halls large, plate is bright and dense. `delay` and `panning_delay` are echoes rather than a room. `spessa1` is the studio synthesizer's own ninth, `hall2` with another algorithm: no file carries that choice, see below. |
| `time` | 0–127 | How long the tail rings; in the studio's synthesizer a room, hall or plate grows no longer from 108. Each type has its own: room1 80, room2 56, room3 72, hall1 72, hall2 64, plate 88. With `delay` (32) and `panning_delay` (64) it is the echo's time, 3.5 ms a number, 445 ms at 127. |
| `level` | 0–127 | How loud the reverb returns overall. Every type starts at 64. |
| `damping` | 0–7 | How much of the highs are removed before the reverb; higher is darker and softer. Room1 3, room2 and hall1 4, the others 0. |
| `pre_delay` | 0–127 | A gap in ms before the reverb starts, which keeps the dry sound clear in front of a long tail. |
| `character` | 0–7 | The reverb's algorithm, numbered as the eight GS types from `room1` (0) to `panning_delay` (7); the type sets it. Set beside `spessa1`, it takes that type's own algorithm away. |
| `delay_feedback` | 0–127 | How often the echoes of `delay` and `panning_delay` repeat; in the studio's synthesizer no more from 95. |

Chorus:

| Setting | Values | Meaning |
|---|---|---|
| `type` | `chorus1` `chorus2` `chorus3` `chorus4` `feedback_chorus` `flanger` `short_delay` `short_delay_feedback` | Chorus 1–4 go from light to deep. |
| `level` | 0–127 | How loud the chorus returns. Every type starts at 64. |
| `rate`, `depth` | 0–127 | How fast and how far the pitch wavers: 0.12 Hz a number (15.5 at 127), and up to 20 ms of swing. |
| `feedback`, `delay` | 0–127 | Feedback makes it more metallic; delay sets the offset of the doubled sound, 0.19 ms a number (23.8 at 127). |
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

Equalizer, one for all the instrument tracks:

| Setting | Values | Meaning |
|---|---|---|
| `low_frequency` | `200` or `400` | Where the low shelf works, in Hz. |
| `low_gain` | −12 to 12 | dB added below it; 0 is flat. |
| `high_frequency` | `3000` or `6000` | Where the high shelf works, in Hz. |
| `high_gain` | −12 to 12 | dB added above it. |

- Changing an effect type keeps your explicit settings. For instance, after you set `time: 90` and switch to `plate`, the MIDI still sends `time: 90` after the type. Give `null` for an individual setting to remove that override.
- Give only what should change. `unset: ["reverb"]` (or any other effect's name) removes the stored settings for that effect before applying new ones from the same call. Passing `reverb: null` alone does not clear it.
- A call that would change nothing is refused with `NO_CHANGE`.
- Read `get_state` with `detail="song"` for the settings you wrote. Read `detail="performed"` for available values after the synthesizer processes messages, including events at the start of the requested bar. The studio draws the same series for `gsReverb`, `gsChorus`, `gsDelay` and `gsEq`. See `performed`.
- The track sends and the song’s effect settings are separate. Check the held values after a reset and see `channel` for the track’s `gs.eq` setting.
- The settings travel in the MIDI file as Roland GS messages. A synthesizer that does not follow GS uses its own effects instead.
- An instrument track's pan and sends are in a MIDI or RMIDI file as the same numbers, but another player may answer them differently, even with the same soundfont: it may need a pan further from 64 to reach the side, or send more or less to its reverb and chorus at the same number. Listen to the file in the player it is meant for and adjust it there if needed. The WAV file holds the studio's own sound.
- GS has no message for `spessa1`. The studio, `listen` and the WAV file play it; a MIDI or RMIDI file has the reverb's other settings without that type, so it plays them on the reverb it had before (`hall2` at the start), and `export_midi` lists `reverb.type` in `not_in_file`. Where the file must sound alike, choose one of the eight.

## Ways to compare a mix

- **Space.** Compare a small room or plate with a hall using a longer `time`. A shared change affects every track that sends to that effect.
- **Depth.** To move just one part farther back, try increasing its `reverb` send if it reaches the effect. For example, you could keep a lead dry and give the strings a longer sense of space.
- **Width.** One option is to keep bass and lead near the center and spread other parts left and right.
- **Level.** Use `volume` for a base level change. Velocity can also change a note's tone and attack.
- A drum track given no channel takes a free one (channel 10 first), so its mix is heard as its own. One you put on a channel another track uses shares what is heard there (see Track settings above).

## What the export adds by itself

MIDI export and Studio playback use the same opening messages on the track’s channel and its `setup_channels`. A track with `instrument_at_start: false` skips the starting instrument and default mix. Explicit mix levels and tuning still apply.

An imported part has a `file_track` and sends only explicit mix levels at setup, even if you enable its starting instrument. Check `own_mix` and `unsent_mix` in track detail. Use `detail="performed"` with `track` and `bars` to compare `sent.messages` with the levels the receiver holds. Written controllers and other tracks on the channel can change the result.

- **Starting mix**. On a track made with `create_track` that sends its starting instrument, the default mix supplies volume (CC7), pan (CC10) and reverb send (CC91). The initial mix sends chorus (CC93) and delay (CC94) when set. Automation can also send these controllers.
- **Instrument and channel**. The starting instrument sends bank selects (CC0, CC32) and a program change. See `channel` for bend range and `tools` for channel allocation and the names you can write yourself.

The export adds no sustain pedal. Write one where you need it. A section's end or start restores no value (see `automation`). These are ordinary MIDI data; the person can change or delete them in a DAW.
