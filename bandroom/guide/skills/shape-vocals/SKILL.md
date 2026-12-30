---
name: shape-vocals
description: Fit words to a Bandroom guide, arrange several singers, edit vocal expression, request a render or compare a recording with its guide.
---

# Shape a vocal track

Use the creator's directions, tags and chosen method. Check the active work and read the target with `get_state(detail="lyrics", track=...)`. The written part, what the singer last recorded and what the mix plays can differ. For a saved project preset, read `skills/system/manage-presets/SKILL.md`.

## Prepare the part

1. A vocal follows notes on an instrument track. Read that guide with `detail="melody"`. A locked or muted guide is readable. Keep the person's choice. For a new guide, a vocal sound can help preview the line. Check availability and CC2 response with `get_sounds` and `get_guide("expression")`.
2. Use `get_voices` to check the available voices, colors, pronunciation methods and compatible vocoders. A Classic voice sings without a vocoder. For DiffSinger choose a matching one explicitly. Use `create_track` with `kind="vocal"` for a requested new part or `set_track` to change one you own.
3. Fit with `write_lyrics` using the melody identity and performed note numbers. Send the whole text and preserve the language and marks. See `get_guide("lyrics")`. Each singer needs a separate vocal track for harmonies, unison or exchanges. They can share a guide. Assign just the notes each sings, avoiding overlap within one voice. Refit stale lyrics only on request.

## Write the requested expression

Read current expression and check which controls the voice takes. For emphasis you can adjust an accent or draw a level change. For phrasing you can change note timing on a guide only if authorized, allowing for consonants and refitting. A pitch model can already add slides and vibrato. Choose the gestures from the requested interpretation.

Use `write_expression` on the vocal with a current fit. To follow a guide, `from_guide` reads its playing once. Transfer the intended gesture once, respecting exceptions. Breath control on the instrument does not establish a breathy voice. Change only the requested notes. Reserve `replace` for a requested fresh interpretation of the whole track. Check unsung directions and the written result.

## Render and compare

- An edit leaves the saved recording playing. To sing or sing again on request, use `sing` on a vocal you own with Studio open in the app. Only the person confirms changed resources. A successful render replaces the whole recording. Use separate tracks when asked to retain two interpretations.
- See `get_guide("singing")`. Check the request outcome. If pending, compare its ID with the newest request on the same vocal in the same work before reporting progress. A switch discards unfinished renders. A different request cannot prove what happened to yours.
- Check the kept recording in the lyrics read. A rendered line has the current recording, and `current.given` describes its inputs and any limitations. A failed request can leave an older recording. Report unavailable evidence.
- New vocals start muted. Have the person choose the mutes to compare the guide and recording over the same bars. Use `listen` and check which recording contributed. Report actual listening separately from inspection.
