# Structure

A section is a named run of bars with everything written in it: its time signatures, tempo and key marks, chords, each track's clip, and what the song and its tracks place at addresses in it. The song plays the sections of its order, each once. Use `set_structure` to edit sections and their order.

```json set_structure
{"sections": [{"name": "Intro", "bars": 4, "chords": "C | Am | F | G"},
              {"name": "A", "bars": 8, "time_sig": "4/4", "chords": "C | Am | F G | C"},
              {"name": "Bridge", "bars": 4, "key": "Eb", "bpm": 92}],
 "order": ["Intro", "A", "Bridge"]}
```

- A row in `sections` names a section with `name`. A new one must appear in `order`, and needs a positive whole number of `bars` unless `copy_of` gives it its length. Fields left out keep their value.
- `order`, when given, is the entire playing order: section names, each once. Leave a section out to set it aside. Everything written in it stays and comes back with its name; reads list it in `set_aside`.
- `new_name` renames a section. `order` in the same call uses the new name. Everything written in the section stays with it.
- `time_sig` holds from the first bar and `time_sig_changes` (rows with `bar` and `time_sig`) from section bar 2 on. A new section starts with its supplied signature, the copied section’s, or the song’s. A meter written at the exact end of an imported sequence appears in `time_sig_changes` for the following bar. It stays in the file and applies when you add bars to that section. If a following section starts at that same tick, its opening meter, tempo and key follow the preceding section’s closing declarations. Within each section the usual event order applies.
- `bpm` and `key` set the tempo and key at the section's start, and `tempo_map` and `key_changes` inside it. A section that sets none goes on in the tempo and key it is reached with (see `tempo`).
- `transpose` shifts pitched notes, key pressure, key bend and key signatures by a whole number of semitones. Drums keep their pitches. `not_played` in track detail lists notes it takes out of MIDI's range.
- `marker` is the text of the MIDI file's marker at the section's start. It is the section's name when left out, and `""` sends none.
- `metronome` is what the section's time signature events say of the click, `{"clocks_per_click": 36}` for a click every dotted quarter note (24 clocks to a quarter). `notated_32nds_per_quarter` is its other number, 8 unless written. A row of `time_sig_changes` may give its own. A number left out is the section's, then the song's.

## A passage that comes again

Make a section of its own for each time a passage plays. `copy_of` starts one from another, and from then on you edit them apart:

```json set_structure
{"sections": [{"name": "A 2", "copy_of": "A"},
              {"name": "Last lines", "copy_of": "A", "copy_bars": [7, 8], "copy_tracks": ["Keys", "Strings"], "transpose": 2}],
 "order": ["Intro", "A", "A 2", "Last lines"]}
```

- A copy takes the section as it was before the call: its bars, time signatures, tempo and key marks, transposition, marker text and chords, the clips of its tracks, and what the song and its tracks place in it (instrument changes, messages, texts). A section left out of the order can be copied too. The other fields of the row apply to the copy after that.
- `copy_bars` (`[first, last]`, within the written bars) takes a range. A note belongs to the bars it starts in and keeps its whole length. It may be written from another beat there: `2:1:-300` after a bar of 6/8 becomes `1:5:180`, the same place in time, when only that bar is copied. A curve or tempo ramp that an edge of the range cuts keeps its slope inside, as a cut move or cut ramp you can edit (see `automation` and `tempo`). A value set before the range is not copied: give the copy its own `bpm`, `key` or first point if it needs one.
- `copy_tracks` names the tracks to copy, `[]` for none. Left out, every track that has something in those bars is copied. A copy that would write in a track you may not write is refused whole (`NOT_OWNER`), naming the track. Leave that track out if that is what the person wants.
- Track ends, tags and the audio of vocal tracks stay where they are.

### What vocal tracks sing in a copy

