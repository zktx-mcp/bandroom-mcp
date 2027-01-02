# From a recording to editable MIDI

If the creator already has a MIDI or RMIDI score, use `import_midi` directly. For a recording, identify the creator's WAV inside this project. Preserve the original. A transcription request authorizes local analysis and a new draft file. It grants no download, score edit or permission to share source audio.

## Prepare only when needed

`get_transcription()` checks audio.cpp and Dettato F16, the supported combination. One model file binds the note, evidence, grouping and drum weights. The check performs no download or analysis. When `engine_ready` is false, read `engine_unavailable`.

- Explain the missing components, purpose, total bytes, source, cache and terms together. Offer the choice only for a requested feature or advance preparation.
- After the person explicitly agrees in conversation, pass the exact `download_offer` as `consent` to `download_transcription`. If they choose **Download transcription** in Studio status, skip the tool. Either route suffices. Consent for singing is separate.
- Keep the initiating server open. Check `get_transcription` for completion or a lost reply. Only missing files are offered. A retry needs fresh agreement. Never download from another source. Unavailable components affect new analyses only.

## Make a draft

Call `transcribe(path="references/take.wav")` to start a local background run without Studio. The optional `window_hop_sec` sets the requested interval between analysis windows. The default 2 seconds follows the model’s usual schedule. A value of 4 processes fewer windows and may change the result. Bandroom adds no correction or separation.

**Keep this MCP connection open until the draft is saved.** The start reply's `run` gives its `id`, source identity, `requested` hop and `state`. Continue other work. Check `get_transcription()` later on this same connection and match the id. No polling is needed for the file to be saved. Each connection knows only its own current or latest run, independently of the work selected. Component readiness tells you whether another analysis could use these files. It does not tell you how this run ended.

- `run` is `null` until a start is accepted. While `state` is `running`, a second start here returns `TRANSCRIPTION_RUNNING` and queues nothing. The CPU engine's time allowance is 300 seconds plus ten seconds per second of input.
- On `succeeded`, check the engine, model, saved MIDI path in `draft`, its `sha256`, paired note count and `warnings`. An empty draft can mean no notes were detected. The requested hop is what Bandroom sent. The engine does not confirm how it applied that setting.
- On `failed`, read `error` and any warnings. Check uncertain file effects before another authorized attempt. A new accepted start replaces this status and leaves prior files intact.

If a start reply is lost, check `get_transcription` first. Use the source, settings and prior id to identify a new run. Never claim an ambiguous match. Disconnecting stops unfinished analysis and loses the connection's run information. After reconnecting, use permitted file access to inspect `exports/` for completed drafts. The filename contains the source stem (shortened when long), .transcription-, the run id and .mid. Preview candidates and report uncertainty before retrying.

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

Only within the creator's delegation, explain before requesting an excerpt that the connected app may pass the audio to its model provider. Use `listen_source(path="references/take.wav", start=1.25, end=4)` for the original, independently of transcription. Start and end are seconds from the beginning, rounded to the nearest frame, end excluded. The reply names the source and actual bounds and gives a WAV with the original sample rate, channels and uncompressed samples. It creates no file. Ask for a shorter range if your app cannot handle a large reply. Use `listen` for the work's common output. Only describe audio you actually heard. See `listening` for playback and export.
