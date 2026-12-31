# Editing: change, delete and copy what is written

`patch_midi` changes, deletes or copies single written items of instrument tracks and of the song, or every item in a range. Everything you do not name stays as it is stored. Use it to correct a few notes or messages; `write_clips` and the lists of `set_track` and `set_song_info` write a clip or a list whole.

The way through an edit: read the bars with `get_state`, `detail="performed"` and a `track` (or `conductor=true`), take the targets from `written`, change them with `patch_midi`, then read the bars again or run `check_midi`.

## Items and targets

An item is one note, one point of a curve, one entry of a list placed in the sections, or one tempo or key mark. Its target says where it is written:

| Part of a target | What it gives |
|---|---|
| `track` | The instrument track. Left out for the song's own items. |
| `section` | The section it is written in. |
| `in` | The list it is in. On a track: `notes`, `controllers`, `key_pressure`, `key_bend`, `parameters`, `bend`, `pressure`, `instrument_changes`, `mode_messages`, `channel_messages`, `system_exclusive`, `sequencer_specific`, `texts`, `channel_prefixes` and `file_events`. On the song: `system_exclusive`, `sequencer_specific`, `markers`, `cue_points`, `texts`, `channel_prefixes`, `file_events`, `tempo_map` and `key_changes`. See File timing and raw events in `tools`. |
| `position` | `bar:beat:tick` in the section, as written. |
| What it holds | Any field that tells it from others there: a note's `pitch`, a curve's `controller`, `pitch` or `nrpn`, a `port` or `channel`, a `velocity`. `null` fits an item that does not give the field. A field no item of the list has is refused. |
| `nth` | Which one it is, from 1, when several are still alike. They count in the order they are stored. |

The targets in `written` can be sent back as read. A target with a `position` must fit one item. Several matches give `AMBIGUOUS_TARGET` with a list of them. No match gives `ITEM_MISSING`.

Without a `position` a target is a range: every item that plays from a place in it.

- `bars` counts over the song, `"9"` or `"9-12"`.
- `section` alone is the whole section. `from` and `to` narrow it, each a position in it; `to` is where the range ends and is not in it.
- `in` may be one list or several, and left out it is all of them. Fields such as `"pitch": "C4"` or `"controller": "expression"` narrow it further, to the lists whose items have them.
- A note belongs to the place it starts at. What the song keeps but does not play is never in a range, such as a note past the bars that play or one transposed off the keyboard: name it by its `position`.
- A section's own `bpm` and `key` are not items, so no range holds them. `set_structure` changes them.

## Changing

`set` gives the fields to change. The others stay, and `null` takes one away.

```json patch_midi edits
[{"change": {"track": "Keys", "section": "A", "in": "notes", "position": "2:1:0", "pitch": "C4"}, "set": {"velocity": 72, "duration": 440}},
 {"change": {"track": "Keys", "section": "A", "in": "controllers", "position": "3:1:0", "controller": "expression"}, "set": {"value": 80, "shape": "smooth"}}]
```

- A note takes the fields of a note (see `tools`). A point takes `position`, `value`, `shape` and `tick_order`; another `controller`, `pitch`, `nrpn`, `port` or `channel` puts it on that curve. A cut move takes `from`, `to` and `ticks` in place of `value` (see `automation`). An entry or mark takes its own fields, with `position` for its place.
- What an item takes depends on whose list it is in: a track's `texts` take a `kind`, the song's do not. A field that list does not take is refused in a target and in `set`, `null` too.
- A value with a fraction in a `parameters` curve is sent with the data entry LSB, and then so is every other point of that curve, 0 where it is whole. The values stay, but a receiver gets a CC38 at each.
- A field that holds fields of its own, such as an entry's `settings` or `effects`, takes the ones given and keeps its others; `null` inside it takes one away. `"settings": {}` keeps none: from there the track's own settings hold again. A field that holds a list, such as `data`, is replaced whole.
- `position` moves one item inside its section. A range's items cannot be given one: copy the range and delete it in one call.
- The same `set` goes to every item of a range, such as one `velocity` for all its notes. `changed` counts the items that are different from then on.
- A tempo or key mark kept past the bars that play stays kept when it changes, unless what it says now has a place, such as a ramp that arrives where the section ends.

