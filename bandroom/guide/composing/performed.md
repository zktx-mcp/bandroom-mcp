# Performed: reading what plays

Use `get_state` with `detail="performed"` and `bars` (`"9"` or `"9-12"`, counted over the song). The bar positions and times come from the song layout and tempo map. Synthesizer values come from an engine run of the song as the studio plays it, from the start, read after each group of messages sent at one tick. `held_limit` says what these values are not: the run makes no sound, so this read cannot tell you which notes sounded, which voices play or how the music sounded to the person.

## What a bar gives

- `occurrence` identifies the visit by its ID. The bar gives `section` and either `section_bar` with `pass` or `appended` for an added bar. The latter is a flag, not a bar number.
- `transition` marks where consecutive performed bars skip part of the written form, for example when a shortened section leads into its appended bars.
- `time_sig`, `seconds` (where it starts), `tempo` and `key`.
- `synthesizer` gives song-wide observations, including `system` (gm, gm2, gs or xg) and available reverb, chorus, delay and equalizer settings. It can also include changes such as `master volume`.
- In `tracks`, each track with a channel has a `receivers` list of synthesizer parts that receive that channel, numbered from 0. An empty list means no part receives it there. The studio counts from 1, so its Part 1 is part `0` here. `parts` gives what each receiving part holds.
- A part's `sound` is the preset from its last recorded selection. A preset it chose has name, program, `bank`, `bank_lsb`, `drums` (whether the synthesizer takes the preset as a drum kit) and `drum_bank` (whether the soundfont stores it in the drum bank). For example, a kit at bank 120 of a soundfont read as XG is a drum kit outside the drum bank. These facts are separate from the written track type. A file preset includes its `soundfont` and `bank_id`, even for the default file. A GS user drum set has neither.
- When `sound` is `null`, check `sound_reason`. Its `code` is `no_preset` when a selection found no preset. Only then does `requested` give the program, bank, bank LSB and drum bank flag the synthesizer looked for. A `code` of `not_recorded` means the selection is unknown. A later selection that finds a preset clears the reason. An unavailable engine read is reported separately in `held_unavailable`.
- The selection applies to new attacks. A sounding voice keeps its earlier preset through later selections and when a later note takes it over through legato or portamento control. The read cannot tell which voices are sounding.
- A part also reports held values such as `volume`, `pan`, `expression`, `reverb`, `chorus`, `delay`, `bend` in semitones, `bend range`, `pressure` and `drum 38 level`. `cc 84` shows the portamento control register. Its value can stay after the next note has used the command, so it does not say a glide is waiting. A value is null from where the part no longer holds it, and null before the part first holds it. A part's values belong to the track only while the part receives its channel: where `receivers` shows the part stopped receiving, its later values are not the track's. A part that starts receiving the channel, at a bar's start or inside it, is given with every value from there.
- These are the values the engine reports, not all it holds: some settings, such as a part's per-key octave tuning and its controller matrix, are not in this read.
- A value under the engine's own name keeps the engine's unit. `modulationDepth` is the modulation depth range in cents: a track's `modulation_depth_range` of 0.375 semitone (see `channel`) shows as 37.5. It is the range of the usual vibrato that `modulation` brings in, not a sign that vibrato sounds. The studio's synthesizer also sets it from a track's `gs` `modulation_to_lfo1_pitch` (see `channel`), so it can change without `modulation_depth_range`; `modulation_to_pitch` and `modulation_to_lfo2_pitch` move the pitch apart from it. A value that stays at the engine's starting value throughout may be absent.

A track listed in `lacking` has a soundfont problem. Check its `code` and `message`. A muted track can still have written notes and synthesizer values. This read is separate from the audio, vocal renders and live Mix preview.

In Track, the studio draws the selected held values as lines under the piano roll and in a song-wide view. A constant value makes a flat line. Displayed numbers may be rounded. Check written notes, note lyrics and automation in the clip itself, and a vocal track's lyrics with `detail="lyrics"`.

The first requested bar gives the selected values. Later bars report changes. A value that moves inside a bar is listed as `[position, value]` pairs starting at the bar opening, or for a part that starts receiving the channel inside the bar, where it starts. `tempo` gives the tempo that plays from each tick the song sends one at. Where several are sent at one tick, such as a ramp arriving where an immediate change starts, it gives the last one, which plays on; the MIDI file still carries each of them, in order. The song's last bar also gives `end`: what the messages sent at the very end of the song (where it stops, after its last bar) change, in the same form, a tempo arriving there included. `no_channel` lists instrument tracks without a channel. Vocal tracks never use MIDI channels and are absent from this list. The listed instruments send no channel messages. Their system exclusive events still go out with the song unless the song cannot be sent at all. If `held_unavailable` gives a reason, positions, time, tempo and key are still available, and `end` still gives the tempo.

## When to read it

After a change, read the bars it reaches beyond where you wrote it:

1. **A clip every occurrence shares.** A section's clip plays wherever the section does, in every occurrence and every pass of a repeat. Read each place it plays, not only the one you were looking at.
2. **Occurrences added or removed.** A setting for `last` belongs to whichever occurrence is last now. Adding or removing one moves it. Read the occurrence that now carries it and the one that no longer does.
3. **A starting value that reaches later bars.** A song or section starting value (tempo, key, mix) holds until something changes it, so changing it changes every bar up to the next change. Read the bars after it, up to that change.
4. **A transition from a shortened play.** Playing fewer bars of a section, or fewer passes of a repeat, makes the next bar follow a bar it was not written after. Read the bars on both sides of the `transition`: a tempo, a curve or a held value may jump there.
5. **A kept point shaping a curve.** Points kept past the end of a shortened section (listed in `not_played`) still shape the curve up to where the playing stops. Read the last bars of that section where it plays.

Read a few bars at a time. The size depends on the tracks, the values the engine reports and how often they change.
