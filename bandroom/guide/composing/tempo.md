# Tempo

The song starts at the tempo it was created with. `set_tempo` takes the whole list of changes, in time order:

```json set_tempo
{"tempo_map": [{"bar": 9, "bpm": 76}, {"bar": 15, "bpm": 76}, {"bar": 17, "bpm": 58, "ramp": true}]}
```

| Field | Meaning |
|---|---|
| `bar` | The bar, counted over the whole song from 1 (not within a section). |
| `beat` | Optional whole number, default 1. |
| `tick` | Optional, default 0: ticks after the beat, for a change between beats. A quarter note is 480 ticks; the tick stays inside the beat (0–479 for a quarter-note beat). |
| `bpm` | Quarter notes per minute, any a MIDI file can hold (about 3.58 to 60,000,000). Decimals allowed. |
| `ramp` | Optional. `true`: the tempo moves here gradually from the change before it. Without it the tempo jumps here. |

- `set_tempo` replaces the changes on the song's bars; an empty list removes them. Changes kept on bars or beats the song no longer has stay (see `song_info`). Read the current `tempo_map` with `get_state` (`detail="song"`) first and send back everything you want to keep.
- A change on bar 1 replaces the starting tempo.
- **Tempo changes stay on their bars.** When `set_structure` adds, removes or resizes sections, they do not move with the music; its result says so in `tempo_warning`. Send the tempo changes again for the new bar numbers (with `set_tempo`, or as `tempo_map` in the same `set_structure` call).
- `get_state` shows the starting `bpm` and the song's length in `seconds`; with `detail="song"`, also `tempo_map`.

## Gradual changes

- **A gradual change needs a starting point.** A ramp runs from the change before it. For a ritardando over bars 15–16, put a plain change at bar 15 with the current tempo, then the slower tempo with `ramp` where it should be reached. Without the first one the slowing begins at the previous change, possibly at bar 1.
- **Slowing down to the end of the song.** The arrival may sit on the bar after the last one, beat 1: in a 16-bar song, `{"bar": 17, "bpm": 58, "ramp": true}` slows through to the final bar line. Only a change with `ramp` may be placed there.
- **Back to tempo after a ritardando.** Put a plain change at the same position as the arrival: `{"bar": 9, "bpm": 60, "ramp": true}, {"bar": 9, "bpm": 76}` slows into bar 9 and bar 9 starts at 76. Otherwise no two changes may share a position.
- **Fermata.** To hold a note longer than written, dip the tempo around it: a ramp down into the note, a plain change back to tempo after it. Every track waits together.

## Typical amounts

- Ending ritardando: down to 70–80% of the tempo over the last 2–4 bars.
- Easing into a new section: 3–6 bpm slower over the last bar, then back.
- A chorus slightly faster than the verse: 2–4 bpm.
