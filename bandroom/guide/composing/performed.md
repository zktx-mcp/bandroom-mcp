# Performed: reading what plays

You cannot hear the song. What you write is not always what plays: the structure repeats and moves it, settings carry on past where they are written, and the synthesizer decides what it does with each message. `get_state` with `detail="performed"` and `bars` (`"9"` or `"9-12"`, song bars) reads what plays, from the same calculation as the exported MIDI and the studio.

## What a bar gives

- Where it is written: `occurrence`, `section`, and `section_bar` with `pass` (which pass of a repeat), or `appended` for a bar appended after the section's own.
- `transition` when the bar starts something the bar before does not lead into: the next occurrence after a shortened one, or the bar a repeat jumps to.
- `time_sig`, `seconds` (where it starts), `tempo` and `key`.
- `synthesizer`: what the synthesizer holds for the whole song: its `system` (gm, gm2, gs or xg), its reverb, chorus, delay and equalizer settings (`gsReverb level` and the like), and every other song-wide value the song moves from where the synthesizer starts (such as `master volume`).
- `tracks`: per track, the `sound` it plays (name, program, bank, drums, and its soundfont when not the default one, with `bank_id`, the soundfont's bank as its content is now) and its values: `volume`, `pan`, `expression`, the `reverb`, `chorus` and `delay` sends, and every other value the song moves from where the synthesizer starts (a controller, `bend` in semitones, `pressure`, a drum's `drum 38 level`).

The person sees the same values in the studio, each drawn as a line: a track's under its piano roll, and the song's in a second view below that. A value that stays the same for the whole song is a flat line.

The first bar gives every value. A later bar gives only what differs from where the bar before it ends. A value that changes inside a bar comes as a list of `[position, value]`, from the bar's start and at each change. A track with no channel left is named in `no_channel` and has no values. When the synthesizer's values cannot be read (`held_unavailable` says why), the bars still give where they are written, time, tempo and key.

## When to read it

After a change, read the bars it reaches beyond where you wrote it:

1. **A clip every occurrence shares.** A section's clip plays wherever the section does, in every occurrence and every pass of a repeat. Read each place it plays, not only the one you were looking at.
2. **Occurrences added or removed.** A setting for `last` belongs to whichever occurrence is last now. Adding or removing one moves it. Read the occurrence that now carries it and the one that no longer does.
3. **A starting value that reaches later bars.** A song or section starting value (tempo, key, mix) holds until something changes it, so changing it changes every bar up to the next change. Read the bars after it, up to that change.
4. **A transition from a shortened play.** Playing fewer bars of a section, or fewer passes of a repeat, makes the next bar follow a bar it was not written after. Read the bars on both sides of the `transition`: a tempo, a curve or a held value may jump there.
5. **A kept point shaping a curve.** Points kept past the end of a shortened section (listed in `not_played`) still shape the curve up to where the playing stops. Read the last bars of that section where it plays.

Read a few bars at a time: three bars of a full song with eight tracks come to about 4 KB.
