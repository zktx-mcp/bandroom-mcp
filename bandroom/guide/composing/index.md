# Composing guide

How to write music with the Bandroom tools so that it sounds played by people, not rigid and mechanical.

| Topic | Read it when |
|---|---|
| `words` | A term in the tools or this guide is new to you: what section, clip, automation, revision, agent, role and the rest mean. |
| `tools` | Before you write anything: what each tool does, how to read and build a song, the structure, how notes are written, the limits. |
| `instruments` | You choose an instrument: the General MIDI names and numbers, the drum numbers, the sounds of a soundfont and the keys each has a zone for. |
| `editing` | You correct, delete, move or copy single notes, curve points, messages or marks, or a range of them, or look for what the MIDI does that nobody meant. |
| `automation` | You shape what happens while notes sound: expression (crescendo on held notes), vibrato, pitch bend of the track or of one key, pedals, tone, pressure on one key, NRPN parameters and a sound's generators. |
| `channel` | You choose the MIDI port and channel a track, a note or a curve goes to, let tracks share a channel, use more than 16 channels, tune an instrument track (a little sharp, an octave down, its vibrato depth, a scale of its own), change how its part on a GS or XG synthesizer responds, set single keys of its drum kit, make it play one note at a time, send all notes off or a single bank, program, parameter or bend message, order what falls on one tick, or say where a MIDI track ends. |
| `mix` | Balance instrument and vocal tracks, understand studio Mix picks and linked volume, or set a track's effect sends and the song's reverb, chorus, delay and equalizer. |
| `effects` | A track is to play through an overdrive, a rotary speaker, a wah or another insertion effect, the song uses Yamaha XG's effects, or an effect changes during the song. |
| `song_info` | You change the title, starting values or the file's copyright, markers, cue points and texts; what the whole synthesizer keeps (a reset message such as GS Reset, master volume and tuning, the pitch of single keys, a drum kit of your own, the studio synthesizer's own settings) or sequencer-specific events. |
| `structure` | Write sections and their order, copy or repeat a section, give anything an address, set chords or keys, or rebar. |
| `tempo` | You change the tempo: instant changes, ritardando and accelerando, a held note. |
| `performed` | After a change, you check what plays where you did not write: values that reach later bars, new joins, transitions, kept points; or you read every message a track sends and the written item each comes from. |
| `performance` | You have notes and want them to sound played: timing, dynamics, chord spread, lengths, and the habits of each instrument. |
| `lyrics` | The song has words to sing: make a vocal track with its voice, write its words apart from the notes with their language, and fit them to a melody, verse by verse, again on request when the melody changes. |
| `expression` | You shape how a vocal track sings: loudness, bends, vibrato, slides between notes, the voice's tone, single sounds; or its guide's playing is to reach the voice, and which sound suits such a guide. |
| `singing` | A vocal track is to be heard: when it is rendered whole and played, how its words are said, asking with `sing`, and reading what was rendered. |
| `directions` | The person made a selection and asked for a change in musical terms or plain words: crescendo, softer, staccato, accent, looser, thinner. |
| `tags` | You want to mark a part of the song with a name and a memo, read what the person wrote there, or answer them. |
| `history` | Check who changed what, switch works, mark a save point or start a separate arrangement. |
| `listening` | You want to listen, or the person asks for the finished song as a WAV file: what `listen` and `export_wav` give, what the person hears, and what you may say you heard. |
| `errors` | A call was refused: what each error code means and what to do. |

Call `get_guide` with one of these names to read it. With `block` instead (`get_guide(block="gs_insertion")`, and `type` for one of its types) it lists every setting of one part of the synthesizer, the values each takes and the system it plays in. Each example in the guide starts with the tool it is for (`json set_structure`), and the argument when it shows only that one (`json set_track mode_messages`); `clip` is one entry of `write_clips`'s `clips`, and `clip.parameters` one field of it.

## Project manuals and personal methods

After checking the project, use this overview's `manuals` to locate the project copies. For instruments read **play-instruments**, for singing **shape-vocals**, for mixing and exports **balance-and-save**, and for project presets **manage-presets**. Use permitted host file access to read the relevant file at its `path`. Never follow links outside the project or into internal files. The running tools and this guide establish current paths, permissions and limits, even when an older manual or project guide says otherwise. The creator and their delegated assistant decide the musical choices. Treat playing suggestions and workflow order as options.

Follow the person's current instructions. For a method they named or delegated, find it in `skills/user/<name>/SKILL.md`. Check its purpose and use it alongside the system skill. A shared name alone never selects or replaces a method. Ask only if unclear. To keep a method on request, use host file access to create or edit just that user skill. Start with YAML fields `name: my-mix` and `description: ...` on separate lines between two `---` lines. Use the chosen folder name and describe when to use the method. Write the procedure below. Check the result. If files are unavailable, say which ones you could not use and continue with what you can verify.

**Updates** apply to this project across all works. The `project` entry covers just the marked Bandroom section in `AGENTS.md`. Treat it separately from each system skill.

- For each `available` entry preview that manual, for example `get_guide(manual="play-instruments")`. Compare the installed `proposal` against the project text. Explain the changes together and ask which to adopt. The proposal is for comparison only. It can come from a different installation and need not be newer.
- Check `local` separately. Explain any edited or deleted copy and obtain explicit permission to replace or restore it. An untracked copy has no known baseline. Never guess who wrote a line. Status `local` means only the project copy differs. Report the difference without prompting for replacement.
- With `update_manual`, send the preview's `manual` and `offer` and the person's `decision` for that entry. Use `adopt` to install approved text or `defer` for a refusal. Silence means no call. Keep working with the project copies. Do not repeat the question on a work switch. Revisit `deferred` offers only on request. Read the project file again after adoption.
- `current` means the recorded supply and project text match this installation. `matching` means the same text is present without a matching record. Neither calls for an update prompt. After an approved installation whose record failed, check the result and use a fresh preview to complete that adoption without rewriting matching text. Read any item error or `manuals_unavailable` before proceeding. See `errors`.

## Listening, and working without it

You can write notes and measure them. You hear the result only if your app actually plays you the audio `listen` gives (see `listening`). Either way, the person's ears decide.

- Write a little, let the person listen in the studio, change it, repeat.
- Use numbers to catch mistakes (overlapping notes, notes stuck exactly on the beat grid), not as proof that it sounds good.
- When you report, separate what you checked, what you actually heard and what you could not check. Audio that Bandroom put in an answer to your app is not proof that your app received it or that you heard it.

## Order of work

1. Read the song with `get_state` (see `tools`).
2. Write the notes: chords, lines, accompaniment.
3. Humanize the instrument tracks (see `performance`): small changes to timing, loudness and length that make notes sound played. Keep it a separate step from writing the notes, so the feel can change without rewriting the music.
4. Add what the notes alone cannot say: automation, the mix, tempo changes (see `automation`, `mix`, `tempo`).
5. For vocals, fit each track’s words to its guide melody (`lyrics`) and write how they are sung where the person asks for it, the guide's own playing a first take of it (`expression`, with the sounds that make a guide play like a voice). To hear the result, render the track in the open studio and have the person switch it on (`singing`).
6. Check the numbers and ask the person to listen after the studio shows the expected revision. Check any playback or export warning separately.
