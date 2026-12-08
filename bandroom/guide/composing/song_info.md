# Title, key and time signature

`set_song_info` changes the song's title, its key and time signature at bar 1, and where in the song the time signature or the key changes. Give only what should change.

```json
{"time_sig": "4/4", "time_sig_changes": [{"bar": 9, "time_sig": "3/4"}, {"bar": 13, "time_sig": "4/4"}],
 "key_changes": [{"bar": 17, "key": "D"}]}
```

| Field | Meaning |
|---|---|
| `title` | The song's name. |
| `key` | The key at bar 1: `C`, `G`, `F#`, `Bb`, ... or minor `Am`, `F#m`, `Bbm`, ... |
| `time_sig` | The time signature at bar 1: `4/4`, `3/4`, `6/8`, `12/8`, `5/4`, ... |
| `time_sig_changes` | The whole list of time signature changes: `bar` (counted over the whole song, from 2) and `time_sig`. Each holds until the next one. An empty list removes them. |
| `key_changes` | The whole list of key changes: `bar` and `key`. An empty list removes them. |

The result shows `title`, `key`, `time_sig`, `time_sig_changes`, `key_changes`, the number of `bars` and the length in `seconds`. `get_state` shows the same.

## How positions follow the time signature

- A bar has as many beats as its time signature says, and a beat is the time signature's lower number: in `6/8` a bar has six eighth-note beats of 240 ticks.
- Positions in a clip (`bar:beat:tick`) count bars from the start of the section, each bar in its own time signature. In a section whose second bar is `3/4`, `2:3:0` is that bar's last beat and `2:4:0` is refused.
- Chords with beats (`Dm7:2 G7:1`) adds up to the beats of its own bar. Tempo changes (`set_tempo`) take a `beat` within their bar.
- The changes stay on their bars when sections are added, removed or resized, as tempo changes do. Move them with `set_song_info`.

## Repeated sections

A section that appears more than once shares one clip, so it must have the same time signatures every time it appears. A change that would give one occurrence a different time signature is refused (`TIME_SIG_CONFLICT`): give that occurrence its own name first, with `copy_of` in `set_structure` (see `tools`).

## What is refused

- `TIME_SIG_CONFLICT`: a repeated section would differ, or a written clip no longer fits (a note on beat 4 of a bar that becomes `3/4`). Rewrite the clip first.
- `BAD_CHORDS`, `BAD_TEMPO`: written chords beats or a tempo change's beat would no longer fit their bar. Fix them first.
- `BAD_TIME_SIG`, `BAD_KEY`, `BAD_TIME_SIG`: a change's bar is 1, past the end or out of order; an unknown key; a time signature that is not `n/d` with d one of 1, 2, 4, 8, 16, 32.
- `NO_CHANGE`: everything given is already so.

## In the MIDI file

The conductor track carries a time signature event wherever the time signature changes and a key signature event at each key change. The key is information for people and notation programs; it does not change any note.
