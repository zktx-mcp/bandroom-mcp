# Going back: history and revert

Every change to the song is recorded in order and numbered: its `revision`. Every tool that changes the song returns the new `revision`. Nothing is ever deleted, so any earlier state can be brought back, and bringing it back can itself be taken back.

## The two tools

- `revert()` undoes the last change that is in effect. Call it again to step further back. It stops at the song as it was created (`NOTHING_TO_UNDO`).
- `revert(to_revision=N)` puts the **whole song** as it was right after change N: structure, tracks, notes, mix, effects and tempo.
- `get_history(limit=20)` lists the changes, newest first. `limit=0` lists all of them.

Going back is for the whole song, not for one track. To change one part back, read its clip (or remember it) and write it again.

## What the results say

`revert` returns:

| Field | Meaning |
|---|---|
| `revision` | The number of this going-back; it is a recorded change like any other. |
| `restored_to` | The revision whose state the song now has. |
| `was_at` | Where the song stood just before. `revert(to_revision=was_at)` takes this step back. |
| `undone` | The changes that are no longer part of the song: `revision`, `by`, `what`, `target`. |
| `brought_back` | The changes that are part of the song again. |
| `can_undo`, `can_redo` | Whether a further `revert()` is possible, and whether an undo can be taken back (see below). |

`get_history` returns `changes`, each with `revision`, `by`, `what`, `target` and `at` (the time), and:

- on an ordinary change, `in_effect`: `false` means it was undone and is not part of the song now;
- on a going-back, `restored_to` and `kind` (`undo`, `redo`, or none when a `to_revision` was named);
- for the whole list: `revision` (the latest), `can_undo`, `can_redo`, `redo_to` (only right after an undo), `created_at_revision` (the earliest state `to_revision` accepts) and `older` (how many changes are not listed; raise `limit`).

`by` is your agent id, `human` for the person, or `system` for bookkeeping.

| `what` | The change | `target` |
|---|---|---|
| `project_created` | The song was created (`bandroom init`). | none |
| `song_info_set` | Title, key, time signature and where they change (`set_song_info`). | `song` |
| `structure_set` | Sections and chords (`set_structure`). | `structure` |
| `tempo_set` | Tempo changes (`set_tempo`). | `tempo` |
| `effects_set` | The song's reverb and chorus. | `effects` |
| `track_created`, `track_updated` | A new track; a track's instrument, style, mix or bend range. | the track |
| `clips_written` | Notes and curves. | `Track@Section,Section` |
| `library_added` | An instrument registered for the song, just before the track change that needed it. | the instrument |
| `reverted` | A revert: an undo, a redo, or a return to an earlier change. | `revision N` |

## Rules

- **One `revert()` steps back over one change**, yours or the person's. An instrument registered for a track change (`library_added`) is stepped over together with that change.
- **Undoing a revert.** Use `was_at` from its result. After several `revert()` calls in a row, `get_history` gives `redo_to`: `revert(to_revision=redo_to)` brings back the change undone last, and the next `redo_to` the one before it. To return in one step, name the revision the song stood at before the first undo.
- **A new change after an undo ends `redo_to`**, but nothing is lost: the undone state is still reached by its revision.
- **`to_revision` may be any revision** from `created_at_revision` up to the one before the latest: an ordinary change, an undone one, or a going-back. The song becomes what it was right after that entry.
- **Earlier states cannot be read**, only brought back or exported (`export_midi` with `at_revision`). `get_state` always shows the song as it is now. So keep the `revision` a tool returns when you may want to return to that point, and note the current `revision` before a risky rewrite.
- **The person changes the song too.** Their changes are `by: "human"`, and they have Undo and Redo in the track screen, which work on the same history. A `revert` takes their later changes back as well; when `undone` holds one of theirs, tell them.
