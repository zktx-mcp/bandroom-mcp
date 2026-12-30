---
name: balance-and-save
description: Assess or adjust the balance of a Bandroom song, compare versions of it, or save the version the person asks for as a WAV file. Use when someone says a part or the voice is buried, too loud or muddy, asks how the mix sounds or which of two arrangements works better, or asks for the finished song, an instrumental or a version with only some tracks as an audio file.
---

# Balance and save the song

What the person hears in Studio, what `listen` gives you and what the WAV file holds are the same mix. The person decides which tracks are on with the mute buttons. You cannot change those. Tell them which buttons to press for a comparison, and work with what they leave on.

These are three separate jobs. Do the one the person asked for:

- **Listen, compare or suggest:** change nothing. Tell them what you find and offer the change.
- **Adjust the balance:** change the levels they asked about without asking again. Offer changes to the notes, the sounds or the arrangement instead of making them.
- **Save a file:** only when they ask for one. Liking a mix is not a request to save it.

## Listen and compare

Pick the busiest bars and one quiet passage. For each, name what the listener should follow: usually the voice while it sings, and an instrument between its lines. `listen` to both with the tracks as they are. If you cannot hear audio, say so and ask the person what they notice first.

Use the same bars for each version, with one difference between them. Say what to listen for: “Does the second line still lead into the chorus?” tells you more than “Which is better?” When both versions are in the song on separate tracks, the person switches between them with the mute buttons.

Before you judge a voice, check in the `listen` reply that its track has a render and is not muted. Without a render there is no singing to judge yet. A render holds the words and notes it was made from, not later changes. See `get_guide("singing")`.

Listen for a guide that doubles the finished voice. Suggest that the person compare the song with the guide off and on. The choice is theirs.

If they ask you to write an alternative, put it on a separate track so they can compare the two. For a separate arrangement, explain that a save point omits vocal recordings and a full work copy keeps them. Only create either on request. See `get_guide("history")`.

## Adjust the balance

Find the cause before you reach for the volume:

- **The part is right but too near or too far:** change its volume, then its place from left to right, then its reverb.
- **Two parts share a register and rhythm:** a level change may only hide one of them. Offer to thin or move one.
- **The sound is too bright, dull or slow for its role:** offer another sound or another way of playing it.
- **The words disappear:** lower what covers the voice before raising it. If they are unclear with the voice alone, the singing needs the work, not the mix.

Use `set_track` for the tracks you may change, and read the current levels first, because the person balances in Studio too. A new level for a vocal is heard at once and needs no new render. See `get_guide("mix")`. Compare the same bars before and after, and tell the person which levels you changed.

## Save the version they asked for

1. Check that the tracks that are on match the version they asked for: the full song, the band without the voice, or the voice with piano only. `listen` names the muted tracks and the state of each vocal. If they do not match, tell the person which mute buttons to press.
2. A vocal that is switched on needs a render before the file can be made. Render it if that is within what they asked. Otherwise let them choose between rendering it and switching it off.
3. Save with `export_wav`. It writes a WAV named for the active work under `exports/`. Check the path in the answer. If that file is already there, a dialog asks the person whether to replace it.
4. **For several versions in the project,** preserve each WAV before exporting the next mix of that work. When authorized, rename the WAV at the returned `path` inside this project’s `exports/` using a move that refuses to overwrite. Verify the new file and that the old path is free before continuing. Never access `work/` or `.bandroom/` directly. If you cannot preserve the file, stop and tell the person. They can also save each mix with **Download WAV** in Studio.

Tell the person where each file is and which tracks it holds. See `get_guide("listening")`.
