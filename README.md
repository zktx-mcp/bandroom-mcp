# Bandroom

Write a song with an AI assistant in plain words. Ask it to arrange the instruments, write or fit lyrics to a melody and revise a passage you mark. Open the studio inside your AI app to hear the instruments and rendered vocals together, change sounds and balance the mix.

- **Your song** lives in one project folder on your computer. You and the assistant work on the same current song, and every edit is recorded with who made it. The assistant uses a local MCP (Model Context Protocol) server started by your AI app.
- **AI listening**: your assistant can request audio of song bars through MCP, and your app may send it to an external model.
- **Export** a standard MIDI file (`.mid`) with conductor and instrument tracks, or RMIDI (`.rmi`) with instrument sounds. Both carry lyric events; the rendered voice is not in them. You can work further on the MIDI in a digital audio workstation (DAW). The finished song, as the studio plays it with the rendered vocals, exports as a WAV file (`.wav`).

## Words used here

| Word | Meaning |
|---|---|
| Project | A folder that holds one song and everything about it. |
| Section | A named stretch of the song with a length in bars, such as `Intro`, `A` or `Chorus`. A section can come back later in the song. |
| Structure | Shared sections, their playing order and the settings for each occurrence. |
| Instrument track | A named part, such as Piano or Drums, with a starting instrument and optional instrument changes. |
| Vocal track | A named track that sings: its lyrics, the voicebank and vocoder chosen to sing them, its volume, pan, mute and lock, and the last render kept for it. It starts muted. |
| Clip | What one instrument track plays in one section. When a section comes back, its clips play again. |
| Lyrics | A vocal track's words to sing, kept apart from the notes, with their language, fitted to an instrument track's melody (its guide). The words stay when the melody changes. Ask the assistant to update their fit. |
| Voicebank, vocoder | A singing voice, and what turns its output into sound, each a folder in the project's `Resources/` folder. Parts can share them or use different ones. |
| Automation | Values that change over time while notes sound: MIDI controllers (volume, expression, sustain pedal, ...), pitch bend, channel and per-key pressure, and NRPN parameters. |
| Revision | The number of a recorded edit in the active work. Mutes and vocal renders are saved separately. |
| Agent | The assistant connected to the project. The main agent is the one you talk to. Its edits respect track ownership. |
| Style | A note kept with an instrument track on how it should be played. It does not change the sound. |
| Studio | The local web page where you see and hear the song and select tracks and bars. It opens in your AI app's embedded browser. |
| Tag, memo | A name on part of the song and notes under it, for you and the AI to talk about the music. Not in the MIDI file. Each can be deleted and restored on its own. |
| Soundfont | A file of instrument sounds the studio plays the song with. |

## Requirements

- macOS
- An AI app that can run local MCP servers over standard input and output (stdio), with an embedded browser for the studio
- Node.js 22.14.0 or later (its built-in `node:sqlite` without a flag). Bandroom runs on it; its Python part runs inside it (Pyodide), so no Python installation is needed.
- An internet connection for the default soundfont (about 40 MB) and its license. If the download fails, the project is still created. `bandroom connect` downloads that soundfont again only when `Resources/` has no default soundfont, and its license whenever that soundfont is there without it. Bandroom does not connect to the internet otherwise.

## Install

Install the `bandroom` command once for all your projects. Your assistant can run these commands from a copy of this repository.

```bash
npm ci
npm run build
npm install --global .
```

For each new project folder, `bandroom init` creates the song and writes the MCP settings your AI app uses to open it.

## Create a project

Ask your assistant to create a new project in a folder whose full path contains only ASCII characters (letters, digits and common symbols). It can run the following commands for a song in A minor.

```bash
mkdir my-song && cd my-song
bandroom init --title "My Song" --key Am --bpm 96
```

Open the project folder in your AI app. If the app reads the generated `.mcp.json`, approve the `bandroom` server when prompted. Otherwise, load the command, arguments and environment from this folder’s `bandroom` entry into the app’s local MCP settings for this project. Keep both `.mcp.json` and `.bandroom/config.json` private. They contain the token that identifies the assistant in this project.

