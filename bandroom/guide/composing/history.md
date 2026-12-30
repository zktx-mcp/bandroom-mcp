# History: what changed and who changed it

The active work has its own event log. Each recorded edit gets a `revision`, and every edit stays in the log. You and the person work on the same current song: there is no undo, redo or return to an earlier revision. To change something back, write it again; to go back to a whole earlier work, the person asks for a backup to be restored (below).

- `get_history()` lists the latest 9 changes, newest first; `limit` lists more, `limit=0` all of them, and `before` the ones before a revision (to read on where `read_more` says). A memo someone else wrote that calls you has `mentions_you: true`; read it with `get_tags(tag)`.
- `get_state` always shows the song as it is now, and no tool reads an earlier revision's notes back. So keep what a clip held before a risky rewrite if you may want to write it again. When the person asks for a MIDI file of an earlier revision, `export_midi(at_revision=N)` writes one to `exports/`.

A studio `mix_set` is one change, even across instrument and vocal tracks. The work keeps one whole render per vocal track, which it plays until the track is rendered again; deleting the track deletes it. Mutes and render requests are outside the song history.

## The work and its backups

Use `join` for the active work ID, song and your role. `get_backups` lists backup numbers, filenames and saved times, and gives the active `work` or null. If there is no active work, ask the person whether to restore a backup or start a draft. Only the main agent may do the following, and only when the person asks.

- `backup` saves the active work under the next number in `Work/`. The copy includes the song, history, locks, tags, memos, mutes, resource choices and retained renders. Original resources stay in `Resources/`. Sing requests stay out of backups.
- `restore(number)` finds that backup first and restores a copy, leaving the original intact. Saved ownership and locks apply. Never use this to bypass them.
- `new_draft` starts an empty song. Carry the last creative intent forward in conversation unless directed otherwise. You may give `title`, `key`, `bpm` and `time_sig`. Their defaults are the project folder name, C, 120 and 4/4.

A restore or new draft first backs up any active work. If that fails, nothing replaces the work. Once a file is put in place, it stays there even if a later step fails (`WORK_UNCONFIRMED`). Check `get_backups` and read the song before deciding what to do. Report the message to the person.

Each replacement gives the active work a new ID. The project keeps its connections. Previous bar selections do not carry over. After replacement or a `work_replaced` notice, read the current song with `join` or `get_state`'s default summary before changing it: each names the work it is of (`work`). Wait for that answer before you send a change. Until then every call that changes the work is refused with `WORK_REPLACED`, whatever else you read (a clip, tags, the selection), and what another session of the same agent read does not count for yours. Then read again what an edit is made from, such as the clip and its tags, and decide anew: do not send the refused call again as it was. Check the work ID even if title and revision look familiar.

`WORK_NEWER` means a newer Bandroom than this one saved the file the message names: the active work, or the backup `restore` named. The song in it was not read or changed. While the active work is such a file, every read and edit of the song is refused, and `backup`, `restore` and `new_draft` put nothing in `Work/`. When it is a backup, only that restore is refused; nothing else is refused for it. Leave the file where it is, under its name: do not move, rename or replace it. Ask the person to update Bandroom in this app, then to restart the app's Bandroom server and the studio. Read the song again after that.

`WORK_OLDER` means the same for a file an older Bandroom saved in a work format this one no longer reads, and the same is refused. Updating does not help: Bandroom does not convert it. Leave the file where it is and tell the person that the Bandroom version it was made with still opens it, and that this version works in a project of its own.

## What the history says

`get_history` returns `changes`, each with `revision`, `author`, `type`, `target` and `time`, and:

- on a change to a tag or memo, `tag` (the tag's name now, when it was renamed since) and `deleted` (the tag or memo was deleted since); on a memo by someone else that calls you, `mentions_you`;
- for the whole list, `revision` (the latest). A partial list also gives `older` and `read_more`.

`author` is who made the change: your agent id, `human` for the person, or `system` for the main agent's registration when the song was created.

| `type` | The change | `target` |
|---|---|---|
| `project_created` | A song was created by `bandroom-mcp init` or `new_draft`. | none |
| `song_info_set` | Title, starting values and song metadata (`set_song_info`). | `song_info` |
| `structure_set` | Sections, their order and signature resolutions (`set_structure`). | `structure` |
| `effects_set` | The song's effects: reverb, chorus, delay, equalizer, insertion and XG effects. | `effects` |
| `track_created`, `track_updated` | A new track, instrument or vocal; a track's instrument, style, mix, bend range, what sings it, name (`new_name`) or owner (the person locking or unlocking it). An instrument the song's library does not have yet is added with the change (`library`). | the track (its name before a rename) |
| `track_deleted` | A track removed: an instrument track with its clips, a vocal track with its words and the audio it keeps. | the track |
| `clips_written` | Notes and automation. | `Track@Section,Section` |
| `midi_patched` | Written notes, curve points, entries or marks changed, deleted or copied (`patch_midi`). | the tracks, and `song_info` for the song's own items |
| `lyrics_written` | A vocal track's words written whole, or cleared (`write_lyrics`). | the vocal track |
| `expression_written` | How a vocal track sings some of its notes, or taken away (`write_expression`). | the vocal track |
| `mix_set` | The person's mix of tracks, instrument and vocal, in one change (the studio's Mix view): only their mix levels. | `tracks Bass, Lead vocal` |
| `library_added` | Registration of the main agent for a new song. | the agent (`ai.main@1`) |
| `tag_created`, `tag_updated`, `tag_deleted`, `tag_restored` | A tag made, renamed or moved, deleted, restored (see `tags`). | the tag (its name before a rename) |
| `memo_written`, `memo_deleted`, `memo_restored` | A memo written or changed, deleted, restored. | the tag |

## What others changed

An answer to a call that identified you may include `changes_by_others` beside what it says: a result, or an error with its `code`, `message`, `where` and `hint`. A call refused for coming too fast (`TOO_MANY_CALLS`), which is refused before you are identified, and a call Bandroom cannot identify (such as `NOT_A_PROJECT`) carry none and use none up. It tells what others changed after the revision your last such answer covered, up to the song as it was when this answer was made; a change made after that comes with your next answer to an identified call. Your first such answer in a project starts the count and tells none. It shows up to two changes, oldest first, each with `revision`, `author`, `type` and `target`. Memos mentioning you (`mentions_you`) take priority, followed by the most recent changes. Only the latest writing of a memo appears in the notice. For a renamed tag, use `tag` instead of `target`. Read the text with `get_tags(tag)` and include `deleted=true` for deleted items. `not_shown` counts omitted changes and `not_shown_mentions_you` counts omitted mentions. Follow `read_more` for details. If others are editing, use `get_history` to check the record and read the affected part again before changing it. The notice is a convenience, not the record: a change can be told again, or missed when Bandroom's note of what it told you was lost or could not be kept; `get_history` always has every change.

## Rules

- **The person changes the song too.** Their changes have `author: "human"`. Read the part again before changing what they changed, and tell them when you change it. A track the person locked is theirs: you cannot write what it holds (`NOT_OWNER`).
- **Taking something back is a new edit.** Write the earlier notes, settings or lyrics again with the usual tools; the earlier write stays in the log. A tag or memo is restored with `restore_tag` or `restore_memo`.
