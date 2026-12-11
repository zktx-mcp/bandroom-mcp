# Structure

Use `set_structure` to edit sections and the order in which they play.

```json set_structure
{"sections": [{"name": "Intro", "bars": 4, "chords": "C | Am | F | G"},
              {"name": "A", "bars": 8, "time_sig": "4/4", "chords": "C | Am | F G | C"}],
 "occurrences": [{"section": "Intro", "id": null}, {"section": "A", "id": null}, {"section": "A", "id": null}],
 "occurrence_settings": [{"occurrence": {"last": "A"}, "repeat_bars": {"from_bar": 7, "to_bar": 8, "count": 2}}]}
```

- An edit in `sections` names the shared section with `name`. A new section must appear in the order. It needs a positive whole number of `bars`, or it can inherit the length from `copy_of`. Fields left out keep their value.
- `occurrences`, when given, is the entire playing order. Take the rows from the summary or join. Keep an `id` to move or keep that occurrence, and use `null` to insert. Derived `start_bar` and `bars` are ignored on input. Leave a section out of the order to set it aside. Its clips, grid and chords come back with its name. An occurrence whose settings were kept can also come back by id.
- For different writing in one occurrence, create an independent section with `copy_of`. It starts with the copied section's grid, chords and clips, including material kept but not played. If a section leaves the order, its first entering copy takes its identity, settings and tags. To change only the spelling, give the new spelling with `copy_of` naming the same section.
- Use `time_sig` for the first bar and `time_sig_changes` (rows with `bar` and `time_sig`) from section bar 2. The grid moves and repeats with the section. A new section starts with its supplied signature, the copy source's signature, or the song's starting signature. Section `bpm` and `key` override the song's values at each entry.

## Occurrence settings

Each row in `occurrence_settings` uses an `occurrence` selector of `{id}` or `{last: section}`. A setting on an id follows that id. A `last` setting follows the final occurrence of the section, including an insertion in the same call. Each setting on the id takes precedence over the corresponding `last` setting.

- `transpose` shifts pitched notes, key pressure and key signatures by a whole number of semitones. Drums keep their pitches. Out-of-range material is reported in `not_played` with its `occurrence_id`.
- `repeat_bars` traverses `from_bar` through `to_bar` inclusively, `count` times total. Bars are counted inside the section from 1.
- Set `appended_bars` to `{"bars": 1}` to add one bar with no new clip starts. It stores the section's last visible `time_sig` when first set and keeps it through further edits. Use `unset` and write it again to take the current signature.
- `tempo_map` and `key_changes` address section `bar`, optional `pass` (default 1), or `appended_bar`, with optional `beat` and `tick`. See `tempo`.

Read section defaults, `occurrences` and `occurrence_settings` with `get_state`, `detail="section"`. Settings can be sent back as read. A shorter section, repeat or ending keeps material at addresses it no longer plays. For an absent occurrence, send settings as read or name them in `unset`. On a section, `unset` takes `time_sig_changes`, `bpm`, `key`, `chords` and `pedal_lifts`. On an occurrence it takes `transpose`, `repeat_bars`, `appended_bars`, `tempo_map` and `key_changes`. This clears a whole field, including entries kept but not played.

## Chords

Separate bars with `|`. An opening or closing barline is optional. An empty bar is chordless. A single chord fills its bar. Several untimed chords share it equally. To give beats, write them for every chord in the bar, for example `Dm7:3 G7:1` in 4/4. Durations must be positive and fill the bar. Only a terminal number after a colon gives timing, so C:(3,5,b7) is a chord name. Chords follow the section grid and drive the automatic pedal. Read charts in song or section detail.

## Editing signatures

Ordinary edits and `delete` keep surviving items at their written bar, beat and tick. Changing the beat unit can shift when they sound. Untimed chords share the changed bar, and surviving timed starts keep their written beats. An edit that would lose something gives `TIME_SIG_RESOLUTION_REQUIRED`. Read its `affected` sections, `items` and `choices`. If you don't resend, the song stays as it is.

- With `time_sig_resolution` give a row of `{section, choice}` for each affected section. Choose `delete` when offered to discard affected items and apply the new signature. The result lists `deleted`. The caller needs write authority on every affected track for deletion.
- Choose `rebar` to redraw barlines and preserve the sound, even if no addresses would be lost. Include only matching signature edits in `sections` and their `time_sig_resolution` rows. Invalid, duplicate or mixed resolutions give `BAD_TIME_SIG`. Read the new grid before further edits.
- Rebar keeps song and track entries that were already silent at their written song bar, beat and tick. They stay silent even when the new grid has that address. In song or track detail, use the list index in `not_played` to find the address. A later ordinary structure edit returns an entry when that exact address changes from unavailable to available. An instrument change also needs the address to itself.
- Rebar stores short bars and the signatures that resume after them in `time_sig_changes`, including a change beyond the section end when needed. A later edit that leaves out `time_sig_changes` keeps those changes. To start from a single signature on the next edit or rebar, give `time_sig` and `unset: ["time_sig_changes"]` in the same section row.
- Rebar can update addresses on any track, including locked tracks, while preserving the clip's author. It leaves tags on their written bar numbers and gives `warnings` if they cover different ticks. Use `set_tag` to relocate one.
- Rebar saves automatic `pedal_lifts` as `{lift_ticks, end_tick}`. They survive other edits and trims. Use `unset: ["pedal_lifts"]` on the section to resume lifts from its bars and chart.
