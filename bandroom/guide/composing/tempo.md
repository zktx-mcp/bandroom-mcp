# Tempo and key

Write the song's starting `bpm` and `key` with `set_song_info`. Give a section its own `bpm` or `key` with `set_structure`. Each occurrence starts from its section or song values. To carry an exit tempo or modulation into the next occurrence, set that continuation explicitly.

```json set_structure occurrence_settings
[{"occurrence": {"last": "Outro"}, "tempo_map": [{"bar": 5, "bpm": 96}, {"bar": 9, "bpm": 60, "ramp": true}],
  "key_changes": [{"bar": 6, "beat": 2, "key": "D"}]}]
```

- Put `tempo_map` and `key_changes` in an occurrence's settings. Read the lists with `get_state` and `detail="section"`. A write replaces the playing entries and keeps entries with unavailable addresses. `unset` clears the whole list.
- Use section `bar` and, for a repeated range, optional `pass`. Use `appended_bar` for an ending extension. `beat` defaults to 1 and `tick` to 0. A ramp can reach the end of the section or appended bars by giving the corresponding bar count plus one, beat 1, tick 0 and omitting `pass`. The section end follows all passes and precedes the appended bars. Other positions are inside their bars.
- `bpm` measures quarter notes per minute. Any tempo a MIDI file holds is valid, about 3.58 through 60,000,000. A tempo change jumps to its value. With `ramp: true`, BPM moves gradually from the preceding point or from the occurrence entry. Place an explicit point where the ramp should start. At a shared tick, the ramp arrives before the following jump.
- A key change writes a key signature. Use `transpose` to shift pitches and their key signatures together. Drum pitches stay the same.
- The heading in `get_state` shows the effective opening tempo and key and the length in `seconds`. Song detail gives the stored `starting_values`.
