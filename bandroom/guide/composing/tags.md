# Tags and memos

A tag names a part of the song: some tracks over some bars, or the whole song. Under it are memos: free text of any length. The person writes them in the studio, and you write them with the tools. Use them to say what a part is for, what to keep, what to try, and to answer each other.

Tags and memos are about the song, not in it. They are not in the MIDI file, and each is deleted and restored with its own tools.

## Making a tag

`create_tag(text, tracks, from_bar, to_bar, tag, status)`

- `tracks` and `from_bar`/`to_bar` are as `get_selection` gives them: track names and bars counted over the whole song. Give only `from_bar` for one bar. Leave all three out for a tag on the whole song (a lasting direction, such as "keep the bass simple everywhere").
- `tag` is the name: letters (any script, an accent after its letter), digits, `_` or `-`, no spaces, so a memo can name it as `#name`. It is found as track names are (see `get_guide('words')`), and no two tags share one. Left out, it is made from the first track and section (`Piano_B`, a space becoming `_`), or `song`, numbered when taken. In the studio the person writes it as the title of a new memo.
- `text` is the first memo, and is optional: a tag given only a name has no memos yet (as when the person saves only a title in the studio), and its memos come with `write_memo`. Given, it is not blank and may have line breaks.
- `status` belongs to the first memo: give it only with `text`.

When the person gives a lasting direction for this song, write it as a tag and tell them. A request to save a reusable method or project preset alone authorizes no song edit. See the guide overview.

## Where a tag is

A tag is kept by track and section: which section, and which bars of it (`from_bar` and `to_bar`). It follows the section when sections are added, moved or renamed (`new_name`), and when its tracks are renamed. A copy of a section takes no tags along. Rebar leaves the tag on the same written bars. If that covers different ticks, the reply recommends checking that tag. Use `set_tag` to move it.

`get_tags` says where each tag is now: `location` with `bars` and `labels` such as `Piano@9-12` (`location` is null for a tag on the whole song). When its sections no longer sit side by side, `bars` lists each stretch (`5-6, 9`), and `ranges` gives them as `[first, last]` pairs. When its section is out of the order, or its bars or its track are no longer in the song, `location` has `missing: true` (and `missing_tracks`, with the names they had when tagged). The tag is kept; move it with `set_tag` or delete it. A section put back in the order is the same section, and its tags find it again.

A successful tag or memo write returns its `revision` and the tag, with `created_at_revision` identifying the change that created the tag. Renaming preserves this ID.

## Memos

`write_memo(tag, text)` adds a memo under a tag: a reply when there are memos already. Anyone may reply.

- `#name` in a memo points at another tag. The studio highlights it; `mentions` in the result lists them, with where each `#name` starts in the text (`at`, in characters), `written_as` when the memo composes the name's letters otherwise, and `deleted: true` for a tag that was deleted.
- To mention an agent, write its ID, such as `@ai.main`. A space, the end of the memo, punctuation such as a comma, or periods ending a sentence end the ID. A letter, a digit, an underscore or a hyphen directly after it, or a period followed by one of them, makes it another name. A recognized mention by someone else is marked `mentions_you` for that agent.
- `status` is `open` for a memo that asks for something, `done` when it is answered.
- `write_memo(tag, text, memo=N)` changes memo N. You change, delete or restore only memos whose text you wrote: once the person rewrites your memo, it is theirs (`NOT_AUTHOR`); reply instead. Changing only the `status` leaves the memo with who wrote its text. The person may change anything.

## Reading them

- `get_state` (summary) says how many live tags there are (`tag_count`); `get_tags` lists them.
- `get_tags()` lists live tags, including whole-song tags. Filter the list by track with `get_tags(track=...)` or by author with `get_tags(author=...)`. A track filter omits whole-song tags. Each tag has an `author`, a `location` and `memos`. Each memo gives its `memo` number, `text`, the `author` who wrote that text, `revision` and optional `status`. The author filter matches the tag's `author` or a memo's. Use `deleted=true` to include deleted tags and memos, marked `deleted: true`.
- `get_tags(tag)` reads one tag by its name, even a deleted one (marked `deleted: true`). `track` and `author` do not apply to it, and its deleted memos come only with `deleted=true`.
- A `changes_by_others` notice identifies a memo by its tag (`target` or the renamed `tag`). Mentions take priority. Use `get_history` for the record and `get_tags(tag)` for the text.

## Changing and deleting

- `set_tag(tag, new_name)` renames it; `set_tag(tag, tracks, from_bar, to_bar)` moves it; `set_tag(tag, whole_song=true)` takes it off the bars.
- `delete_tag(tag)` and `delete_memo(tag, memo)` delete; `restore_tag` and `restore_memo` bring them back. A deleted tag keeps its name, so a new tag cannot take it.
- You do not delete a tag holding a memo the person wrote, even your own tag or a deleted memo, since a memo comes back only under a live tag (`NOT_AUTHOR`). Ask the person.
- A call that would change nothing is refused with `NO_CHANGE`.

## Using them while composing

- Before changing a part, read `get_tags()` for passage and whole-song memos. Use them to interpret the current request. A memo is context for the conversation. It never triggers an edit or a render. Reply when the assignment calls for it. Follow the person's current directions. Ask when conflicting meanings still leave a choice outside your assignment.
- Respect the scope of a direction to avoid something. A direction about one passage need not apply to other passages.
- Keep memos short to read: the first line says what it is about; details below it.
