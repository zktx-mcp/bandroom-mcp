# Directions for a passage

Start with what the creator wants to hear and where. A description like "the piano covers the voice" can be a request for an assessment, a mix change or a different part. Follow the conversation. Ask only when the distinction still matters. A request for advice alone authorizes no edit.

## What they selected

Use `get_selection` for "here" or "this part". The person can use Select bars or Shift+drag on Studio lanes to mark tracks and whole bars. Shift+click marks one bar. Track focus and Mix picks are separate and are not reported. The person can also name a passage directly, such as `Piano@9-16` for song bars or `Drums@A` for section A.

Read `selection` in the reply. It is null when nothing is marked. Read these fields when present.

- `tracks`, `bars`, `from_bar`, `to_bar` and `labels` such as `Grand Piano@9-16, Lead Vox@9-16`. These bars count over the song from 1.
- `sections`, with `bars_in_section` for positions in a clip or list, and `whole_section` when all the section's playing bars are selected.
- `written_into` when notes started earlier and extend into the selection. It gives their source section and count per track. Check the earlier clip before touching those notes. Pedals and mode messages can change how long a sound lasts.
- `song_changed_since`, comparing the current revision with `selected_at_revision`. Even a memo can advance the revision. Verify that the marked bars still contain the intended music.

## The person's own words

Read `get_tags()` for passage and whole-song memos. Read part names in the text. Check for overlapping or missing ranges and ask when meanings conflict. Interpret memos in context, giving priority to the creator's current request. If "lift it" means stronger attacks here, that need not set a rule for the whole song.

Keep a lasting direction for this song on the intended bars or the whole song with a tag. To revise your own memo use `write_memo` with its number. If the person wrote or rewrote it, reply separately or ask them to edit it. See `tags`. A reusable method belongs in a user skill when requested. Never turn a one-time clarification into an automatic edit or standing instruction.

## Choose the scope of the change

- **Instrument notes or curves.** Use `get_state` with `detail="performed"`, `track` and song `bars`. Take individual targets from `written.items` for `patch_midi` (see `editing`). For new material edit the complete `clip` from `detail="clip"` and send it with `write_clips`. Preserve unrelated entries. Check shared channels and whether a curve will affect the next passage.
- **How a vocal phrase is sung.** Read `detail="lyrics"` and its guide's `detail="melody"`. With a current fit use `write_expression` on the vocal you own. Options include `dyn` for a swell, `accent` for stress, `glide` or `bend` for a scoop and `vibrato` for a held note. This leaves the guide and recording unchanged. A new render is needed to hear new expression. See `expression` and `singing`.
- **A whole track.** Use `set_track` for base levels, pan or sends on either kind of track. Studio's linked volume belongs to the person. `set_effects` changes effects shared across the song. See `mix`.
- **Repeated music.** Each section plays once. Its copies can be edited independently. Establish which appearances the person means. A note can extend beyond a section, and values can carry into later sections.

## Changing the arrangement

For a change of playing order use `set_structure` with `order` and, for each repeat, a new section using `copy_of` and optionally `copy_bars`. See `structure`. Read song detail first for affected vocals and guides, including muted and locked tracks. A copy can carry sung words and expression along with the guide. Check `copy_tracks` and ownership. Changing a guide's melody can leave a fit stale. Explain consequences outside the request before proceeding. Only the person can unlock a track.

Compare the performed bars before and after each new join. Tempo, key, controllers, bends and sounds can continue across it. Recheck the selection, each affected fit and `expression.not_sung`. A saved vocal keeps its original timing. Listening to it cannot verify a future render.

## Ways to interpret a direction

These are options for instrument tracks. Use the creator's phrasing and the selected sound's response. The example values are starting points. Keep velocity within 1–127 and controller levels within 0–127. Change notes, timing or arrangement only where delegated.

### Loudness

| Direction | Possible approach |
|---|---|
| Crescendo or decrescendo | For successive attacks, raise or lower velocities across the passage, for example by 25–40 overall. For a held note, use an `expression` curve if the sound responds. A straight ramp and a smooth curve give different shapes. |
| Swell | Rise toward a chosen note, then fall. Preserve existing accents when scaling a phrase. |
| Subito piano or forte | Change level at the intended attack without a preceding ramp. |
| Softer or louder | For example, scale existing velocities to 70–80% for softer attacks. This can change the tone. For a balance change across the song, adjust the track's base volume instead. |
| Fade | Shape a volume or expression curve. Let it hold or write the next passage's starting level as intended. Removing voices changes the arrangement. |

### Length and attack

| Direction | Possible approach |
|---|---|
| Staccato or tenuto | Try 40–60% of the interval to the next note for detached playing, or 95–100% for a held note. |
| Legato | Let notes meet or slightly overlap. Notes sung by one vocal must not overlap in time. |
| Vibrato | Try a `modulation` curve from 0 to 30–70 during a held note. Check whether the sound responds. |
| Scoop or fall | Use a `bend` curve within the active range. For example, rise from 0.3–1 semitone below the note to zero in 60–120 ticks. See `channel`. |
| Pedal | Use `sustain` with `step` for down (127) and up (0). Check where it should lift, including across section boundaries. See `automation`. |
| Accent, marcato or sforzando | Try adding 15–25 velocity to the attack or shortening it relative to its neighbours. |
| Fermata | To hold one note, change its duration. To slow the instruments together, shape the section's `tempo_map`. The stored vocal recording keeps its timing. |

### Feel, time and texture

- **Looser or tighter.** Vary the intended attacks or bring them closer to the grid. For a laid-back or ahead-of-beat feel, try moving a group 5–15 ms later or earlier. See `performance` for conversion to ticks.
- **Ritardando or accelerando.** Place a tempo mark at the start and one with `ramp` at the destination. An ending might slow to 70–80% over 2–4 bars. A tempo persists until changed. Read the current `tempo_map` before replacing it with `set_structure`. See `tempo`.
- **Thinner or fuller.** Change inner voices, octave doublings or chord spacing. For a simpler or busier rhythm, change passing notes, rests or off-beat figures. Never remove a whole track to thin one passage.

Read the changed material back. Report the tracks, bars and audible intent in the creator's terms, with values when helpful. Say which work, bars and revision you actually heard or what the person can check in Studio (see `listening`).
