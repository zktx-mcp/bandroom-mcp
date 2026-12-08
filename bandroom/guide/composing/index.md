# Composing guide

How to write music with the Bandroom tools so that it sounds played by people, not printed by a sequencer.

| Topic | Read it when |
|---|---|
| `tools` | Before you write anything: what each tool does, how to read and build a song, the structure, how notes are written, the limits. |
| `instruments` | You choose an instrument: the General MIDI names and numbers, and the drum numbers. |
| `automation` | You shape what happens while notes sound: expression (crescendo on held notes), vibrato, pitch bend, pedals, tone. |
| `mix` | You set how loud each track is, where it sits between left and right, how much reverb and chorus it gets, and which reverb and chorus the song uses. |
| `song_info` | You change the title, key or time signature, or the time signature or key changes in the middle of the song. |
| `tempo` | You change the tempo: sudden changes, ritardando and accelerando, a held note. |
| `performance` | You have notes and want them to sound played: timing, dynamics, chord spread, lengths, and the habits of each instrument. |
| `directions` | The person selected a part and asked for a change in musical terms or plain words: crescendo, softer, staccato, accent, looser, thinner. |
| `history` | You want to undo something, return to an earlier state, or see who changed what. |
| `errors` | A call was refused: what each error code means and what to do. |

Call `get_guide` with one of these names to read it.

## Working without ears

You can write notes and measure them, but you cannot hear the result. The person's ears decide.

- Make a small part, let the person listen in the track screen, change it, repeat.
- Use numbers to catch mistakes (overlapping notes, notes stuck on the grid), not as proof that it sounds good.
- When you report, separate what you checked from what you could not.

## Order of work

1. Read the song with `get_state` (see `tools`).
2. Write the notes: chords, lines, accompaniment.
3. Do a performance pass over every track (see `performance`). Keep it separate from writing the notes, so the feel can change without rewriting the music.
4. Add what the notes alone cannot say: curves, the mix, tempo changes (see `automation`, `mix`, `tempo`).
5. Check the numbers and ask the person to listen; the track screen plays the latest state.
