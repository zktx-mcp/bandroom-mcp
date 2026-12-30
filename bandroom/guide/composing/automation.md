# Automation: dynamics, vibrato, bends

What changes while notes sound: loudness inside a phrase, vibrato, pitch slides, pedals, tone. Write automation in the instrument clip with its notes (see `tools`). A guide’s curves are its own: `write_expression` is what writes them, or anything else, onto the vocal track that follows it (see `expression`).

A note's velocity is fixed when it starts. Give a curve a few points and the export fills in between them.

```json write_clips clip
{"section": "A", "kind": "notes",
 "notes": [{"position": "1:1:0", "pitch": "C3", "duration": 1900, "velocity": 64}],
 "controllers": [
   {"controller": "expression", "points": [["1:1:0", 50], ["1:4:0", 112], ["2:1:0", 90]], "shape": "smooth"},
   {"controller": "modulation", "points": [["1:1:0", 0], ["1:2:240", 0], ["1:4:0", 60]]}],
 "bend": [{"points": [["1:1:0", -0.5], ["1:1:90", 0]]}],
 "pressure": [{"points": [["1:3:0", 0], ["1:4:0", 90]]}]}
```

| Field | Meaning |
|---|---|
| `controllers` | A list of curves, one per controller. `controller` is a name or a controller number 0–127. Values are whole numbers 0–127. |
| `bend` | Pitch bend: a list of curves, one for each channel it bends, in semitones (decimals allowed), within the bend range: ±2 unless the track sets `bend_range` (see `mix`), or the one in force where the bend plays, which a `settings` entry or a reset message changes (see `channel`). |
| `pressure` | Channel pressure (aftertouch): a list of curves, one for each channel, whole numbers 0–127: pressing harder into every key at once. It changes the sound only where the sound uses it. |
| `key_pressure` | Polyphonic key pressure, on one key: a list of curves, one per `pitch` (a note name or number, a drum number on a drum track), whole numbers 0–127. Like channel pressure, it changes the sound only where the sound uses it. |
| `key_bend` | The bend of one key alone: a list of curves, one per `pitch`, in semitones within the track's bend range like `bend`. Only the studio's synthesizer plays it (see One key's bend below). |
| `parameters` | NRPN values (non-registered parameters): a list of curves, one per `nrpn`, each with an optional `fine` (see below). |
| `points` | `[position, value]` pairs in any input order, positions as for notes. Points play in time order. At a tied tick the first value defines the approach and the last defines the value and outgoing shape. A third item, `[position, value, shape]`, sets the shape of the move from that point to the next. A fourth, `[position, value, shape, tick_order]` (shape may be `null`), sets when the point is sent among everything the track sends at its tick (see Order at one tick in `channel`): with 1 it goes after the note starts there. |
| `shape` | How values move between points: `linear` (default), `step` (hold until the next point), `smooth` (ease in and out). The curve's `shape` applies to every point that does not give its own. |
| `channel`, `port` | Optional, on any curve: the channel it moves, 1–16, and its port, 1–256, when that is another. Left out, the curve moves the track's own channel (see Ports and channels in `channel`). |

A curve that rises smoothly, holds, then drops at once: `{"controller": "expression", "points": [["1:1:0", 40, "smooth"], ["1:3:0", 100, "step"], ["2:1:0", 60]]}`: the `step` on the last high point holds 100 until the drop.

Controller names:

| Name | What it does |
|---|---|
| `expression` (11) | Loudness inside a phrase: crescendo and decrescendo on held notes, swells. Use this for dynamics over time and leave `volume` for the track's level. |
| `modulation` (1) | For delayed vibrato on a sound that responds to modulation, you can start at 0 and raise it during a held note. |
| `sustain` (64) | Sustain pedal, 127 down and 0 up. Use `step` for distinct changes. Pedalling is optional. A chord or sound choice adds none. |
| `soft` (67), `sostenuto` (66) | The other piano pedals. |
| `brightness` (74), `resonance` (71) | Filter cutoff (darker below 64, brighter above) and resonance. |
| `attack` (73), `release` (72), `decay` (75) | Envelope: below 64 faster, above 64 slower. A slower attack softens entries. |
| `vibrato_rate` (76), `vibrato_depth` (77), `vibrato_delay` (78) | Vibrato character; 64 is the instrument's own. |
| `portamento` (65), `portamento_time` (5) | Glide between notes: switch on (127) and set the time. |
| `legato` (68) | With the legato footswitch on (127), a melodic part continues a sounding note without a new attack if the next key arrives before you release the first. Off (0) restores the previous mode. The switch alone cannot choose among several sounding keys held down together. |
| `volume` (7), `pan` (10), `reverb` (91), `chorus` (93), `delay` (94) | Volume, pan and effect sends, when they must change during a section. |
| `breath` (2) | Breath controller. Some expressive sounds need CC2 by the first attack. See the guide instrument example in `expression`. |

Any other controller number may be used, except the reserved ones, which the export writes from proper settings: bank select (0, 32) comes with the instrument (see `instruments`); data entry and parameter numbers (6, 38, 96–101) carry the track's tuning and bend range (see `channel`) and the clip's `parameters`; channel mode messages (120–127) are the track's `mode_messages` (see `channel`). To send one of the first two kinds by itself, exactly where you want it, use the track's `channel_messages` (see `channel`).

Portamento control (84) sets the starting pitch for the next note's glide, even with portamento (65) off. Set `portamento_time` above zero to glide between different pitches. On a melodic part, a sounding held note on the named key continues into the new note. If that key is silent, legato can still continue the sounding note from the commanded pitch. The new key's release then controls the note.

Controller 84 is sent only at its points and where it moves between them in the bars that play, and never at the section's end. The next Note On uses up the command. A system reset also drops it. The controller value in `detail="performed"` can stay after the command is used, so it does not say a command is waiting.

How curves behave:

- **A value holds until something else is written, also in the sections after.** Nothing returns it at a section's end, at a rest or at the next section's start: a bend, a pedal or a crescendo's last level goes on. Write the value the next passage needs, such as a last point of 0 for a bend or a point at `1:1:0` in the next clip.
- At the song's start a track sends its mix (`volume`, `pan`, `reverb`, `chorus`, `delay`). With `instrument_at_start: false`, it sends only mix levels set explicitly. Other controllers, bend and pressure start as the synthesizer has them unless a message sets them. A curve of one of the mix levels that starts at the song's first tick takes that level's place, unless a note that starts there goes out between the mix and the curve's first point: then both are sent, and that note starts at the mix's level. A note with a negative `tick_order` there can go out before the mix and the curve, and starts at the level the synthesizer starts with (see Order at one tick in `channel`). The mix is not sent again later: a `volume` or `pan` curve's last value stands until you write another.
- A curve is drawn on the section's written bars, with every point it keeps. Points left past the end when a section plays fewer bars stay (listed in `not_played`) and still shape the curve: a move toward one goes on toward it up to where the playing stops, and a point exactly at the section's end is reached there when the curve moves to it from an earlier point. After a `step` it is not: the held value stays. To take such points away, `unset` the field (see below).
- **Values move between every two neighbouring points.** To hold a value and change it later, repeat it just before the change. A scoop at bar 7 after two quiet bars is `[["5:4:80", 0], ["7:2:470", 0], ["7:3:0", -0.4], ["7:3:100", 0]]`; without the second point the pitch would drift flat across both bars. The same goes for vibrato that should stay at 0 between long notes.
- Every point is sent where it plays, even one repeating the value before it (it restores a value a reset changed); values between points are sent only where they change.
- Bend, pressure and controllers act on the whole channel they go to. If two notes sound together on it, both follow a pitch bend, and so do the notes of another track that shares the channel. Key pressure and key bend act on the notes of their pitch only. For notes of one chord that bend apart, give them a channel each and a `bend` curve for each (see Ports and channels in `channel`).
- Bends are written in semitones. Where the bend range changes while a bend stands, the bend is sent again in the new range, so its pitch stays. No other value is ever sent again for you.
- A point of a `pan` curve ends a part `pan` such as `random` given earlier (see Random pan in `channel`).
- Read `detail="performed"` to check the values the synthesizer reports. A reset or an instrument change can affect them even if the written curve repeats the same value.
- One curve per controller, per pitch and per NRPN for each channel in a clip, and one `bend` and one `pressure` for each. Points you write must be inside the bars the section plays, before its end.
- The field names are exactly `controllers`, `bend`, `pressure`, `key_pressure`, `key_bend` and `parameters`, each a list of curves. A clip with any other field, such as `controller` or `expression` at the top level, is refused. After writing, the result's `automation` lists the clip's curves that send something where the section plays.
- Controllers act as the sound, track settings and receiver allow: a kit may ignore some.

### Part of a move

A copy of a range of bars (`copy_bars`, see `structure`) that cuts a curve between two points holds the part inside as an object among the points, a cut move:

```json write_clips clip.controllers
[{"controller": "expression", "points": [{"position": "1:1:0", "from": [-960, 40], "to": [960, 100], "ticks": 480, "shape": "smooth"}, ["2:1:0", 80]]}]
```

`from` is where the move started and `to` where it was going, each as `[ticks from the position, value]`, and `ticks` is how much of it plays from the position on. Its last value then holds. It has no value of its own: the one at the position is on the move's line. You may write or edit one like any point, with `shape` and `tick_order`, or put ordinary points in its place.

## One key's bend

`key_bend` bends one note of a chord while the others hold, as a guitar or a pedal steel does:

```json write_clips clip.key_bend
[{"pitch": "E4", "points": [["1:1:0", 0], ["1:3:0", 1]], "shape": "smooth"}]
```

- `pitch` is the pitch of the written note, not where the bend goes. The bend acts on every note of that key on its channel, and on nothing else.
- It holds until the next value of its curve. **Any bend of the whole channel ends every key's own**, whichever track sends it: each value of a `bend` curve, a `pitch_bend` of `channel_messages`, `reset_all_controllers`, and a system reset. It also holds past the section, so end it with a point of 0 when the key should be itself again. On one tick the track's bend comes first, then the keys'. In a clip that uses both, keep the points of `bend` out of the bars where a key bends.
- No MIDI message carries it. The studio, `listen` and the WAV file play it; the MIDI file has the notes without it, and `export_midi` says so in `not_in_file`. For the file, give the bent note and a `bend` curve another `channel`, one of the track's `setup_channels` (see Ports and channels in `channel`). It is not always the same sound: the two channels no longer share one part's pedal, effects and controllers, so write those curves for both.

## NRPN parameters

Synthesizers offer settings beyond the controllers as NRPNs: each is two numbers, `[MSB, LSB]` (sent as CC99 and CC98), and a value (the data entry, CC6). A clip's `parameters` holds their curves:

```json write_clips clip.parameters
[{"nrpn": [1, 32], "points": [["1:1:0", 64], ["2:1:0", 100]]}, {"nrpn": [26, 38], "points": [["1:1:0", 90]]}]
```

- Values are 0 up to `127.9921875`: the whole part is the data entry MSB, a fraction adds the LSB (CC38) in 128ths: `64.5` is MSB 64, LSB 64. How they are sent depends on the NRPN. A SoundFont generator NRPN, `[120, 0]` up to `[120, 99]`, sends the LSB for every value (0 for a whole value) before the MSB, as the SoundFont specification asks. Every other NRPN sends the MSB, then the LSB, and a curve with no fraction anywhere sends the MSB only, its filled-in values rounded to whole ones. `"fine": true` on the curve sends the LSB with every value all the same: write it where the values between two whole points should move in 128ths. A copy of some bars of a curve with a fraction carries it.
- Each value selects its NRPN again, so curves of several NRPNs may run at once. `[127, 127]` selects none and cannot be written.
- A parameter's value goes on into the next sections, as every other. The synthesizer decides what it keeps, for example when an instrument is selected. Give a point at `1:1:0` in every clip where the value matters.
- What an NRPN does depends on the synthesizer. Below are the Roland GS ones; the performed read shows the values the studio's synthesizer holds for them (see `performed`). The part ones (`[1, n]`) take 64 as "as the sound is", except the vibrato ones while the song's `custom_vibrato` is on (see `song_info`): there 64 leaves that vibrato as it was. The drum ones (`[24, n]` to `[31, n]`) set an absolute value: level and sends 0–127 (a drum's level starts at 120), pan 64 for the center, pitch 64 for as it is.

| `nrpn` | What it changes |
|---|---|
| `[1, 8]`, `[1, 9]`, `[1, 10]` | Vibrato rate, depth, delay |
| `[1, 32]`, `[1, 33]` | Filter cutoff (brightness) and resonance |
| `[1, 99]`, `[1, 100]`, `[1, 102]` | Envelope attack, decay, release |
| `[24, n]`, `[25, n]` | Drum note *n*: coarse pitch and fine pitch (cents) |
| `[26, n]`, `[28, n]`, `[29, n]`, `[30, n]`, `[31, n]` | Drum note *n*: level, pan, reverb, chorus and delay send |
| `[120, n]` | SoundFont generator *n* of the track's sound: its envelopes, filter, LFOs, tuning and sends, moved from where the sound has them |
| `[127, n]` | 27 of the same generators, set to a value of their own |

The drum ones are the way to set one drum's level, pan or pitch in a kit: `[26, 42]` is the closed hi-hat's level.

**Generators** reach what no controller does, such as the filter envelope or the second LFO. `get_guide(block="generators")` lists every one the studio's synthesizer moves, with its `nrpn`, its unit and `per_1`, how far each 1 from 64 moves it. 64 leaves the sound as the soundfont has it: generator `[120, 8]` is the filter cutoff in cents, and a value above 64 opens it. A value adds to the sound's own, so the same value may do much in one instrument and nothing audible in another; `listen`. Those marked `only_here` are this synthesizer's own.

Where the result must be the same whatever the instrument is, 27 of them have a `set` in that list: the NRPN `[127, n]` of the Sound Blaster AWE32, which puts a value of its own in place of the sound's. Its `value` says what to write: an attack of 100 ms is `64 + 100 / 128`, so `{"nrpn": [127, 11], "points": [["1:1:0", 64.78125]]}`. The filter, the tuning and an LFO's rate and depth change notes already sounding; envelopes, delays and sends act on the notes that start after. It holds until a system reset, and `[120, n]` still adds to it.

NRPNs work in GS and XG. In General MIDI 1 and 2 (`gm_on`, `gm2_on`) the synthesizer ignores them all. In General MIDI 2 a drum's pitch, level, pan and sends are set with `drum_keys` instead (see `channel`). A drum's coarse pitch moves by half a semitone for each 1 in GS and by a semitone in XG, or in a kit chosen with `bank_lsb` 1.

## Reading and changing automation

To change, delete, move or copy single points, use `patch_midi` (see `editing`): every other point stays as it is. To rewrite a clip, read `get_state` with `detail="clip"` for the complete stored clip. Edit it and send the whole clip back with `write_clips`. Omitting curves removes their playing points. You edit the points the section plays, including their order at a shared tick. Points kept beyond the section stay as they were kept. Each one you send back as read marks a place in its curve. The curve's kept points fill those places in their stored order, the first kept point in the first place whichever one you sent there, and the kept points left after the places are filled go after the curve's points, still in their stored order. A kept point keeps the shape it had.

To take a whole field away, every curve in it and their kept points included, add `unset` to the clip with any of `controllers`, `key_pressure`, `key_bend`, `parameters`, `bend` and `pressure`: `{"section": "A", "kind": "notes", "notes": [...], "unset": ["controllers"]}`. A field cannot be given and unset in one clip.

The studio draws the selected held values as lines below the piano roll. A constant value is a flat line. The lines use the names from the performed read. For example, a GS NRPN can affect `brightness` or `drum 42 level`. To find which input produced a value, read `detail="performed"` with `track`: each message names the written item it comes from (see `performed`).