## Deleting

```json patch_midi edits
[{"delete": {"track": "Keys", "section": "A", "in": "controllers", "controller": "expression", "from": "3:1:0", "to": "5:1:0"}}]
```

Deleting a point changes the move between its neighbours. The value before it goes on, so a deleted pedal release leaves the pedal down.

Only written items are deleted. The answer's `passing` counts curves and tempos that still move between points outside the deleted range after all edits. Naming a controller includes all matching curves, even one without a point there. A filter on individual points or marks, such as `value` or `bpm`, counts only curves or tempos that lost a matching item there. A range with movement but no matching written item gives `ITEM_MISSING`. Change the points it runs between, or write one in the range. A tempo ramp can start from the section's opening tempo. Its arrival at the section's end belongs to the last bar.

A range deletes what plays. Of a cut ramp whose arrival alone plays, at its section's end (see `tempo`), it takes the arrival and leaves the rest kept, and the answer counts it in `changed`. Name the mark by its position to delete all of it.

## Copying

`to` gives the `section` and `position` where the copy starts, and a `track` for another instrument track. Everything in a range keeps its distance from the range's start, over section borders too.

```json patch_midi edits
[{"copy": {"track": "Keys", "bars": "5-6"}, "to": {"track": "Strings", "section": "B", "position": "1:1:0"}}]
```

To move a passage, copy it and delete it in one call. Every target is found on the song as it was before the call, so the copy is never deleted with it:

```json patch_midi edits
[{"copy": {"track": "Keys", "section": "A", "in": "notes", "from": "2:1:0", "to": "3:1:0"}, "to": {"section": "A", "position": "6:1:0"}},
 {"delete": {"track": "Keys", "section": "A", "in": "notes", "from": "2:1:0", "to": "3:1:0"}}]
```

- What is at the destination stays. To replace it, delete it in the same call.
- A note keeps its whole length, also past the end of the range.
- A copied point joins a curve that moves the same thing and names the same port and channel. A curve that follows its track stays separate from one that names the track's current channel. That curve then runs through the copied points, so the values between its own points can change. The answer's `joined` counts those curves. Both `joined` and `passing` name the first few, including any port or channel the curve names explicitly. Read the bars around them.
- A `parameters` point sends what it sent before, the data entry LSB included, also when it is copied alone. A curve it joins sends the LSB at every point from then on; `joined` says so where that is new.
- A move that an edge of the range cuts keeps its slope inside, as a cut move or cut ramp. A value set before the range is not copied: write it at the destination when the copy needs it.
- A copied tempo ramp starts in the copy, never before it. One that starts with its section, from the tempo that section is reached with or its own `bpm`, starts from a mark with that tempo, written where the copy starts. Of a ramp that arrives where the range starts, only the arrival is copied, and a jump at the same place after it (see `tempo`).
- Fields that narrow a range, such as `"bpm": 60`, choose which of its tempo marks are copied and change nothing else about the copy. A ramp belongs to the mark it arrives at. When the mark it starts from is left out, the part inside the range is copied as a cut ramp from the tempo it started at.
- A tempo mark named by its `position` is copied as written: with `ramp: true` it ramps from the mark before it at the destination, or from the section's start, so the tempo before the copy changes. To take only the arrival, copy a range that starts there.
- Each tempo mark of the range is copied once, also where the copy crosses into another section: an arrival at that border is the end of the section before, and a jump there is the start of the next. A section with a `bpm` of its own would start at that, so the tempo the copy arrives with is written at its start as well.
- A copy of which any part would land past the song's end is refused, and nothing is written. A note may only ring past it.
- To copy whole sections or bars of all tracks, with what vocal tracks sing there, use `copy_of` in `set_structure` (see `structure`). `patch_midi` never writes a vocal track: when it changes a guide's melody, the fit goes stale.

## What a call does

All edits of a call are recorded together as one change (`midi_patched` in the history), or none is. Two edits cannot change or delete the same item. Each track you write must be yours (see `tools`); a track that is only copied from needs no permission. The answer counts what was `changed`, `deleted` and `copied`. An edit that leaves the song as it is gives `NO_CHANGE`.