A copy that takes in a vocal track adds the words it sings in those bars to its text, on the copied notes, with their marks and expression, and fits the whole text to the new melody. Name its guide in `copy_tracks` too when you use it. Adding a guide's notes without its vocal changes the melody and leaves the fit stale (`lyrics_stale`).

The copy is refused (`BAD_LYRICS`) when the sung words cannot go with it. Nothing is written. Resolve this within the creator's instructions. Only exclude the vocal with `copy_tracks` or refit the words if authorized. Check the reason first.

- Its guide is left out: name the guide too.
- Its fit is stale, and its guide has notes written in those bars: which words belong to them is not known. Fit the words again. If it is stale because a section was set aside, put that section back in the order in one call and copy it in the next. Setting it aside again leaves the fit stale again.
- The rest of the call leaves a copied word without one of its notes, or puts expression on another note. This can come from fewer `bars` or a new `time_sig` on the copy's row, a `transpose` that takes a note out of MIDI's range, or an order that parts a held word. A fit holds only notes that play. To shorten a copy, take only the bars you want with `copy_bars`. Otherwise copy the bars as they are and change the copy in a later call. That edit doesn't write the vocal: its fit goes stale if the melody changes, and you fit the words you want with `write_lyrics`.
- The range would split a word with a pronunciation hint: copy bars that hold the whole word.

What else to know:

- A vocal track that sings nothing in the copied bars is not written, even when `copy_tracks` names it. Where the guide's notes are copied there, its fit goes stale as after any other change of the melody: fit its words again.
- A syllable goes with the note it starts on. One held on from a section into the next is held on in their copies too, when one call copies both and they play one after the other.
- A copied note that only held on a syllable whose first note the call does not copy stays in the guide unsung, with its expression, and `warnings` names it. Write the fit you want with `write_lyrics`.

The vocal keeps the render it had. A new render sings the new text.

Other edits to the order or to a guide's notes don't write a vocal track. When expression is kept for notes no longer sung, `set_structure` returns `expression.not_sung`. Its `count` includes **all** such entries after the edit, including earlier ones. `by_track` gives counts by vocal track when space allows. Follow `read_more` to `get_state(detail="lyrics", track=...)` for each vocal. A stale or missing fit leaves every entry on that track unsung. When the fit is current again, matching notes use their expression again (see `expression`).

## Written and played lengths

`bars` is how much of a section plays, `written_bars` how much is written. Time signatures, marks and curves are laid out on what is written, and `bars` decides how much of it is heard.

- Give either number or both. Given one, the other moves only as far as needed to keep what plays inside what is written: playing more bars than are written writes more, and writing fewer than play plays fewer. Given both, playing more than is written is refused (`BAD_SECTION`).
- Reads show `written_bars` only where it is larger than `bars`.
- Lowering `bars` keeps what still plays as it was: a ramp or curve toward a point that no longer plays keeps its slope and stops where the playing stops. A point after a `step`, such as a pedal's release in the first bar that no longer plays, is not sent. Raising it again brings the rest back.
- Where a section plays fewer bars than it has written, the next one begins with a transition: a value can jump there. Values written in bars that don't play never reach the next section.

## Addresses

