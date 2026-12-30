# Performance choices for instrument tracks

Use these techniques when the creator wants a particular feel or has left the interpretation to you. Exact timing, even velocities and repeated patterns can be deliberate. Humanization is optional. You can change one gesture without processing the rest of the part.

## Timing

For a passage with a steady tempo, convert milliseconds to ticks with `ticks = ms × bpm × 480 / 60000`. Round to whole ticks. At 120 BPM, 10 ms is about 10 ticks. Across tempo changes, use the local tempo and verify the result in the performed read. See `tempo`.

To play behind the beat, move an attack later. To anticipate it, move it earlier. A shared offset keeps a chord together. A spread separates its notes. For example, a snare 5–10 ms late can sit behind a kick that stays on the beat. A slow string sound might need an earlier start to put its audible attack on the beat. Keep every start within its section. See `tools` for tick offsets.

The table shows a few timing options.

| Desired result | What to try |
|---|---|
| A steady pulse with small differences | Keep the reference beats fixed. Try variations of a few milliseconds on the other notes. |
| A melody that moves against the accompaniment | Offset a phrase by 5–10 ms. Compare with changing individual notes instead. |
| A rolled piano chord | Separate the attacks by 4–8 ms per note. Reverse the order or change the spacing for a different gesture. |
| A guitar strum | Space the attacks by 10–20 ms per string. The order controls the direction. |

To vary a repeated figure, try shifting a group together and adding 1–3 ms of spread within it. For repeatable variation, keep the offsets you chose or use a fixed seed when generating them. Bandroom plays the positions written in the score.

## Dynamics and phrasing

- **Stress and release.** Vary `velocity` between attacks. A change of velocity may select a different sample or change its tone. `release_velocity` controls the note-off value where a receiver uses it.
- **Phrase shape.** To bring out a line, increase velocity toward a chosen peak and ease it back down. For a subtle difference, try about 7% either side of the original level. For example, a four-bar accompaniment can swell by 3% and settle back. Keep the relative strength of accents if they should remain.
- **Sustained sound.** Velocity is fixed at the attack. Try an `expression` curve for a swell during the note, `modulation` for changing vibrato or `bend` for a pitch gesture. Their effect depends on the sound. See `automation`.
- **Balance.** Use a track's `mix` for its starting level across the song. Other tracks on the same MIDI channel can share the result. For a vocal, use `write_expression` for sung dynamics and the track's own mix for playback level. See `expression` and `mix`.

## Articulation

For a connected line, notes can meet or overlap. For a detached sound, try shortening a note to 40–60% of the gap to the next attack. A held common tone can continue through a chord change or be struck again. Two notes of the same pitch may overlap in the score, but a receiver may cut a note early. Use `check_midi` for overlaps and early endings before deciding whether to change them.

A single vocal can sing only one note at a time. On a guide, the notes that voice sings must end at or before the next sung note starts. Other notes can overlap. A consonant may take part of the preceding gap, including the time before the first vowel of the song. Allow space for a breath when wanted. Changing guide pitches, starts or lengths can leave the fit stale. Refit only on request. See `lyrics` and `singing`.

## Instrument examples

- **Piano.** Bring a melody forward by varying its velocity relative to the inner notes. For pedal, write a `sustain` curve with `step` at the intended changes. One option is to lift at a harmony change and press again just after the new chord begins. Pedal is never added automatically.
- **Guitar and harp.** Stagger chord tones for a strum or arpeggio. On guitar, alternating direction and changing which strings speak can distinguish strokes.
- **Strings.** A swell can span several notes. For delayed vibrato, hold modulation at zero before raising it. If the sound already has vibrato, listen before adding more.
- **Bass and drums.** Align attacks for a shared pulse or offset them for separation. For quieter snare ghost notes try velocities around 20–35. To alternate strong and weak hi-hat hits, try off-beats at 60–70% of the on-beat velocity. A kit's key layout and response can differ by soundfont.
- **Winds and brass.** To suggest a breath, try a gap of 100–200 ms between phrases. Some expressive sounds use breath control (CC2) from the first attack.
- **Mallets, music boxes and sequenced parts.** Compare fixed timing with small variations in attack strength. Either can serve the part.

## Check the intended change

Read the original passage and keep unrelated data. For individual edits use `patch_midi` with targets from `detail="performed"` (see `editing`). To replace a clip, start from the complete stored clip. Compare the intended changes in timing, note length, velocity and curves against the score. Check the bars around the edit for held controllers or notes crossing the boundary.

Use `listen` to compare the same passage when possible, or tell the person what to listen for in Studio. A measurement can confirm an offset or a changed velocity. The creator judges how it feels.
