# Separate a recording or make editable MIDI

If the creator already has a MIDI or RMIDI score, use `import_midi` directly. For a recording, identify the creator's WAV inside this project. Preserve the original. You can separate the recording into four WAVs, transcribe a complete recording, or transcribe a chosen stem. Each operation runs locally on request, preserves previous results and grants no permission to download components, change a score or share audio.

## Prepare only when needed

On a Mac, use Apple silicon with arm64 Node.js and macOS 13.3 or later. Check the reported program build and model. Readiness covers the files on this machine. Check the actual run for success, especially after a change of computer or operating system.

- `get_transcription()` checks audio.cpp and Dettato F16. One model file binds the note, evidence, grouping and drum weights.
- `get_separation()` checks the same program and HTDemucs Q8. Each task works without the other model. Checking starts no download or analysis.
- If `engine_ready` is false, read `engine_unavailable`. Offer preparation only for the requested feature. Explain the missing files, purpose, bytes, source, cache and terms together. Reuse verified components.
- Only after the person agrees in conversation, pass that task’s exact `download_offer` as `consent` to `download_transcription` or `download_separation`. If they chose the corresponding download in Studio status, skip the tool. Each offer covers one attempt for that purpose. Keep the initiating server open. Check the corresponding getter after starting, failure or a lost reply. Ask again before retrying.

## Follow a run

**Keep this MCP connection open until the result is saved.** Note the start reply’s `run.id` and source identity. Continue other work and check the corresponding getter later. Match the id before using the result. Each getter keeps this connection’s current or latest run of that kind, independently of component readiness and the selected work.

- A null `run` means no start of this kind has been accepted. While either task is `running`, another start here is refused without queuing. Saving requires no polling. Each CPU model gets 300 seconds plus ten seconds per second of input.
- For `succeeded`, check the engine, model, files and warnings. For `failed`, read the error and any cleanup warnings. Inspect uncertain file effects before another authorized attempt.
- After a lost reply, check the relevant getter first. Compare the source, settings and id with the prior run. Disconnecting stops unfinished analysis and loses this connection’s run information. After reconnecting inspect `exports/` through permitted file access for completed results. Report ambiguous matches before retrying. Ask for a new path if the person moved a file.

## Separate stems

For a mono or stereo WAV call `separate_stems(path="references/take.wav")`. Check `get_separation()` for that id. HTDemucs has no musical settings here. It estimates vocals, drums, bass and other instruments. Sounds can leak between parts or disappear. Separation can help isolate an attack and can also introduce false notes when transcribing.

The run reports the source rate and the resulting `rate` and `frames` per stem. A different source rate requires local conversion of a temporary copy, with 30 seconds plus the input duration allowed. Converting a low-rate source cannot restore missing high frequencies. All four WAVs keep the source channel count and start at source time zero. They use 44.1 kHz float32 samples, about 339 MB together for four minutes of stereo plus temporary space during analysis.

On success use `run.stems` paths keyed by `vocals`, `drums`, `bass` and `other`. Each filename includes the recording name (shortened when long), part and separation id inside `exports/separation-<id>/`. Give the person the paths to play locally or follow the excerpt rules below. Separation alone ends here. For a requested MIDI draft pass just the chosen path to `transcribe`. Repeat only for additional chosen parts. The WAVs stay available outside the mix.

## Make a draft

Call `transcribe(path="references/take.wav")` with the recording or chosen stem path. The optional `window_hop_sec` sets the interval requested between analysis windows. The default 2 seconds follows the model’s usual schedule. A value of 4 processes fewer windows and may change the result. Check `get_transcription()` for the matching run. The engine does not confirm how it applied the requested hop.

Check the saved MIDI path in `draft`, its `sha256`, paired note count and warnings. The filename contains the source basename (shortened when long), .transcription-, the run id and .mid. An empty draft can mean no notes were detected.

Notes may be missing or extra, especially at the beginning. Parts may be grouped incorrectly. Pitched velocities reflect detection confidence. Drum velocities are estimates. Drum detection requires at least 40 kHz at the model input. Linear resampling can change detections. The MIDI tempo supplies a file clock and does not identify the recording's musical tempo.

## Place selected parts

Confirm the intended work. Preview the draft path with `import_midi` and `preview=true` before an authorized import. Use the preview's part numbers with `tracks` for a selection. Before writing, follow the MIDI files instructions in `tools`. Compare each chosen port and channel with the work’s track details. Explain any matches and the receiving sections’ transposition. If the intended result is unclear, ask first. Alignment changes timing only. A written C in a section with `transpose` set to 2 still plays as D.

- In an empty score keep the engine MIDI timing. For an ordinary overlay, positions follow quarter notes from the song start.
- **Only when asked to align a transcription to a work with sections**, give `transcription_origin` to the import. This is the song bar:beat:tick where source time zero belongs. For example, `transcription_origin="3:1:0"` starts the recording's clock on bar 3. The work keeps its tempo, meter and key maps. Omit `sections`, `quantize` and file map choices. Use no origin for preview.
- The import converts each source time to the nearest whole song tick at 480 ticks per quarter. Note starts and ends are converted independently. A very short note can last zero ticks. Check the reply and inspect the result. The original MIDI file stays intact. If the passage would run past the end, agree on sufficient bars before importing.
- Ordinary imports can retain fractional ticks. Singing requires whole ticks at sung boundaries. If the draft will guide vocals, consider establishing sections and tempo first and requesting aligned placement. Earlier fractional data can still limit singing or MIDI export.

Only the person can unlock an imported track in Studio for AI editing. Use `get_state` and `patch_midi` within the assignment. See `editing` for individual targets. To add a different part, a locked track can remain a read-only reference.

## Compare a passage

Give the person the source path and passage times for their usual audio player. Identify the corresponding work and bars in Studio. For aligned material use the placement time and `get_state(detail="performed", bars="3-4")` to relate source seconds to song bars. Check again after edits because tempo or arrangement changes can move the correspondence.

Only within the creator's delegation, explain before requesting an excerpt that the connected app may pass the audio to its model provider. Use `listen_source(path="references/take.wav", start=1.25, end=4)` for the original or a chosen stem, independently of transcription. Start and end are seconds from the beginning, rounded to the nearest frame, end excluded. The reply names the source and actual bounds and gives a WAV with the original sample rate, channels and uncompressed samples. It creates no file. Ask for a shorter range if your app cannot handle a large reply. Use `listen` for the work's common output. Only describe audio you actually heard. See `listening` for playback and export.
