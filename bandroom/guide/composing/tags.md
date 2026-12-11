# Tags and memos

A tag names a part of the song: some tracks over some bars, or the whole song. Under it are memos: free text of any length. The person writes them in the studio, and you write them with the tools. Use them to say what a part is for, what to keep, what to try, and to answer each other.

Tags and memos are about the song, not in it. They are not in the MIDI file, and a `revert` does not touch them.

## Making a tag

`create_tag(text, tracks, from_bar, to_bar, tag, status)`

- `tracks` and `from_bar`/`to_bar` are as `get_selection` gives them: track names and bars counted over the whole song. Give only `from_bar` for one bar. Leave all three out for a tag on the whole song (a lasting direction, such as "keep the bass simple everywhere").
- `tag` is the name: letters (any script, an accent after its letter), digits, `_` or `-`, no spaces, so a memo can name it as `#name`. It is found as track names are (see `get_guide('words')`). Left out, it is made from the first track and section (`Piano_B`, a space becoming `_`), or `song`, numbered when taken.
- `text` is the first memo. It may have line breaks. `status` belongs to it.

When the person says "remember this" or gives a direction meant to last, write it as a tag and tell them in one line that you did.

## Where a tag is

A tag is kept by track and section: which section, which occurrence of it (`occurrence`), and which performed bar ordinals inside it (`from_bar` and `to_bar`). It follows the section identity when sections are added, moved or renamed (a new section with `copy_of` that replaces its source is that section renamed), and when its tracks are renamed. Rebar leaves the tag on the same written bars. If that covers different ticks, the reply recommends checking that tag. Use `set_tag` to move it.

`get_tags` says where each tag is now: `location` with `bars` and `labels` such as `Piano@9-12` (`location` is null for a tag on the whole song). When its sections no longer sit side by side, `bars` lists each stretch (`5-6, 9`), and `ranges` gives them as `[first, last]` pairs. When its section, that occurrence of it or its track is no longer in the song, `location` has `missing: true` (and `missing_tracks`, with the names they had when tagged). The tag is kept; move it with `set_tag` or delete it. A section left out and given again under its name is the same section, and its tags find it again.

Every tag and memo tool returns `revision`, the change it recorded, and the tag as `get_tags` shows it, with `created_at_revision`: the change that made the tag, which stays when the tag is renamed.

## Memos

`write_memo(tag, text)` adds a memo under a tag: a reply when there are memos already. Anyone may reply.

- `#name` in a memo points at another tag. The studio highlights it; `mentions` in the result lists them, with where each `#name` starts in the text (`at`, in characters), `written_as` when the memo composes the name's letters otherwise, and `deleted: true` for a tag that was deleted.
- `@agent_id` (such as `@ai.main`) calls an agent. That agent sees the memo with `mentions_you: true`.
- `status` is `open` for a memo that asks for something, `done` when it is answered.
- `write_memo(tag, text, memo=N)` changes memo N. You change or delete only what you wrote (`NOT_AUTHOR`); reply instead. The person may change anything.

## Reading them

- `get_state` (summary) says how many live tags there are (`tag_count`); `get_tags` lists them.
- `get_tags()` lists every tag, those on the whole song too; `get_tags(tag)`, `get_tags(track)` (tags that include that track; not those on the whole song), `get_tags(author)`: each tag with `author`, `location` and all its `memos` (`memo` number, `text`, `author`, `revision`, `status`). `deleted=true` includes deleted tags and memos, marked `deleted: true`.
- New memos by others come in any tool's `changes_by_others` by their tag (`target`) and `mentions_you`, not their text; those that call you are chosen first. Read the memo with `get_tags(tag)` before acting on it.

## Changing and deleting

- `set_tag(tag, new_name)` renames it; `set_tag(tag, tracks, from_bar, to_bar)` moves it; `set_tag(tag, whole_song=true)` takes it off the bars.
- `delete_tag(tag)` and `delete_memo(tag, memo)` delete; `restore_tag` and `restore_memo` bring them back. A deleted tag keeps its name, so a new tag cannot take it.
- A call that would change nothing is refused with `NO_CHANGE`.

## Using them while composing

- Before changing a part, look for tags on it and on the whole song (`get_tags`) and do what their memos ask, or answer them.
- A memo the person marked as something to avoid is a warning, not a rule against ever doing it; ask when unsure.
- Keep memos short to read: the first line says what it is about; details below it.
