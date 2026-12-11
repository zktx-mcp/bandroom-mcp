# History: undo, redo and revert

Every change to the song is recorded in order and numbered: its `revision`. Every tool that changes the song returns the new `revision`. Nothing is ever deleted, so the song can be reverted to any earlier revision, and a revert can itself be undone.

## The two tools

- `revert()` undoes the last change that is in effect. Call it again to undo the one before. It stops at the song as it was created (`NOTHING_TO_UNDO`).
- `revert(to_revision=N)` puts the **whole song** as it was right after revision N: song info, section grids, occurrence order and settings, tracks, notes, mix and effects; tags and memos stay as they are.
- `get_history()` lists the latest 9 changes, newest first; `limit` lists more, `limit=0` all of them, and `before` the ones before a revision (to read on where `read_more` says). A memo someone else wrote that calls you has `mentions_you: true`; read it with `get_tags(tag)`.

A revert applies to the whole song, not to one track. To change one clip back, read it (or remember it) and write it again.

## What the results say

`revert` returns:

| Field | Meaning |
|---|---|
| `revision` | The number of this revert; it is a recorded change like any other. |
| `reverted_to` | The revision whose state the song now has. |
| `was_at` | The revision the song had just before. `revert(to_revision=was_at)` undoes this revert. |
| `undone` | The changes that are no longer part of the song: `revision`, `author`, `type`, `target`. |
| `redone` | The changes that are part of the song again. |
| `can_undo`, `can_redo` | Whether a further `revert()` is possible, and whether a redo is possible (see below). |

`get_history` returns `changes`, each with `revision`, `author`, `type`, `target` and `time`, and:

- on an ordinary change, `in_effect`: `false` means it was undone and is not part of the song now;
- on a revert, `reverted_to` and `step` (`undo`, `redo`, or none when a `to_revision` was named);
- on a change to a tag or memo, `tag` (the tag's name now, when it was renamed since) and `deleted` (the tag or memo was deleted since); on a memo by someone else that calls you, `mentions_you`;
- for the whole list: `revision` (the latest), `can_undo`, `can_redo`, `redo_to` (only right after an undo), `created_at_revision` (the earliest revision `to_revision` accepts) and, when some are not listed, `older` (how many) and `read_more`.

`author` is who made the change: your agent id, `human` for the person, or `system` for the main agent's registration when the project was created.

| `type` | The change | `target` |
|---|---|---|
| `project_created` | The project was created (`bandroom init`). | none |
| `song_info_set` | Title, starting values and song metadata (`set_song_info`). | `song_info` |
| `structure_set` | Sections, order, occurrence settings and signature resolutions (`set_structure`). | `structure` |
| `effects_set` | The song's effects: reverb, chorus, delay, equalizer. | `effects` |
| `track_created`, `track_updated` | A new track; a track's instrument, style, mix, bend range, name (`new_name`) or owner (the person locking or unlocking it). An instrument the song's library does not have yet is added with the change (`library`). | the track (its name before a rename) |
| `track_deleted` | A track and its clips removed. | the track |
| `clips_written` | Notes and automation. | `Track@Section,Section` |
| `library_added` | The main agent registered when the project was created. | the agent (`ai.main@1`) |
| `tag_created`, `tag_updated`, `tag_deleted`, `tag_restored` | A tag made, renamed or moved, deleted, restored (see `tags`). A revert leaves tags and memos as they are, so these have no `in_effect`. | the tag (its name before a rename) |
| `memo_written`, `memo_deleted`, `memo_restored` | A memo written or changed, deleted, restored. | the tag |
| `reverted` | A revert: an undo, a redo, or a return to an earlier revision. | `revision N` |

## What others changed

Any tool's result may carry `changes_by_others`: the changes the person or another agent made since your last call, each with `revision`, `author`, `type` and `target`. It holds two, oldest first: memos that call you (`mentions_you`) are chosen before anything else, then the latest. A memo is told by its tag (`target`), not its text; in the news and in `get_history`, a change to a tag or memo says `tag` when the tag was renamed since and `deleted: true` when the tag or memo was deleted since (read it with `deleted=true`). A memo written again is told once, by its latest writing; `get_history` lists every writing as it was (`mentions_you` on each that called you). `not_shown` counts the rest, `not_shown_mentions_you` the memos among them that call you, and `read_more` says where to read a memo's text (`get_tags`) and the rest (`get_history`). Each change is told once. Read the song again before building on a part they changed.

## Rules

- **One `revert()` undoes one change**, yours or the person's.
- **Undoing a revert.** Use `was_at` from its result. After several `revert()` calls in a row, `get_history` gives `redo_to`: `revert(to_revision=redo_to)` redoes the change undone last, and the next `redo_to` the one before it. To return in one step, name the revision the song had before the first undo.
- **A new change after an undo ends `redo_to`**, but nothing is lost: the undone state is still reached by its revision.
- **`to_revision` may be any revision** from `created_at_revision` up to the one before the latest: an ordinary change, an undone one, or a revert. The song becomes what it was right after that revision.
- **Earlier revisions cannot be read**, only reverted to or exported (`export_midi` with `at_revision`). `get_state` always shows the song as it is now. So keep the `revision` a tool returns when you may want to return to that point, and write down the current `revision` before a risky rewrite.
- **The person changes the song too.** Their changes have `author: "human"`, and they have Undo and Redo in the studio, which work on the same history. A `revert` undoes their later changes as well; when `undone` holds one of theirs, tell them.