Ask the assistant to read `AGENTS.md` and call `join` to check its role and the active work. Reopening a project, starting a new draft and restoring a backup all use that project’s existing connection.

Ask for music, for example “Write an 8-bar piano intro in A minor, slow and quiet.” Then ask the assistant to open the studio. It runs `bandroom studio` and opens the printed address in your app's embedded browser. The first address it tries is `http://127.0.0.1:8765/`.

### Refresh a connection

If you move or copy a project, or change the location of Node.js or Bandroom, ask the assistant to run `bandroom connect` in the project folder. Reload the updated entry in your app and restart the MCP server. Ask the assistant to call `join` again. If the connection fails, the assistant can check the settings with `bandroom doctor` in that folder.

When `bandroom init` or `bandroom connect` writes the entry, it saves the path to the Node.js executable running that command and the path to `dist/main.mjs` in that installation of Bandroom. The server looks for a project in its working directory and then in each parent folder. It uses the `--project` path in the entry only if that search finds no project. Tool calls use the token supplied by the app, so load the entry for the folder you are working in.

## Work in the studio

**Track** and **Mix** show the same arrangement. Switching views keeps the playhead and mutes in place. Use **Play** or Space to start and stop. Each instrument or vocal track has one row, in creation order. Names are unique across both kinds. Renaming a track keeps its place and its settings. Click a lane to jump to a bar or drag along it to move the playhead.

### Focus a part or mark bars

