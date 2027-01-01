# Tags and memos

A tag anchors a discussion to bars or the whole song. Name any instruments or voices in the text. Each memo can be as long as you need. The person writes them in the studio, and you write them with the tools. Use them to say what a part is for, what to keep, what to try, and to answer each other.

Tags and memos are about the song, not in it. They are not in the MIDI file, and each is deleted and restored with its own tools.

## Making a tag

`create_tag(text, from_bar, to_bar, tag, status)`

- Give song bars from 1 with `from_bar` and `to_bar`. Use just `from_bar` for one bar. Omit both for the whole song. Only the bars of a score selection apply. You can discuss several parts in the same memo.
- `tag` is the name: letters (any script, an accent after its letter), digits, `_` or `-`, no spaces, so a memo can name it as `#name`. It is found as track names are (see `get_guide('words')`), and no two tags share one. Left out, it is made from the first section (`Verse_A`, a space becoming `_`), or `song`, numbered when taken. In the studio the person writes it as the title of a new memo.
- `text` is the first memo, and is optional: a tag given only a name has no memos yet (as when the person saves only a title in the studio), and its memos come with `write_memo`. Given, it is not blank and may have line breaks.
- `status` belongs to the first memo: give it only with `text`.

When the person gives a lasting direction for this song, write it as a tag and tell them. A request to save a reusable method or project preset alone authorizes no song edit. See the guide overview.

## Where a tag is

A tag follows the original sections through moves and renames. A copy of musical material leaves the discussion on the original. A full work copy includes the discussion. Rebar preserves written bar numbers and warns if the ticks covered change.

Read `location` in `get_tags`. A null location means the whole song. Otherwise `sections` gives the original bounds within each section. The present song bars are in `ranges` as inclusive pairs and in `bars` as text. Sections moved apart can give several ranges. To find the discussions for a bar, check which ranges include it.

If a section leaves the order or plays fewer bars, `missing` lists the reasons. Surviving ranges still apply. Empty ranges mean the location is lost. The discussion remains in the list, and restoring those bars brings their coverage back. An incomplete tag counts once in `not_played`. Check `returned` for full recovery.

**If a location is lost or unclear, preserve the discussion and let the creator decide before reassigning or deleting anything.** Explain what remains and why. After shifting notes within a section, check the tags again. Their bars may refer to different music even without a warning. Ask if the intended scope is unclear.

A successful tag or memo write returns its `revision` and the tag, with `created_at_revision` identifying the change that created the tag. Renaming preserves this ID.

## Memos

Use `write_memo(tag, text)` under a tag. Memo 1 is the root. Each later memo replies directly to it. Deleting the root leaves the tag and replies in place. Anyone may reply.

- `#name` in a memo points at another tag. The studio highlights it; `mentions` in the result lists them, with where each `#name` starts in the text (`at`, in characters), `written_as` when the memo composes the name's letters otherwise, and `deleted: true` for a tag that was deleted.
- To mention an agent, write its ID, such as `@ai.main`. A space, the end of the memo, punctuation such as a comma, or periods ending a sentence end the ID. A letter, a digit, an underscore or a hyphen directly after it, or a period followed by one of them, makes it another name. A recognized mention by someone else is marked `mentions_you` for that agent.
- `status` is `open` for a memo that asks for something, `done` when it is answered.
- `write_memo(tag, text, memo=N)` changes memo N. You change, delete or restore only memos whose text you wrote: once the person rewrites your memo, it is theirs (`NOT_AUTHOR`); reply instead. Changing only the `status` leaves the memo with who wrote its text. The person may change anything.

## Reading them

- `get_state` (summary) says how many live tags there are (`tag_count`); `get_tags` lists them.
- `get_tags()` lists live tags, including whole-song tags. Filter the list by author with `get_tags(author=...)`. Each tag has an `author`, a `location` and `memos`. Each memo gives its `memo` number, `text`, the `author` who wrote that text, `revision` and optional `status`. The author filter matches the tag's `author` or a memo's. Use `deleted=true` to include deleted tags and memos, marked `deleted: true`.
- `get_tags(tag)` reads one tag by its name, even a deleted one (marked `deleted: true`). `author` does not apply to it, and its deleted memos come only with `deleted=true`.
- A `changes_by_others` notice identifies a memo by its tag (`target` or the renamed `tag`). Mentions take priority. Use `get_history` for the record and `get_tags(tag)` for the text.

## Changing and deleting

- Use `set_tag` with `new_name` to rename it, `from_bar` and `to_bar` to move it, or `whole_song=true` to make it a whole-song discussion. You can move or rename only tags you created. Follow clear instructions or delegation and ask when intent is unclear, including when the tag holds a person’s memo. The person can change any tag in Studio.
- `delete_tag(tag)` and `delete_memo(tag, memo)` delete; `restore_tag` and `restore_memo` bring them back. A deleted tag keeps its name, so a new tag cannot take it.
- You do not delete a tag holding a memo the person wrote, even your own tag or a deleted memo, since a memo comes back only under a live tag (`NOT_AUTHOR`). Ask the person.
- A call that would change nothing is refused with `NO_CHANGE`.

## Using them while composing

- Before changing a part, read `get_tags()` for passage and whole-song memos. Use them to interpret the current request. A memo is context for the conversation. It never triggers an edit or a render. Reply when the assignment calls for it. Follow the person's current directions. Ask when conflicting meanings still leave a choice outside your assignment.
- Respect the scope of a direction to avoid something. A direction about one passage need not apply to other passages.
- Keep memos short to read: the first line says what it is about; details below it.