Some things are not items here. Time signatures, chords and section fields are changed with `set_structure`; `track_end` and what holds for the whole track with `set_track`; the song's starting values with `set_song_info`. New material is written with `write_clips` or the lists of `set_track` and `set_song_info`. Copying an item and changing the copy takes two calls.

## Checking the MIDI

`check_midi` looks through the whole song without sound and lists what its messages do that you may not have meant. `bars` and `track` narrow the answer. Each finding gives the song position (`at`) and the `item` it comes from, as a target for `patch_midi` or as the setting that sends it. These are facts, not faults: a finding can be what you want, so change only what the person or you did not mean.

| Finding | What happens there |
|---|---|
| `undelivered` | The file retains an incomplete or unsupported packet sequence. `why` explains why it was not delivered to Studio. A split SysEx completed at its final packet is delivered once and is not flagged for its earlier fragments. |
| `overlap` | A note starts while the same key is held on its port and channel (`holds`). Which note-off ends which is up to the receiver. |
| `cut_at_song_end` | A note is written past the song's end and ends there. |
| `bad_checksum` | A Roland GS message has another checksum (`checksum`) than its bytes make (`bytes_make`). It is sent as written; what a receiver does with it is not told here. |
| `unknown_part_address` | A GS message that sets or asks for data starts at an address of a part where no part parameter of the SC-8850 starts. Another device may have one there. Addresses outside the parts are not looked at. |
| `reset` | A reset message comes later than the song's start, or after something else was sent there. A receiver sets back the MIDI settings it resets by that message, also those sent before; what has played stays played. |
| `not_taken` | Something is sent while General MIDI is on that it does not take, such as a GS message. |
| `drum_channel` | In General MIDI, a drum track plays off channel 10 or another track plays on it. |
| `soundfont` | The `selected` soundfont or DLS bank LSB differs from the `requested` one, or `selected` is null because no source could be confirmed. Check the receiving part in the performed read. Change the choice only with the creator's direction or delegation. |
| `silent` | A note starts no voice of its own sound on a `part` (`why`). `looked_up` gives the key and velocity the sound was looked up with, after the part's transposition, tuning and velocity sense, and the preset. For a drum key taken from another kit, `source_key` is its key there. `received_by` lists every part that got the note, when several did. |
| `ended_early` | The synthesizer ends or cuts a note before the note is written to end (`why`, and `by` the message at which it does). `layers` says whether an exclusive class took `some` or `all` of its layers. A note that a pedal holds up to its written end or past it is none. It is found in the bar the note starts in and in the one it ends in. |
| `reaches_held_note` | A value written elsewhere changes while a note from an earlier section is held (`held`). A drum NRPN counts for a rhythm note on the affected key. A change in value need not change the sound of a note already playing. |
| `no_key_held` | Key pressure that no note takes: none of its key is held, and none starts before another value. |
| `data_entry` | A data entry comes with no parameter selected (`parameter` is null), or for one that messages at another place selected (`selected_by`). Every data increment or decrement is told too (`step`). `changed` says whether any value of the part was different afterwards: false can also mean that it already had that value. |

- `count` is how many there are, and `found` lists 20 of them. Where there are more, `next` is the number to ask for as `first`.
- Messages of one curve that show the same thing are one finding, at the first in the bars you asked for. `messages` is how many there are in those bars.
- `part` counts the synthesizer's parts from 0, as the performed read does.
- `why` is `soundfont` when the sound cannot be played now; `sound_of` is the track it belongs to. `no_zone` means the sound has nothing for that key and velocity, `no_sample` that it has zones there and the synthesizer starts a voice for none of them, `no_source` that a user drum set's key is taken from no kit, `no_part` that no part receives the channel. The others are the synthesizer's own reasons.
- `checked` names the kinds that were looked for. The findings from `soundfont` through `data_entry` need the studio's synthesizer. When it cannot run, they stand in `not_checked` with the reason: nothing is known about them then.
- `lacking` lists the sounds whose soundfont cannot be played, by the track that selects them: its own, and those the notes asked about need. Findings about those notes say nothing about the sound you meant.
- `limit` says what the check cannot tell. No finding does not mean that a passage sounds right: `listen`, or ask the person.