What you place on the song or a track (markers, instrument changes, messages, texts, a track's end) has an address: `section`, the `bar` counted in it from 1, and optionally `beat` (from 1) and `tick` (after the beat). It moves with its section. Use song bars for passage reads, selections, tags, `patch_midi` ranges and `export_wav`. Entries may be given in any order, and reads list them in the order they play. Several entries at one tick keep the order you give them; `tick_order` also orders them against everything else the track sends there (see `channel`).

An entry whose address the section does not play now (a bar past its `bars`, a beat its bar does not have, a section out of the order) is kept, does not play and is listed in `not_played`. It plays when the song has that address again.

## Reading and sending back

Read a section with `get_state`, `detail="section"`. In `set_structure`, give the section’s current name as `name` and just the settings to change. Keep `id` for tracking the section through renames and moves. Leave read-only fields such as `id`, `start_bar`, `clips`, `partial_bars` and `file_stop` out of the write.

A list given (`time_sig_changes`, `tempo_map`, `key_changes`) or a chart replaces what the section plays and keeps the entries it does not play now. To change one kept signature change, give a row at its bar with another `time_sig`; with `"time_sig": null` that row takes it away. A single tempo or key mark, played or kept, is changed, deleted or copied with `patch_midi` (see `editing`). `unset` takes a whole field away, kept entries included: `time_sig_changes`, `metronome`, `bpm`, `key`, `tempo_map`, `key_changes`, `transpose`, `marker` and `chords`. Clips are read with `detail="clip"`, also in a section set aside.

## Chords

Separate bars with `|`. An opening or closing barline is optional. An empty bar is chordless. A single chord fills its bar. Several untimed chords share it equally. To give beats, write them for every chord in the bar, for example `Dm7:3 G7:1` in 4/4. Durations must be positive and fill the bar. Only a terminal number after a colon gives timing, so C:(3,5,b7) is a chord name. Chords follow the section grid. They are a chart to read: no note, pedal or other message comes from them. Read charts in song or section detail.

## Editing signatures

A tool choice describes what Bandroom permits. Explain any loss or change of timing and ask if the creator has not delegated that choice.

Ordinary edits and `delete` keep surviving items at their written bar, beat and tick. Changing the beat unit or the lengths of earlier bars can shift when they sound. Untimed chords share the changed bar, and surviving timed starts keep their written beats. A change of a section's signature that would lose something gives `TIME_SIG_RESOLUTION_REQUIRED`. Changing the order or the number of bars never asks. Read the error's `affected` sections, their `items` and the `choices` each section takes. If you don't resend, the song stays as it is.

- Resend the same request with `time_sig_resolution`: one choice, as a `{section, choice}` row for every `affected` section that lists that choice, and no other section. The hint names those sections for each choice. Invalid, duplicate or mixed resolutions, `delete` naming a section that loses nothing, or `rebar` not naming exactly the sections the request edits give `BAD_TIME_SIG`. A `delete` that leaves out a section that still loses something, for example after another edit, gives `TIME_SIG_RESOLUTION_REQUIRED` again with the current `affected` sections, and nothing changes.
- `delete` discards the listed items and applies the change. The result lists `deleted`. It names the sections that lose something, and is offered only when the caller has write authority on every track that loses something. Naming a section where it would remove an item on a track the caller may not write gives `NOT_OWNER`.
- `rebar` redraws barlines and preserves the sound, even if no addresses would be lost. It names every section the request edits, including one that loses nothing, and is offered only for a request that edits section signatures (and their `metronome`) and nothing else: include only those edits in `sections` and their `time_sig_resolution` rows. Omit other fields, even unchanged bar counts. Read the new grid before further edits.
- When no section lists a choice, no choice can run on the request as it is: an authorized editor can delete the items, or the request can be changed.
- An entry that was already silent when a rebar ran, every entry of a section set aside included, keeps the address it was written at and stays silent, even where the new grid has that address. Reads mark it `kept_silent: true`. It plays again when a later ordinary edit opens that address: the song did not have it before and has it after. To write the same thing to play there now, give the entry without `kept_silent`.
- Rebar stores short bars and the signatures that resume after them in `time_sig_changes`, including a change beyond the section end when needed. It keeps the section's written end and its played end at their ticks, so `written_bars` may appear. A later edit that leaves out `time_sig_changes` keeps those changes. To start from a single signature on the next edit or rebar, give `time_sig` and `unset: ["time_sig_changes"]` in the same section row.
- Rebar can update addresses on any track, including locked tracks, while preserving the clip's author. It leaves tags on their written bar numbers and gives `warnings` if they cover different ticks. Check the discussion before changing it. For lost or ambiguous locations, ask the person before moving or deleting anything. See `tags`.
