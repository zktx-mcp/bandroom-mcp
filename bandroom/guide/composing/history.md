# History: what changed and who changed it

Each work has its own event log. Each recorded edit gets a `revision`, and every edit stays in the log. You and the person work on the same current song: there is no undo, redo or return to an earlier revision. To change something back, write it again. The person can request a separate arrangement from a named save point.

- `get_history()` lists the latest 9 changes, newest first; `limit` lists more, `limit=0` all of them, and `before` the ones before a revision (to read on where `read_more` says). A memo someone else wrote that calls you has `mentions_you: true`; read it with `get_tags(tag)`.
- `get_state` always shows the song as it is now, and no tool reads an earlier revision's notes back. So keep what a clip held before a risky rewrite if you may want to write it again. When the person asks for a MIDI file of an earlier revision, `export_midi(at_revision=N)` writes one to `exports/`.

A studio `mix_set` is one change, even across instrument and vocal tracks. The work keeps one whole render per vocal track, which it plays until the track is rendered again; deleting the track deletes it. Mutes and render requests are outside the song history.

## Works and save points

The project holds independent `.bandroom` files directly in `works/`. They share resources and project settings. `join` gives your role, the song and its `work` with `file`, work `id`, creation time and origin. The song title may change without changing the filename.

- `get_works()` lists filenames, work IDs and this connection’s `target` filename. If `target_changed` is true, the file was replaced. Check any `unavailable` details. The list checks file headers only. Opening checks the song itself. With no choice and just one work, reading the song opens it directly.
- `get_save_points(file)` inspects one named work without opening it. Omit `file` for the selected work. Compare the source, `name`, saved time, `revision` and `id` with the conversation. Several points can have the same name or revision. If more than one fits, ask which one. A lookup in one work tells you nothing about the others.

Only the main agent, on the person's request, may do the following. Use a filename such as `Bridge.bandroom` without any folder. Never change files in `works/` or `.bandroom/` directly.

- `open_work(file)` selects the work on this connection only. Confirm the selected work with `join` or the default `get_state` without a filename before sending edits. On `WORK_REPLACED`, stop and check the intended file. Reopen a replaced file only on request and read the affected parts again. Titles and revisions may match across works.
- `create_work(file)` creates an empty song. `title` defaults to the filename without the extension. `key`, `bpm` and `time_sig` default to C, 120 and 4/4. For a fresh draft, carry the last creative intent forward in conversation unless directed otherwise. Only the first work in a new project opens automatically.
- `save_point(name)` marks the unlocked work’s current revision and saves the mutes and resource comparison facts from that moment. Edits are already recorded, so checking whether work was saved needs no new point. **A point lives in the work file and keeps no vocal recordings.** Say so when saving if the person could expect a backup. A new render replaces the previous recording. The person manages external backups.
- `copy_work(file)` copies the selected work into a new file including its points, saved recordings and work lock. The person can unlock the copy separately. Pass `save_point` as the chosen point's `id` to start an independent arrangement instead. It keeps the recorded edits through that point, with their authors, lyrics, mix, tags, memos, ownership and locks, plus the saved mutes and resource comparison facts. Its vocals start unrendered and it has no save points of its own yet. The source keeps its points, recordings and later edits. Rendering again can sound different. Never change mutes or render just because a copy has no recordings. Neither kind of copy carries pending requests or gives permission to bypass locks.

Copying leaves the source open. To continue separately, confirm the intended source, copy from its point and open the new file. Do not copy or switch on an inspection request. If asked to rewind the same song, explain the limit and ask before creating a different work. Report what was created and which file is open. For `WORK_UNCONFIRMED`, check the reported result with `get_works`, `join` or `get_save_points` before considering another attempt.

`WORK_NEWER` means the work needs a newer Bandroom. Ask the person to update Bandroom in this AI app and restart its MCP server and Studio. `WORK_OLDER` means the work needs the version that created it. Bandroom does not convert files. Leave the affected file intact. Other compatible works can still be opened.

Only the person can lock or unlock the whole work. Check `work_locked` in `join` or the default summary. While locked, both authors may inspect the work and use tags and memos under their usual permissions. The person can mark bars for the assistant to read. Only the person can mute tracks. Listening, playback, requested exports and copies remain available. Music edits, track lock changes, vocal rendering and new save points are blocked.

## What the history says

