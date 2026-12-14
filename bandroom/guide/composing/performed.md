# Performed: reading what plays

Use `get_state` with `detail="performed"` and `bars` (`"9"` or `"9-12"`, counted over the song). The bar positions and times come from the song layout and tempo map. Synthesizer values come from an engine run from the start. This read cannot tell you how the music sounded to the person or which voices are still audible.

## What a bar gives

- `occurrence` identifies the visit by its ID. The bar gives `section` and either `section_bar` with `pass` or `appended` for an added bar. The latter is a flag, not a bar number.
- `transition` marks where consecutive performed bars skip part of the written form, for example when a shortened section leads into its appended bars.
- `time_sig`, `seconds` (where it starts), `tempo` and `key`.
- `synthesizer` gives song-wide observations, including `system` (gm, gm2, gs or xg) and available reverb, chorus, delay and equalizer settings. It can also include changes such as `master volume`.
- `tracks` gives the assigned `sound` when available, with name, program, bank and drum status. If the engine identifies the source, the result includes `soundfont` and `bank_id` even for the default soundfont. The track also reports held values such as `volume`, `pan`, `expression`, `reverb`, `chorus`, `delay`, `bend` in semitones, `pressure` and `drum 38 level`.

The studio draws the selected held values as lines under the piano roll and in a song-wide view. A constant value makes a flat line. Displayed numbers may be rounded. Check written notes, lyrics and automation in the clip itself.

The first requested bar gives the selected values. Later bars report changes. A value that moves inside a bar is listed as `[position, value]` pairs starting at the bar opening. The exact end of the song falls outside the final bar in this read. `no_channel` lists tracks without a channel. If `held_unavailable` gives a reason, positions, time, tempo and key are still available.

## When to read it

After a change, read the bars it reaches beyond where you wrote it:

1. **A clip every occurrence shares.** A section's clip plays wherever the section does, in every occurrence and every pass of a repeat. Read each place it plays, not only the one you were looking at.
2. **Occurrences added or removed.** A setting for `last` belongs to whichever occurrence is last now. Adding or removing one moves it. Read the occurrence that now carries it and the one that no longer does.
3. **A starting value that reaches later bars.** A song or section starting value (tempo, key, mix) holds until something changes it, so changing it changes every bar up to the next change. Read the bars after it, up to that change.
4. **A transition from a shortened play.** Playing fewer bars of a section, or fewer passes of a repeat, makes the next bar follow a bar it was not written after. Read the bars on both sides of the `transition`: a tempo, a curve or a held value may jump there.
5. **A kept point shaping a curve.** Points kept past the end of a shortened section (listed in `not_played`) still shape the curve up to where the playing stops. Read the last bars of that section where it plays.

Read a few bars at a time. The size depends on the tracks, the values the engine reports and how often they change.
