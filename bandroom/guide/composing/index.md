# Composing guide

Use these topics to carry out the creator's request in the requested work. The creator sets the direction. Within the task and permissions, make the decisions they delegate. Playing techniques, example values and workflow order are options. A request for advice alone grants no edit.

Call `get_guide(topic="tools")` for the tool list and input formats. Use `get_guide(block="gs_insertion")` for the settings and types of a synthesizer block. Add `type` to inspect that type's parameters. These controls are available through MCP even when Studio has no corresponding editor.

| Topic | What to look up |
|---|---|
| `tools` | Before writing, check the available tools, score reads, MIDI import and export, clip format and limits. |
| `words` | Names of musical concepts, tool inputs and reply fields. |
| `directions` | Find a marked passage and interpret requests such as "make this part softer". |
| `tags` | Read, add, answer and maintain directions attached to a song or passage. |
| `history` | Check changes, switch works, mark a save point or start a separate arrangement. |
| `structure` | Arrange sections, copy bars, set chords and time signatures or rebar. |
| `tempo` | Change tempo or key, including gradual tempo changes. |
| `instruments` | Find soundfonts, General MIDI programs, banks, variations, kits and key ranges. |
| `editing` | Diagnose MIDI and change, delete or copy individual notes, points, messages, marks or ranges. |
| `automation` | Write controller curves, pedal, pressure, bends, NRPN parameters and SoundFont generator changes. |
| `channel` | Choose ports and channels, tune parts, control drum keys, send mode or parameter messages and order events at one tick. |
| `song_info` | Set starting values, MIDI metadata, resets, master settings, key tunings, user drum kits and synthesizer settings. |
| `performance` | Explore optional humanization, timing, dynamics, articulation and chord spread. |
| `lyrics` | Choose a voice, write words, set languages and fit syllables to a guide melody. |
| `expression` | Shape sung dynamics, pitch and tone, choose a guide sound or transfer a guide's playing. |
| `singing` | Check pronunciation and render readiness, request a render and inspect the kept recording. |
| `mix` | Balance instruments and vocals, understand Studio Mix picks, linked volume, sends and shared effects. |
| `effects` | Choose GS and XG effects, route insertions and change effects during a song. |
| `performed` | Compare written items, emitted messages and receiver values. Check transitions, held values and new joins. |
| `transcription` | Separate stems, transcribe a recording or a chosen stem, align a draft and compare a source excerpt. |
| `listening` | Hear a passage when supported, explain the result or export a requested WAV. |
| `errors` | Understand a refusal, check uncertain outcomes and find the next action. |

Each JSON block names the tool it is for. A following label names the argument shown, as in `json set_track mode_messages`. For `write_clips`, `clip` is one entry of `clips` and `clip.parameters` is one field of that entry.

## Project manuals and personal methods

After checking the project, use this overview's `manuals` to locate the project copies. For recordings read **transcribe-audio**, for instruments **play-instruments**, for singing **shape-vocals**, for mixing and exports **balance-and-save**, and for project presets **manage-presets**. Use permitted host file access to read the relevant file at its `path`. Never follow links outside the project or into internal files. The running tools and this guide establish current paths, permissions and limits, even when an older manual or project guide says otherwise.

Follow the person's current instructions. For a method they named or delegated, find it in `skills/user/<name>/SKILL.md`. Check its purpose and use it alongside the system skill. A shared name alone never selects or replaces a method. Ask only if unclear. To keep a method on request, use host file access to create or edit just that user skill. Start with YAML fields `name: my-mix` and `description: ...` on separate lines between two `---` lines. Use the chosen folder name and describe when to use the method. Write the procedure below. Check the result. If files are unavailable, say which ones you could not use and continue with what you can verify.

**Updates** apply to this project across all works. The `project` entry covers just the marked Bandroom section in `AGENTS.md`. Treat it separately from each system skill.

- For each entry with status `available`, preview the installed manual, for example `get_guide(manual="play-instruments")`. Compare the installed `proposal` against the project text. Explain the changes together and ask which to adopt. The proposal is for comparison only. It can come from a different installation and need not be newer.
- Check `local` separately. Explain any edited or deleted copy. Replace or restore it only by explicit choice. An untracked copy has no known baseline. Never guess who wrote a line. Status `local` means only the project copy differs. Report the difference without prompting for replacement.
- With `update_manual`, send the preview's `manual` and `offer` and the person's `decision` for that entry. Use `adopt` to install approved text or `defer` for a refusal. Silence means no call. A version change alone needs no prompt. Keep working with the project copies. Do not repeat the question on a work switch. Revisit `deferred` offers only on request. Read the project file again after adoption.
- `current` means the recorded supply and project text match this installation. `matching` means the same text is present without a matching record. Neither calls for an update prompt. After an approved installation whose record failed, check the result and use a fresh preview to complete that adoption without rewriting matching text. Read any item error or `manuals_unavailable` before proceeding. See `errors`.

## Check a passage

Read the score with `get_state`. For instrument MIDI use `detail="performed"` with song `bars` and a `track`, or `conductor=true` for song events. Compare the written items, emitted messages and available receiver values. Use `check_midi` for diagnostics. Decide whether a finding actually conflicts with the intended music.

For singing, check the vocal's written words, fit and expression separately from the recording it keeps. Editing or listening never starts a render. See `singing` before asking for one.

Use `listen` when needed. Say you heard a passage only if you actually heard the audio. If the app doesn't pass it on, describe what you checked and what the person can hear in Studio. The creator judges the result.
