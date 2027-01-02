---
name: transcribe-audio
description: Transcribe a project WAV to a MIDI draft, compare the source with a Bandroom performance and rearrange selected parts.
---

# Rearrange a recording

Read `get_guide("transcription")` and `get_guide("tools")`. Follow the creator’s instructions about what to preserve, change and share. For a MIDI score, skip the analysis steps.

1. Identify the project WAV and the intended work separately. Check `get_transcription`. If components are missing, explain the complete offer and obtain explicit download consent once, in conversation or Studio. Never use a singing offer for transcription.
2. Start `transcribe` and note the returned run id. Ask the person to keep this connection open. Continue other work during analysis. Check `get_transcription` later and match that id. A running analysis saves the file on completion without polling. If the start reply was lost, compare the source, settings and id against the prior status. Report failure or ambiguity before retrying. After a disconnect, inspect `exports/` with permitted file access for completed drafts. Unfinished runs stop and status is lost.
3. Use `import_midi` with `preview=true`. Explain suspected missing notes, extra attacks or combined instruments as estimates. Before importing, compare selected preview ports and channels against each other and existing instrument track details, including setup and other destinations. Name any matches. Explain how a program change, pedal or shared note can affect even a locked part. Keep deliberate sharing and ask before writing if the effect is unclear. Inspect each receiving section's `transpose` and explain its effect on playback. Import only the authorized parts. To keep source timing against existing bars, use the requested `transcription_origin` and explain whole-tick placement. For a new work without sections use the file clock.
4. For example, to check a missing first chord, give the person the source path and exact times to audition in their own player and the work and bars to play in Studio. Before a delegated `listen_source` request explain possible disclosure to the model provider. Compare with `listen` and a performed read. State what you actually heard. Do not automatically add notes, quantize, change sounds or adjust tempo.
5. To correct an imported track, wait for the person to unlock it. Use `patch_midi` for the intended targets or add a separate authorized part. Reopen the intended work when requested, confirm it with `join`, then check the edited passage and surrounding material. Compare by ear when possible. Export MIDI for further editing or the requested mix with `export_wav` only on request.
