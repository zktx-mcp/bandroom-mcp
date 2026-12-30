# Tempo and key

Write the song's starting `bpm` and `key` with `set_song_info`. Give a section its own, and the changes inside it, with `set_structure`:

```json set_structure sections
[{"name": "Outro", "bpm": 104, "tempo_map": [{"bar": 5, "bpm": 96}, {"bar": 9, "bpm": 60, "ramp": true}],
  "key_changes": [{"bar": 6, "beat": 2, "key": "D"}]}]
```

- `bpm` and `key` hold from the section's start. A section that writes none goes on in the tempo and key it is reached with, so a tempo or key lasts until something else is written. To go back to the first tempo after a slow section, give the next section its `bpm`. The song's own values are what the first section starts from.
- `tempo_map` and `key_changes` are whole lists of marks at a `bar` of the section, with optional `beat` (1 when left out) and `tick` (0). Read them with `get_state` and `detail="section"`. A write replaces the marks the section plays and keeps the ones it does not play now. `unset` clears the whole list. An empty list removes what plays. Give the marks in any order.
- A mark at the section's very start takes the place of its `bpm` or `key` there.
- `bpm` measures quarter notes per minute. Any tempo a MIDI file holds is valid, about 3.58 through 60,000,000. A mark jumps to its value. With `ramp: true`, the tempo moves gradually to it from the mark before it in the section, or from the section's start at the tempo it is reached with. Place a mark where the ramp should start. At a shared tick, the ramp arrives before the following jump.
- A ramp can arrive exactly at the section's end: give the bar after its last (`bars` plus one), beat 1, tick 0. Other marks are inside the bars the section plays.
- Marks are laid out on what the section has written (see `structure`). When only `bars` is lowered, a ramp toward a mark that no longer plays keeps its slope up to where the playing stops, and the next section goes on at the tempo reached there unless it sets its own. To end the slowdown at the new end instead, move the mark.
- A mark on a beat its bar does not have now is no value and no ramp target. It stays in the list and in `not_played`, and acts again when the bar has its beat.
- A copy of a range of bars (`copy_bars`) that cuts a ramp holds the part inside as a cut ramp: `{"bar": 1, "from": [-1920, 100], "to": [1920, 80], "ticks": 960}`. `from` is where the ramp started and `to` where it was going, each as [ticks from the mark, bpm], and `ticks` is how much of it plays, holding the tempo reached there. It has no `bpm`: its tempo at the mark is on the ramp's own line. You can edit it, or write an ordinary mark in its place. With `ramp: true` it is also the target of the ramp before it: at the section's end that arrival plays, and the ramp that goes on from there is kept until the section has more bars. A mark written where the cut ramp arrives is copied as a mark of its own, and a jump there comes after the arrival.
- `{"bar": 3, "bpm": 60, "ramp": true, "ticks": 0}` is a ramp's arrival with none of the ramp: 60 is sent there, before a jump at the same place, and the tempo before it holds up to there. `patch_midi` writes it where a copied range starts with an arrival and a jump at one place.
- A key change writes a key signature. Use the section's `transpose` to shift pitches and their key signatures together. Drum pitches stay the same.
- Tempo changes keep the fit between lyrics and guide notes. The saved vocal plays at its original time. A new render uses the new timing (see `singing`).
- The heading in `get_state` shows the opening tempo and key and the length in `seconds`. Song detail gives the stored `starting_values`, and `detail="performed"` the tempo and key of each bar.
