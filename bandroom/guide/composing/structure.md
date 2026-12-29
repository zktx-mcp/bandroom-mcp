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
- For different writing in one occurrence, create an independent section with `copy_of`. It starts with the copied section's grid, chords and clips, including material kept but not played. If a section leaves the order, its first entering copy takes its identity, settings and tags (a rename). In that call a row for the leaving section may only send it as read; a change to it is refused (`BAD_SECTION`) and nothing is recorded, so write the change on the copy. To change only the spelling, give the new spelling with `copy_of` naming the same section. A copy beside a source that stays takes no occurrence setting: see "Only this occurrence" in `directions`.
- Use `time_sig` for the first bar and `time_sig_changes` (rows with `bar` and `time_sig`) from section bar 2. The grid moves and repeats with the section. A new section starts with its supplied signature, the copy source's signature, or the song's starting signature. Section `bpm` and `key` override the song's values at each entry.

## Vocal expression across occurrences

Before replacing an occurrence, inserting it again with a new ID or writing a repeat out as separate bars, follow the vocal checks in "Only this occurrence" in `directions`. An unchanged melody can keep its fit while the new notes have none of the original expression.

When expression is kept for notes no longer sung, `set_structure` returns `expression.not_sung`. Its `count` includes **all** such entries after the edit, including earlier ones. `by_track` gives counts by vocal track when space allows. Follow `read_more` to `get_state(detail="lyrics", track=...)` for each vocal. A stale or missing fit leaves every entry on that track unsung. When the fit is current again, matching notes use their expression again (see `expression`).

## Occurrence settings

Each row in `occurrence_settings` uses an `occurrence` selector of `{id}` or `{last: section}`. A setting on an id follows that id. A `last` setting follows the final occurrence of the section, including an insertion in the same call. Each setting on the id takes precedence over the corresponding `last` setting.

- `transpose` shifts pitched notes, key pressure, key bend and key signatures by a whole number of semitones. Drums keep their pitches. Look in `not_played` in track detail for out-of-range material, identified by occurrence.
- `repeat_bars` traverses `from_bar` through `to_bar` inclusively, `count` times total. Bars are counted inside the section from 1.
- Set `appended_bars` to `{"bars": 1}` to add one bar with no new clip starts. A `time_sig` given inside `appended_bars` is checked and stored. Without one, it keeps the signature it has, and a new one stores the `time_sig` of the last bar the section plays at that moment. A signature that would leave an entry at the appended bars without its beat or tick asks first (see Editing signatures).
- `tempo_map` and `key_changes` address section `bar`, optional `pass` (default 1), or `appended_bar`, with optional `beat` and `tick`. See `tempo`.

## Written and played lengths

Each length holds two numbers: how much is written (the written form) and how much of it plays (the play range). Tempo and key marks and clip curves are laid out on the written form; the play range decides which part of it is heard.

| Length | Plays | Written |
|---|---|---|
| A section | `bars` | `written_bars` |
| `repeat_bars` | `count` | `written_count` |
| `appended_bars` | `bars` | `written_bars` |

- Give either number or both. Given one, the other moves only as far as needed to keep what plays inside what is written: playing more bars than are written writes the form longer, and writing fewer than play plays fewer. Given both, playing more than is written is refused (`BAD_SECTION`).
- One number changes the value on the row you write. A `repeat_bars` or `appended_bars` written on an `id` row replaces the `last` row's whole, written form included: to keep the written passes or bars there, give both numbers. A new `appended_bars` row on an `id` without a `time_sig` stores the `time_sig` of the section's last played bar at that moment, even where the `last` row kept another; if that loses an entry's beat or tick at those bars, the call asks first.
- Reads show `written_bars` or `written_count` only where it is larger than what plays. The summary's `occurrences` count played bars.
- **Lowering only what plays keeps what still plays as it was.** Lower `bars`, `count` or the appended `bars` alone, and every bar that still plays keeps its tempo, key and curve values: a ramp toward a mark that no longer plays keeps its slope and stops where the playing stops. `count: 1` and appended `bars: 0` keep a repeat or appended bars written without playing them.
- **Rewriting the written form redraws it.** Lowering `written_bars` or `written_count`, moving a repeat, or taking `repeat_bars` or `appended_bars` away with `unset` moves what comes after, and tempo and key ramps and curves are drawn again over the new distances. Lowering `written_bars` of a section with no appended bars sounds the same as lowering only `bars`, even when another section follows, as long as every repeat still fits inside the written bars: a repeat is written only while its whole range is, so one that no longer fits leaves the written form, and its passes no longer count toward a mark past the end (see `tempo`).
- Lowering what plays can make two places of one occurrence neighbours that were not: cut a repeat's last pass and the bar after the repeat follows the pass before it; cut a section's last bars and its appended bars follow the bars that still play. That seam is a transition, and a value can jump there. For each tempo, key and curve:
  - what is written exactly at the seam plays from there, and nothing else does;
  - otherwise, one that changed in the bars that no longer play arrives at the value it reached in them, as at the end of those bars;
  - one that changed nothing there goes on as it played.
  Where an occurrence ends, the next starts from its own values, so nothing written in bars that do not play reaches it, except a parameter's last value sent (see `automation`). Entries placed on the song's bars (see `song_info`) play where they are placed and take no part in a seam.

