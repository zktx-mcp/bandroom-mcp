# History: undo, redo and revert

The active work has its own event log. Each recorded edit gets a `revision`. Use `get_history` to find the earliest revision you can revert to and see which changes still apply.

## The two tools

- `revert()` undoes the last change that is in effect. Call it again to undo the one before. It stops at the song as it was created (`NOTHING_TO_UNDO`).
- `revert(to_revision=N)` puts the **whole song** as it was right after revision N: song info, section grids, occurrence order and settings, tracks, notes, lyrics, mix and effects; tags and memos stay as they are.
- `get_history()` lists the latest 9 changes, newest first; `limit` lists more, `limit=0` all of them, and `before` the ones before a revision (to read on where `read_more` says). A memo someone else wrote that calls you has `mentions_you: true`; read it with `get_tags(tag)`.

A revert applies to the whole song, not to one track. To restore one clip without reverting the song, use a copy of its earlier contents and write that clip again. The tools only read the current clip.

A studio `mix_set` is one undo step, even across instruments and vocals. Undo restores the written song, including the fit and mix. The work keeps one whole render per lyrics part. Undo reuses it only when the fit is current and the guide track and render input match again. If another render replaced it, an older waveform cannot be retrieved by undo. Mutes, render requests and listening permission are outside the song history.

## The work and its backups

Use `join` for the active work ID, song and your role. `get_backups` lists backup numbers, filenames and saved times, and gives the active `work` or null. If there is no active work, ask the person whether to restore a backup or start a draft. Only the main agent may do the following, and only when the person asks.

- `backup` saves the active work under the next number in `Work/`. The copy includes the song, history, locks, tags, memos, mutes, resource choices and retained renders. Original resources stay in `Resources/`. Sing requests stay out of backups.
- `restore(number)` finds that backup first and restores a copy, leaving the original intact. Saved ownership and locks apply. Never use this to bypass them.
- `new_draft` starts an empty song. Carry the last creative intent forward in conversation unless directed otherwise. You may give `title`, `key`, `bpm` and `time_sig`. Their defaults are the project folder name, C, 120 and 4/4.

A restore or new draft first backs up any active work. If that fails, nothing replaces the work. Once a file is put in place, it stays there even if a later step fails (`WORK_UNCONFIRMED`). Check `get_backups` and read the song before deciding what to do. Report the message to the person.

Each replacement gives the active work a new ID. The project keeps its connections and AI listening setting. Previous bar selections do not carry over. After replacement or a `work_replaced` notice, read the current song with `join` or `get_state` before changing it. A call based on the previous work can fail with `WORK_REPLACED`. Other sessions of the same agent can receive a notice first. Check the work ID even if title and revision look familiar.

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
- on a revert, `reverted_to` and, for an undo or redo, `step`. Naming the current `redo_to` counts as a redo.
- on a change to a tag or memo, `tag` (the tag's name now, when it was renamed since) and `deleted` (the tag or memo was deleted since); on a memo by someone else that calls you, `mentions_you`;
- for the whole list, `revision` (the latest), `can_undo`, `can_redo`, `redo_to` when available and `created_at_revision` (the earliest revision `to_revision` accepts). A partial list also gives `older` and `read_more`.

`author` is who made the change: your agent id, `human` for the person, or `system` for the main agent's registration when the song was created.

| `type` | The change | `target` |
|---|---|---|
| `project_created` | A song was created by `bandroom init` or `new_draft`. | none |
| `song_info_set` | Title, starting values and song metadata (`set_song_info`). | `song_info` |
| `structure_set` | Sections, order, occurrence settings and signature resolutions (`set_structure`). | `structure` |
| `effects_set` | The song's effects: reverb, chorus, delay, equalizer. | `effects` |
| `track_created`, `track_updated` | A new track; a track's instrument, style, mix, bend range, name (`new_name`) or owner (the person locking or unlocking it). An instrument the song's library does not have yet is added with the change (`library`). | the track (its name before a rename) |
| `track_deleted` | A track and its clips removed. | the track |
| `clips_written` | Notes and automation. | `Track@Section,Section` |
| `lyrics_written` | Lyrics written whole, or taken away (`write_lyrics`). A revert brings back the lyrics as they were, fit included. | the lyrics |
| `mix_set` | The person's mix of tracks and lyrics parts in one change (the studio's Mix view): only their mix levels. | `tracks Bass, Drums; lyrics verse1` |
| `library_added` | Registration of the main agent for a new song. | the agent (`ai.main@1`) |
| `tag_created`, `tag_updated`, `tag_deleted`, `tag_restored` | A tag made, renamed or moved, deleted, restored (see `tags`). A revert leaves tags and memos as they are, so these have no `in_effect`. | the tag (its name before a rename) |
| `memo_written`, `memo_deleted`, `memo_restored` | A memo written or changed, deleted, restored. | the tag |
| `reverted` | A revert: an undo, a redo, or a return to an earlier revision. | `revision N` |

## What others changed

An answer to a call that identified you may include `changes_by_others` beside what it says: a result, or an error with its `code`, `message`, `where` and `hint`. A call refused for coming too fast (`TOO_MANY_CALLS`), which is refused before you are identified, and a call Bandroom cannot identify (such as `NO_TOKEN`) carry none and use none up. It tells what others changed after the revision your last such answer covered, up to the song as it was when this answer was made; a change made after that comes with your next answer to an identified call. Your first such answer in a project starts the count and tells none. It shows up to two changes, oldest first, each with `revision`, `author`, `type` and `target`. Memos mentioning you (`mentions_you`) take priority, followed by the most recent changes. Only the latest writing of a memo appears in the notice. For a renamed tag, use `tag` instead of `target`. Read the text with `get_tags(tag)` and include `deleted=true` for deleted items. `not_shown` counts omitted changes and `not_shown_mentions_you` counts omitted mentions. Follow `read_more` for details. If others are editing, use `get_history` to check the record and read the affected part again before changing it. The notice is a convenience, not the record: a change can be told again, or missed when Bandroom's note of what it told you was lost or could not be kept; `get_history` always has every change.

## Rules

- **One `revert()` undoes one song change** when available. It skips tags and memos.
- **Undoing a revert.** Use `was_at` from its result. After several `revert()` calls in a row, `get_history` gives `redo_to`: `revert(to_revision=redo_to)` redoes the change undone last, and the next `redo_to` the one before it. To return in one step, name the revision the song had before the first undo.
- **A new song edit ends the redo sequence.** Adding a tag or memo preserves it. The earlier state remains available by revision.
- For `to_revision`, choose a revision from `created_at_revision` through the one before the latest. An ordinary change, an undone one or a revert can be a target. If the song would stay the same, the call can return `NO_CHANGE`.
- **Earlier revisions cannot be read**, only reverted to or exported (`export_midi` with `at_revision`). `get_state` always shows the song as it is now. So keep the `revision` a tool returns when you may want to return to that point, and write down the current `revision` before a risky rewrite.
- **The person changes the song too.** Their changes have `author: "human"`, and they have Undo and Redo in the studio, which work on the same history. A `revert` can undo their later changes, including locks. Never use it to bypass a lock. Tell the person if `undone` includes their changes.
