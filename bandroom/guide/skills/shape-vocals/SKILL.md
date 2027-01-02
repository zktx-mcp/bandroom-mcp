---
name: shape-vocals
description: Fit words to a Bandroom guide, arrange several singers, edit vocal expression, request a render or compare a recording with its guide.
---

# Shape a vocal track

Use the creator's directions, tags and chosen method. Check the target filename, work ID and `work_locked` with `join` or the default `get_state` summary. For an existing vocal, read `get_state(detail="lyrics", track=...)`. The written part, what the singer last recorded and what the mix plays can differ. For a saved project preset, read `skills/system/manage-presets/SKILL.md`.

## Prepare the part

1. A vocal follows notes on an instrument track. Read that guide with `detail="melody"`. A locked or muted guide is readable. Keep the person's choice. For a new guide consider a vocal sound. Find candidates with `get_sounds(search="voice")` or `get_sounds(search="expr")`. See `get_guide("expression")` for sounds that need a `breath` curve (CC2) from the first note. On an authorized guide edit, check the emitted control before that attack in `sent.messages` with `detail="performed"`, the guide track and song bars. Use `listen` or ask the person to check the audible response.
2. Use `get_voices` to check the available voices, colors, pronunciation methods and compatible vocoders. A Classic voice sings without a vocoder. For DiffSinger choose a matching one explicitly. Use `create_track` with `kind="vocal"` for a requested new part or `set_track` to change one you own.
3. Fit with `write_lyrics` using the melody identity and performed note numbers. Send the whole text and preserve the language and marks. See `get_guide("lyrics")`. Each singer needs a separate vocal track for harmonies, unison or exchanges. They can share a guide. Assign just the notes each sings, avoiding overlap within one voice. Refit stale lyrics only on request.

## Write the requested expression

Read the current expression. For emphasis you can adjust an accent or draw a level change. For phrasing you can change note timing on a guide only if authorized, allowing for consonants and refitting. A pitch model can already add slides and vibrato. Check support in `get_voices` and the controls in `get_guide("expression")`. Choose the gestures from the requested interpretation.

Use `write_expression` on the vocal with a current fit. To follow a guide, `from_guide` reads its playing once. Transfer the intended gesture once, respecting exceptions. Breath control on the instrument does not establish a breathy voice. Change only the requested notes. Reserve `replace` for a requested fresh interpretation of the whole track. Check unsung directions and the written result.

## Render and compare

- Before a new render, read `get_guide("singing")` and check `engine_ready` in `get_voices`. If the engine is unavailable, explain why. If there is a `download_offer`, follow the guide for consent in conversation or Studio. A request to sing alone gives no download consent. Saved recordings still play without the engine.
- Editing the part leaves its stored recording unchanged. To sing or sing again on request, use `sing` on a vocal you own with the unlocked work open in Studio. Only the person confirms changed resources. A successful render replaces the whole recording. Use separate tracks when asked to retain two interpretations.
- Check `request.state`. For `finished`, read `request.outcome.outcome`. For `claimed`, check lyrics detail again and match the newest request ID to yours in the same work before reporting progress. Tab changes leave the request on that work. A different request cannot prove what happened to yours.
- Check the kept recording in the lyrics read. A rendered line has the current recording, and `current.given` describes its inputs and any limitations. A failed request can leave an older recording. Report unavailable evidence.
- New vocals start muted. Have the person choose the mutes to compare the guide and recording over the same bars. Use `listen` and check which recording contributed. Report actual listening separately from inspection.