- In **Track**, click an instrument name to see its notes and automation. Click its sound to preview a different starting instrument. Applying it keeps any later instrument changes. If the listed file has changed, reopen the list to choose from the new file.
- The padlock on a track blocks AI edits to its contents; press it again to unlock. In **Mix** a locked track shows the padlock before its name, as part of the name; lock and unlock in **Track**. You can still mix locked tracks. Rearranging sections can change how they play. The padlock button and the speaker never focus or pick their track, and clicking a track's name keeps the bars you marked.
- To tell the assistant “change this part,” Shift+click a bar in a lane or Shift+drag across bars and lanes. The assistant can read those marks with `get_selection`. The focused part and the names picked in Mix are separate from the marked bars.
- In **Memos**, enter a title (the tag's #name), a memo or both. Press **Save** or Cmd/Ctrl+Enter to keep it. **Cancel** leaves just the selection. The assistant can read and answer memos.

### Hear lyrics sung

1. Put a compatible DiffSinger voicebank, vocoder and any pronunciation files in `Resources/`. You supply these files. Ask the assistant to make a vocal track, check the choices, name its voice and vocoder and fit its words to an instrument's melody. Several vocal tracks can follow the same guide instrument, each with its own words and voice. A locked or muted guide still supplies its melody. Mute the guide to hear the vocal without the instrument.
2. In **Track**, click the vocal track's name or choose its lyrics in the caption selector, even when the caption already shows them. Check the words and guiding melody. A caption by itself does not choose a vocal for rendering. To render, focus the vocal track with a current fit that sings at least one note, a voice and a vocoder.
3. Press **Sing** with that track's name. A progress dialog blocks studio controls while the studio renders the whole vocal, including rests. It keeps the result in the work file. The track’s lane shows the waveform. Press ⓘ for the inputs to the vocal models. The assistant can also request a render with `sing` while this studio is open. That request returns status without audio. Only you can confirm a change to previously used synthesis files.

The studio uses a pronunciation hint, then a lexicon named for the language, then the voicebank's dictionary. It reports words it cannot pronounce. It uses the voicebank’s duration and pitch models when available. Each vocal track sings one note at a time. Use separate vocal tracks for a choir. A voicebank supports at most one speaker. Its optional variance model must take phoneme durations and predict only breathiness and tension. Without one, the acoustic model must require no variance parameters.

A new vocal track starts muted. Use its speaker to switch it on after rendering. Each **Sing** renders the track again. The previous render stays until the new one succeeds. Rendering leaves the mute setting alone. Edits, listening and WAV export never start synthesis. The caption follows the written words, which can differ from the saved render. Even clearing the words or deleting the guide leaves that render at its original time. If an unmuted vocal track has no render, **Play** shows what it needs. Mute those tracks and play, render them and play when ready, or close the dialog to leave things as they are. Deleting a vocal track deletes its render.

### Balance the song

In **Mix**, click names to pick or drop instrument and vocal tracks. Shift+click a name to pick a range. Cmd/Ctrl+Shift+click adds a range. **Select all** and **Clear** act on Mix picks. When no part is picked, switching to Mix picks the focused part. Returning to Track with one part picked focuses it.

- Pick one part for **Volume** and **Pan**. An instrument also has **FX sends** for reverb, chorus and delay.
- Pick several for **Linked volume**. Drag the slider or drag a picked row's volume sideways. The levels scale together from their starting proportions, rounded to whole numbers. A starting zero stays zero. Move a nonzero part to scale the group. When the highest reaches 127, the group stops rising. Moving an unpicked row's volume picks that part alone.
- These are whole-song base levels. Written instrument automation stays in place and can override them, even a base volume of zero. Listen as you adjust during playback. If the song sends system exclusive messages given as raw bytes, you hear the new instrument levels after releasing the control. Vocal levels still preview live.
- Release to save the change as one edit, or press Escape during the adjustment to cancel.

The speaker on a track switches that instrument or vocal track off or on; it is crossed out while the track is off. The top speaker switches all tracks together; it shows a single wave when only some are off, and a question mark while the studio cannot read which are off. Mutes are saved for this work across reopening, apart from the song's edit history. They apply to studio playback, AI listening and the WAV export. If a required soundfont is unavailable, restore the file, choose the sound again or mute the affected tracks to hear the rest.

### AI listening

The assistant can request any bars as needed, even with the studio closed. Bandroom makes the audio locally with the saved mix, mutes and kept vocal renders. It skips unmuted vocal tracks with no render and reports them. An unmuted instrument that needs an unavailable soundfont blocks the output.

When a request succeeds, the audio goes only in that reply to your AI app. The app may pass it to an external model. Bandroom keeps no listening recordings or replay list and cannot tell whether the app received the audio or the assistant heard it. Playing the song sends no audio on its own.

### Keep a draft or export

- Ask the assistant to back up the active work, restore a backup by number or start a new draft. The studio header shows the project folder, work ID prefix, origin and backup summary. Hover over the work details for the full ID and backup filenames.
- A restore uses a copy and brings back the saved song, history, tags, memos, ownership, locks, mutes and retained renders. A new draft starts an empty song. The new file does not automatically carry over your creative intent. Unless you direct otherwise, the assistant continues from the last intent available in the conversation. Both operations first back up any active work. The original resource files stay in the project.
- Press **Download MIDI**, or ask for a MIDI file. The assistant exports to `common.mid` or a specific revision to `exports/`. Only **Replace** in the local dialog permits overwriting an existing file. A change of active work during confirmation stops that export.
- **Download RMIDI** checks and packages MIDI with its sounds. It needs the soundfonts even for muted tracks. To resolve collisions, a pitched sound may move to another bank or a kit to another program in the file. Check the result in your player, especially with resets, several soundfonts or a final rest. Check soundfont licenses before sharing.
- **Download WAV** for the whole song as **Play** plays it: the saved mix and mutes and the kept vocal renders, 48 kHz stereo 16-bit. Your browser saves it; nothing is written in the project. Or ask the assistant for a WAV file: it writes the same audio to `common.wav` in the project, and only **Replace** in the local dialog permits overwriting an existing one. Either way, while an unmuted vocal track has no render nothing is made and its name is given: mute it (its speaker) or render it (**Sing**) first.

## What is in a project folder

| Path | Purpose |
|---|---|
| `Work/work.bandroom` | The active song and its edit history, plus the last whole render kept for each vocal track, the resource choices and the current mutes. Keep one file with this name directly in `Work/`. If multiple work files are there, resolve that before editing. |
| `Work/NNN.name.bak` | A numbered backup of the work, made when you ask for one, and before a restore or a new draft replaces the work. You may rename the part between the number and `.bak`; a backup is found by its number. Sing requests are excluded. Folders in `Work/` are yours and are left alone. |
| `.bandroom/config.json` | Settings for this computer: the token that tells Bandroom which agent is calling |
| `Library/` | Reference material you bring in (songs, MIDI files), arranged as you like. Bandroom makes the folder and changes nothing in it. |
| `Resources/` | Soundfonts, voicebanks, vocoders and pronunciation files, arranged as you like (names not starting with `.`). Bandroom tries to download MuseScore_General (MIT) and its license at setup, checks each download against a fixed size and hash, and never puts one over a file already there. A sound chosen without naming a soundfont comes from the first eligible `.sf2` or `.sf3` file by name directly in this folder; the song keeps the soundfont each sound came from, by path and content, so adding, renaming or replacing files never changes a sound chosen before. If the selected file becomes unavailable, mute the affected track to play the rest. A sound chosen without an available soundfont must be chosen again once a file is available. For voicebanks and vocoders Bandroom reads their configuration files and checks that the model files they name are there; for **Sing** the studio server supplies the chosen files to the embedded studio, which runs the models in a Web Worker. It follows no link and reads nothing outside this folder. |
| `common.mid` | Where an export of the current song goes. It is written only when you or the assistant export, never by an edit. |
| `common.wav` | Where the assistant's WAV export of the finished song goes, written only when asked for. |
| `exports/` | Where exports of earlier revisions go |
| `AGENTS.md` | `bandroom init` writes the project instructions for the assistant. `bandroom connect` does not refresh them. Ask the assistant to read this file if your app does not load it automatically. |
| `.mcp.json` | The project’s [MCP connection](#refresh-a-connection), including the paths to Node.js, Bandroom and the project, and the agent token. Keep `.mcp.json` and `.bandroom/config.json` out of version control. |

## Commands

| Command | What it does |
|---|---|
| `bandroom init [PATH] [--title TITLE] [--key KEY] [--bpm BPM] [--time-sig SIGNATURE]` | Create a project in a folder with an optional song title, key, tempo and time signature. |
| `bandroom connect [PATH]` | Refresh only the `bandroom` entry in `.mcp.json`, preserving other entries and leaving an unreadable file alone. Reuse the main agent’s token or create one if the project settings are missing or unusable. Download Bandroom's default soundfont if `Resources/` has no default file, and its license if that soundfont is there without it. |
| `bandroom export [PATH] [--at-revision N] [-o FILE]` | Write MIDI for the latest revision or an earlier one. A file already there is replaced only if you choose **Replace** when asked. |
| `bandroom doctor [PATH]` | Check the Python runtime, project, event log, MCP entry and default soundfont list. It does not start the MCP server or test playback. |
| `bandroom studio [PATH] [--port N]` | Start the studio's server on `127.0.0.1` (first free port from 8765) and print its address, for your AI app's embedded browser. It opens no browser itself. |
| `bandroom mcp [--project PATH]` | Run the MCP server over stdio. The app supplies the arguments and environment from `.mcp.json` |

## Tools the AI uses

| Tool | What it does |
|---|---|
| `join` | The calling agent, its role, a song summary and the active work ID, time and origin |
| `get_state` | Read the summary, song, track, section, clip or notes. Use `detail="song"` for song info, chords, effects, the library and a summary of each vocal track’s fit and voice choices. Use `detail="performed"` with `bars` for timing and available synthesizer values. Use `detail="lyrics"` for a vocal track's lyrics, their fit and its render, and `detail="melody"` for the numbered notes an instrument track plays. |
| `get_guide` | The composing guide: how to use the tools and how to make notes sound played by people |
| `get_selection` | Tracks and bars marked with Shift in the arrangement |
| `set_structure` | Section grids and chords, occurrence order and settings |
| `set_song_info` | Title, starting tempo, key and time signature, and other song-wide MIDI information, system exclusive (such as GS Reset) and sequencer-specific events |
| `set_effects` | Reverb, chorus, delay and equalizer for the song’s instruments (Roland GS) |
| `create_track`, `set_track`, `delete_track` | Instrument tracks: instrument (by name or by program and bank numbers, and the soundfont it comes from), style, mix, pitch-bend range, tuning, GS part settings, channel mode messages, system exclusive and sequencer-specific events. Vocal tracks: the voicebank, vocoder and pronunciation lexicons that sing them, volume and pan |
| `get_sounds` | The soundfonts in `Resources/` and the sounds each offers. Each instrument keeps the soundfont chosen for it, even when it was the default. If a file is missing, unreadable or replaced, Play, `listen` and WAV export name the affected tracks. Switch them off to hear the rest. |
| `get_voices` | The voicebanks and vocoders in `Resources/`: what their files say of their languages, and which vocoders match which voicebank's settings |
| `write_clips` | Notes and automation on one instrument track, one clip per section |
| `write_lyrics` | A vocal track's words with their language and pronunciation marks, and their fit to an instrument track's melody. When the fit is current, MIDI carries syllables assigned to notes as lyric events on the guide instrument track and the studio times the caption to them. Play, `listen` and WAV export use the saved render at the track’s volume and pan when it is switched on. The MIDI file contains the guide instrument and no recorded voice. |
| `sing` | Ask the open studio to render a vocal track whole, as **Sing** does, and say how the request stands. No audio comes back, and changed voicebank files wait for you to confirm in the studio. |
| `create_tag`, `set_tag`, `delete_tag`, `restore_tag`, `write_memo`, `delete_memo`, `restore_memo`, `get_tags` | Tags on parts of the song and memos under them |
| `get_history` | Who changed what, and when |
| `export_midi` | Write MIDI for the latest or an earlier revision |
| `export_wav` | Write the whole song as the studio plays it to `common.wav`, once every unmuted vocal track has a render |
| `get_backups`, `backup`, `restore`, `new_draft` | List the numbered backups in `Work/` and the active work; and, only when you ask, back up the active work, restore a backup by its number or start a new draft. The work there is backed up first and must read back as the song, or nothing is replaced; once the new work is in place, a failure after that is reported with it, and the new work stays. The studio's header shows the same work and backups beside the song's title. |
| `listen` | The audio of some bars, as the studio plays the song (kept vocal renders in, what you switched off out), made by Bandroom's server (no open studio needed) and put in the answer to the AI app |

Errors include `code`, `message`, `where` and `hint`. When present, `where` names the problem area, `hint` suggests a next step and `affected` identifies sections or tracks.

## Development

The Git checkout includes the managed engine source and offline verification instructions in `engine/spessasynth_core/README.md`.

Bandroom's Python runs only in its Node host, and so do its tests: pytest comes from a development environment and runs under Pyodide through `tests/pyodide.mjs`. The Node tests in `test/` check the protocol, the studio's server and every check that waits on the host (`tests/waiting/`).

```bash
npm ci
npm run build
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
node tests/pyodide.mjs .venv/lib/python3.11/site-packages
node --test test/
```

## License

MIT, see [LICENSE](LICENSE). The studio's sound engine is SpessaSynth (Apache-2.0) with fflate (MIT) and stb-vorbis (Apache-2.0), the server reads YAML with yaml (ISC), and the studio sings with ONNX Runtime Web (MIT); their licenses are in `bandroom/studio/static/vendor/`. Its core file is spessasynth_core 4.4.16 as Bandroom changed it; `bandroom/studio/static/vendor/README.md` says which file changed and from what release. The default soundfont, MuseScore_General (MIT), is downloaded into each project folder with its license.
