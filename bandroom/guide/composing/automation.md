# Automation: dynamics, vibrato, bends

What changes while notes sound: loudness inside a phrase, vibrato, pitch slides, pedals, tone. Written in the same clip as the notes (see `tools` for notes).

A note's velocity is fixed when it starts. Everything that changes while notes sound is written as a curve in the same clip: give a few points and the export fills in between them.

```json
{"section": "A", "kind": "notes",
 "notes": [{"position": "1:1:0", "pitch": "C3", "duration": 1900, "velocity": 64}],
 "controllers": [
   {"controller": "expression", "points": [["1:1:0", 50], ["1:4:0", 112], ["2:1:0", 90]], "shape": "smooth"},
   {"controller": "modulation", "points": [["1:1:0", 0], ["1:2:240", 0], ["1:4:0", 60]]}],
 "bend": {"points": [["1:1:0", -0.5], ["1:1:90", 0]]},
 "pressure": {"points": [["1:3:0", 0], ["1:4:0", 90]]}}
```

| Field | Meaning |
|---|---|
| `controllers` | A list of curves, one per controller. `controller` is a name or a controller number 0–127. Values are whole numbers 0–127. |
| `bend` | Pitch bend in semitones (decimals allowed), within the track's bend range: ±2 unless the track sets `bend_range` (see `mix`). |
| `pressure` | Channel pressure (aftertouch), whole numbers 0–127. |
| `points` | `[position, value]` pairs in time order, positions as for notes. |
| `shape` | How values move between points: `linear` (default), `step` (hold until the next point), `smooth` (ease in and out). |

Controller names:

| Name | What it does |
|---|---|
| `expression` (11) | Loudness inside a phrase: crescendo and decrescendo on held notes, swells. Use this for dynamics over time and leave `volume` for the track's level. |
| `modulation` (1) | Vibrato depth. Keep it at 0 as a long note starts and raise it later for a natural, delayed vibrato. |
| `sustain` (64) | Sustain pedal: 127 down, 0 up. Use `step`. Writing it turns off the automatic piano pedal for that clip. |
| `soft` (67), `sostenuto` (66) | The other piano pedals. |
| `brightness` (74), `resonance` (71) | Tone: darker below 64, brighter above. |
| `attack` (73), `release` (72), `decay` (75) | Envelope: below 64 faster, above 64 slower. A slower attack softens entries. |
| `vibrato_rate` (76), `vibrato_depth` (77), `vibrato_delay` (78) | Vibrato character; 64 is the instrument's own. |
| `portamento` (65), `portamento_time` (5), `legato` (68) | Glide between notes: switch on (127) and set the time. |
| `volume` (7), `pan` (10), `reverb` (91), `chorus` (93) | Volume, pan and effect sends, when they must change during a section. |
| `breath` (2) | Breath controller, for instruments that respond to it. |

Any other controller number may be used, except the reserved ones: bank select (0, 32), data entry and parameter numbers (6, 38, 96–101; the export sets the bend range with them) and channel-mode messages (120–127).

How curves behave:

- The last value holds until the section ends.
- **Values move between every two neighbouring points.** To hold a value and change it later, repeat it just before the change. A scoop at bar 7 after two quiet bars is `[["5:4:80", 0], ["7:2:470", 0], ["7:3:0", -0.4], ["7:3:100", 0]]`; without the second point the pitch would drift flat across both bars. The same goes for vibrato that should stay at 0 between long notes.
- Bend, pressure and controllers act on the whole track. When legato notes overlap, the tail of the first is bent with the second.
- **Every section starts clean.** At the start of every section, whether or not the track plays in it, every controller the track uses anywhere goes back to its default (the track's mix level for volume, pan, reverb and chorus; 127 for expression; 64 for controllers 71–78; 0 for the rest), bend returns to 0 and pressure to 0. A clip that wants another starting value puts a point on `1:1:0`. So a clip sounds the same wherever and however often its section plays, and you can reason about one clip at a time.
- Before a curve's first point, the controller stays at that default.
- One curve per controller in a clip. Points must be inside the section, before its end.
- The field names are exactly `controllers` (a list), `bend` and `pressure` (one object each). A clip with any other field, such as `controller` or `expression` at the top level, is refused. After writing, the result's `automation` lists what the clip carries.
- How well a controller works depends on the instrument's sound; expression, modulation, sustain and pitch bend work on all of them.

## Reading and changing automation

`get_state` with `detail="clip"` returns the clip exactly as written, curves included. Change it and send the whole clip back with `write_clips`; a clip written without its curves loses them.

The person sees a track's curves under its piano roll in the studio, with the automatic pedal among them, so you can point at them ("the expression line in bars 5-8").