`get_history` returns `changes`, each with `revision`, `author`, `type`, `target` and `time`, and:

- on a change to a tag or memo, `tag` (the tag's name now, when it was renamed since) and `deleted` (the tag or memo was deleted since); on a memo by someone else that calls you, `mentions_you`;
- for the whole list, `revision` (the latest). A partial list also gives `older` and `read_more`.

`author` is who made the change: your agent id, `human` for the person, or `system` for the main agent's registration when the song was created.

| `type` | The change | `target` |
|---|---|---|
| `project_created` | A song was created by `bandroom-mcp init` or `create_work`. | none |
| `track_locks_set` | The person set every track’s AI edit lock in one action. The history and notice give the new `owner`. | all tracks |
| `work_lock_set` | The person locked or unlocked the work. Check `work_locked` for the new state. | `work` |
| `song_info_set` | Title, starting values and song metadata (`set_song_info`). | `song_info` |
| `structure_set` | Sections, their order and signature resolutions (`set_structure`). | `structure` |
| `effects_set` | The song's effects: reverb, chorus, delay, equalizer, insertion and XG effects. | `effects` |
| `track_created`, `track_updated` | A new track, instrument or vocal; a track's instrument, style, mix, bend range, what sings it, name (`new_name`) or owner (the person locking or unlocking it). An instrument the song's library does not have yet is added with the change (`library`). | the track (its name before a rename) |
| `track_deleted` | A track removed: an instrument track with its clips, a vocal track with its words and the audio it keeps. | the track |
| `clips_written` | Notes and automation. | `Track@Section,Section` |
| `midi_imported` | A MIDI or RMIDI import (`import_midi`). A preview records no change. | the generated filename of the copy in `imports/` |
| `midi_patched` | Written notes, curve points, entries or marks changed, deleted or copied (`patch_midi`). | the tracks, and `song_info` for the song's own items |
| `lyrics_written` | A vocal track's words written whole, or cleared (`write_lyrics`). | the vocal track |
| `expression_written` | How a vocal track sings some of its notes, or taken away (`write_expression`). | the vocal track |
| `mix_set` | The person's mix of tracks, instrument and vocal, in one change (the studio's Mix view): only their mix levels. | `tracks Bass, Lead vocal` |
| `library_added` | Registration of the main agent for a new song. | the agent (`ai.main@1`) |
| `tag_created`, `tag_updated`, `tag_deleted`, `tag_restored` | A tag made, renamed or moved, deleted, restored (see `tags`). | the tag (its name before a rename) |
| `memo_written`, `memo_deleted`, `memo_restored` | A memo written or changed, deleted, restored. | the tag |

## What others changed

An answer to a call that identified you may include `changes_by_others` beside what it says: a result, or an error with its `code`, `message`, `where` and `hint`. A call refused for coming too fast (`TOO_MANY_CALLS`), which is refused before you are identified, and a call Bandroom cannot identify (such as `NOT_A_PROJECT`) carry none and use none up. It tells what others changed after the revision your last such answer covered, up to the song as it was when this answer was made; a change made after that comes with your next answer to an identified call. The notice names its source file. The first answer about a work starts the count for that work. Each work has its own cursor, shared across connections using the same agent. Read a reference by `file` to keep its notices and any follow-up reads separate from your editing target. It shows up to two changes, oldest first, each with `revision`, `author`, `type` and `target`. Memos mentioning you (`mentions_you`) take priority, followed by the most recent changes. Only the latest writing of a memo appears in the notice. For a renamed tag, use `tag` instead of `target`. Read the text with `get_tags(tag)` and include `deleted=true` for deleted items. `not_shown` counts omitted changes and `not_shown_mentions_you` counts omitted mentions. Follow `read_more` for details. If others are editing, use `get_history` to check the record and read the affected part again before changing it. The notice is a convenience, not the record: a change can be told again, or missed when Bandroom's note of what it told you was lost or could not be kept; `get_history` always has every change.

## Rules

- **The person changes the song too.** Their changes have `author: "human"`. Read the part again before changing what they changed, and tell them when you change it. A track the person locked is theirs: you cannot write what it holds (`NOT_OWNER`).
- **Taking something back is a new edit.** Write the earlier notes, settings or lyrics again with the usual tools; the earlier write stays in the log. A tag or memo is restored with `restore_tag` or `restore_memo`.