## Reading and sending settings back

Read section defaults, `occurrences` and `occurrence_settings` with `get_state`, `detail="section"`. Settings can be sent back as read. A shorter section, repeat or ending keeps material at addresses it no longer plays. For an absent occurrence, send settings as read or name them in `unset`. On a section, `unset` takes `time_sig_changes`, `bpm`, `key`, `chords` and `pedal_lifts`. On an occurrence it takes `transpose`, `repeat_bars`, `appended_bars`, `tempo_map` and `key_changes`. This clears a whole field, including entries kept but not played; for `repeat_bars` and `appended_bars` it takes them out of the written form too.

## Chords

Separate bars with `|`. An opening or closing barline is optional. An empty bar is chordless. A single chord fills its bar. Several untimed chords share it equally. To give beats, write them for every chord in the bar, for example `Dm7:3 G7:1` in 4/4. Durations must be positive and fill the bar. Only a terminal number after a colon gives timing, so C:(3,5,b7) is a chord name. Chords follow the section grid and drive the automatic pedal. Read charts in song or section detail.

## Editing signatures

Ordinary edits and `delete` keep surviving items at their written bar, beat and tick. Changing the beat unit or the lengths of earlier bars can shift when they sound. Untimed chords share the changed bar, and surviving timed starts keep their written beats. A change of a signature that would lose something gives `TIME_SIG_RESOLUTION_REQUIRED`: a section's signature, or the signature of an occurrence's appended bars (a `time_sig` given in `appended_bars`, or an ending that a new, moved or removed row puts there). Changing only the order never asks: an entry whose address the new order does not have stays, does not play and is listed in `not_played`. Read the error's `affected` sections, their `items` and the `choices` each section takes. If you don't resend, the song stays as it is.

- Resend the same request with `time_sig_resolution`: one choice, as a `{section, choice}` row for every `affected` section that lists that choice, and no other section. The hint names those sections for each choice. Invalid, duplicate or mixed resolutions, `delete` naming a section that loses nothing, or `rebar` not naming exactly the sections the request edits give `BAD_TIME_SIG`. A `delete` that leaves out a section that still loses something, for example after another edit, gives `TIME_SIG_RESOLUTION_REQUIRED` again with the current `affected` sections, and nothing changes.
- `delete` discards the listed items and applies the change. The result lists `deleted`. It names the sections that lose something, and is offered only when the caller has write authority on every track that loses something. Naming a section where it would remove an item on a track the caller may not write gives `NOT_OWNER`.
- `rebar` redraws barlines and preserves the sound, even if no addresses would be lost. It names every section the request edits, including one that loses nothing, and is offered only for a request that edits section signatures and nothing else: include only those edits in `sections` and their `time_sig_resolution` rows. Omit other fields, even unchanged bar counts. Appended bars are not rebarred. Read the new grid before further edits.
- When no section lists a choice, no choice can run on the request as it is: an authorized editor can delete the items, or the request can be changed.
- Rebar keeps song and track entries that were already silent at their written song bar, beat and tick. They stay silent even when the new grid has that address. In song or track detail, use the list index in `not_played` to find the address. A later ordinary structure edit returns an entry when that exact address changes from unavailable to available. An instrument change also needs the address to itself.
- Rebar stores short bars and the signatures that resume after them in `time_sig_changes`, including a change beyond the section end when needed. It keeps the section's written end and its played end at their ticks, so `written_bars` may appear. A later edit that leaves out `time_sig_changes` keeps those changes. To start from a single signature on the next edit or rebar, give `time_sig` and `unset: ["time_sig_changes"]` in the same section row.
- Rebar can update addresses on any track, including locked tracks, while preserving the clip's author. It leaves tags on their written bar numbers and gives `warnings` if they cover different ticks. Use `set_tag` to relocate one.
- Rebar saves automatic `pedal_lifts` as `{lift_ticks, end_tick}`. They survive other edits and trims. Use `unset: ["pedal_lifts"]` on the section to resume lifts from its bars and chart.
