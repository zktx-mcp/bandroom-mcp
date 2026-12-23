# Bandroom

Bandroom lets an AI assistant write music with you. You ask for music in plain words; the AI writes it as MIDI through Bandroom's tools; you listen to it in the studio, inside your AI app, point at parts to change, and take the finished MIDI file into your music software.

- **What comes out** — A standard MIDI file (`.mid`) with a conductor track and instrument tracks. For recorded audio, open the MIDI file in a digital audio workstation (DAW). The studio can also download an RMIDI file (`.rmi`) with embedded sounds. Check the downloaded file in the intended player, especially if the song uses resets, several soundfonts or a final rest.
- **How the AI connects** — Your AI app starts a local MCP (Model Context Protocol) server for the project and calls its tools.
- **Where it runs** — On your computer. Each project folder holds one song and its history. You can undo changes to the song. Tags and memos have their own delete and restore commands.

## Words used here

| Word | Meaning |
|---|---|
| Project | A folder that holds one song and everything about it. |
| Section | A named stretch of the song with a length in bars, such as `Intro`, `A` or `Chorus`. A section can come back later in the song. |
| Structure | Shared sections, their playing order and the settings for each occurrence. |
| Track | A named part, such as Piano or Drums, with a starting instrument and optional instrument changes. |
| Clip | What one track plays in one section. When a section comes back, its clips play again. |
| Lyrics | Words to sing, kept apart from the notes under a name (one per verse or part), with their language and the voicebank and vocoder chosen to sing them. The AI fits them to a track's melody; when the melody changes, the words stay and the AI fits them again. |
| Voicebank, vocoder | A singing voice, and what turns its output into sound, each a folder in the project's `Resources/` folder. Parts can share them or use different ones. |
| Automation | Values that change over time while notes sound: MIDI controllers (volume, expression, sustain pedal, ...), pitch bend, channel and per-key pressure, and NRPN parameters. |
| Revision | The number of a change. Every change gets the next number. |
| Agent | An AI app connected to the project. The main agent is the one you talk to; it may change the song. |
| Style | A note kept with a track on how it should be played. It does not change the sound. |
| Studio | The local web page where you see and hear the song and select tracks and bars. It opens in your AI app's embedded browser. |
| Tag, memo | A name on part of the song and notes under it, for you and the AI to talk about the music. Not in the MIDI file; undo and revert do not touch them. |
| Soundfont | A file of instrument sounds the studio plays the song with. |

## Requirements

- macOS
- An AI app that can run local MCP servers over standard input and output (stdio), with an embedded browser for the studio
- Node.js 22.14.0 or later (its built-in `node:sqlite` without a flag). Bandroom runs on it; its Python part runs inside it (Pyodide), so no Python installation is needed.
- An internet connection when creating a project, to download its soundfont (about 40 MB) and that soundfont's license. `bandroom connect` downloads that soundfont again only when `Resources/` has no default soundfont, and its license whenever that soundfont is there without it. Bandroom does not connect to the internet otherwise.

## Install

From a copy of this repository:

```bash
npm ci
npm run build
npm install --global .
```

This installs the `bandroom` command. The `.mcp.json` entry `bandroom init` writes starts this Node.js with this copy's `dist/main.mjs`.

## Create a project

The folder's full path must contain only ASCII characters (letters, digits and common symbols).

```bash
mkdir my-song && cd my-song
bandroom init --title "My Song" --key Am --bpm 96
```

Then:

1. Open the project folder in your AI app. If it reads `.mcp.json`, approve the `bandroom` server when prompted. Otherwise, use the app’s local MCP settings to load the command, arguments and environment from the `bandroom` entry. Keep the token private. Ask the assistant to read `AGENTS.md` and call `join` when it starts working on the project.
2. Ask for music, for example: "Write an 8-bar piano intro in A minor, slow and quiet."
3. Ask to hear it, for example: "Open the studio." The assistant runs `bandroom studio`, which starts a local server and prints its address (`http://127.0.0.1:8765/` unless that port is busy), and opens that address in your AI app's embedded browser. The studio is not opened in an external browser.
4. In the studio, hold Shift and drag over tracks and bars to select them (Shift+click selects one bar), then tell the assistant what to change there ("make this part louder"). A click or a plain drag moves the playhead instead. Selecting opens a new memo under **Memos**: give it a title (the tag's #name), a memo or both and press **Save** (Cmd/Ctrl+Enter) to keep it as a tag; **Cancel** keeps only the selection. The assistant can read and answer memos too.
5. Click a track’s sound to try sounds in the studio. Applying one takes that sound from the very file the list was read from: if another file was put at that path since, nothing changes and the studio says so; open the list again to see the sounds of the file there now.
6. To take the song into your DAW, press **Download MIDI** in the studio, or ask the assistant for a MIDI file: it writes `common.mid`, or a specific revision to `exports/`. If a file is already there, a dialog on your computer asks whether to replace it. Only **Replace** replaces it, and only while the song is still the active work: after a restore or a new draft meanwhile, no file is written.
7. AI listening is on in a new project, and `bandroom init` says so; to turn it off, or on again, open **AI listening** in the studio. While it is on, the AI can ask for the audio of any bars; Bandroom makes that audio itself, so the studio does not need to be open. Bandroom puts that audio in its answer to your AI app, which may pass it on to an external model; Bandroom cannot tell whether the app received it or the AI actually heard it. Bandroom keeps no copy of that audio: it is what Play plays for the same bars.
8. **Download RMIDI** checks and packages MIDI with its sounds. If numbers collide, the file can select a pitched sound at a different bank or a kit to another program. The studio shows those changes or explains why it cannot supply the file. Check it in the intended player and check soundfont licenses before sharing.
9. To hear lyrics sung, put a DiffSinger voicebank and a vocoder in `Resources/`, and any pronunciation lexicon you want a language's words looked up in (the AI names it in the lyrics' `lexicons`; Bandroom ships none), and ask the AI to fit the lyrics (see the guide's `lyrics`). A word is said by its phoneme hint (keys of the voicebank's phoneme table, such as `ko/a`), else the lexicon named for its language, else the voicebank's own dictionary of that language; words none of these says are named before anything is sung. With those lyrics shown in the caption, press **Sing**: the studio renders the whole part on your computer with that voicebank, rests silent, using its duration and pitch models when it has them, and keeps the render with the project. Nothing else renders: an edit or the AI's listening never does. When you press Play while a lyrics part is switched on and has no current render, a dialog names it and lets you mute it and play, or render it and play; closing the dialog changes nothing. The AI can ask the open studio to render (`sing`); it gets no audio from that, and it cannot confirm changed voicebank files for you. The lyrics then have a vocal track of their own below the instrument tracks, with their waveform; Play plays it, and the audio given to an AI that may listen has it; the MIDI file does not have it. The guide instrument, the track whose melody it is fitted to, only guides it: it plays, and is switched off, on its own. When the words, voice, vocoder, lexicon, notes or tempo change, the render is out of date and is never played until the whole part is rendered again; when the voicebank's files change, **Sing** says so before it renders with them. The AI can set how loud the render is and where it sits (`write_lyrics` mix). **M** switches a track or a lyrics part off, and the **M** above the heads all of them, for Play and AI listening alike, until switched on again; the song itself is not changed. Limits: one note at a time; a voicebank's variance model, when it has one, must take phoneme durations and predict breathiness and tension, and nothing more (with none, its acoustic model must not ask for any variance parameter); one speaker per voicebank.

## What is in a project folder

| Path | Purpose |
|---|---|
| `Work/work.bandroom` | The song you are working on, the project's one active work: every change to it in order, with the last render made in the studio of each lyrics part and what you switched off (**M**), apart from the song's history. The studio and the AI name the same work. |
| `Work/NNN.name.bak` | A numbered backup of the work, made when you ask for one, and before a restore or a new draft replaces the work. You may rename the part between the number and `.bak`; a backup is found by its number. Folders in `Work/` are yours and are left alone. |
| `.bandroom/config.json` | Settings for this computer: the token that tells Bandroom which agent is calling |
| `.bandroom/listening/` | Whether you let an AI listen in this project |
| `Library/` | Reference material you bring in (songs, MIDI files), arranged as you like. Bandroom makes the folder and changes nothing in it. |
| `Resources/` | Soundfonts, voicebanks and vocoders, arranged as you like (names not starting with `.`). Bandroom tries to download MuseScore_General (MIT) and its license at setup, checks each download against a fixed size and hash, and never puts one over a file already there. A sound chosen without naming a soundfont comes from the first eligible `.sf2` or `.sf3` file by name directly in this folder; the song keeps the soundfont each sound came from, by path and content, so adding, renaming or replacing files never changes a sound chosen before. A track whose soundfont is gone or replaced is named before Play and not played; switch it off to hear the rest. For voicebanks and vocoders Bandroom reads their configuration files and checks that the model files they name are there; for **Sing** the studio's server hands the files of the lyrics' voicebank and vocoder to the studio page, which runs the models. It follows no link and reads nothing outside this folder. |
| `common.mid` | Where an export of the current song goes. It is written only when you or the assistant export, never by an edit. |
| `exports/` | Where exports of earlier revisions go |
| `AGENTS.md` | Project instructions for the assistant. Ask it to read this file if your app does not load it automatically. |
| `.mcp.json` | Local MCP server settings include the Node.js and Bandroom copy that run the server, this folder and the token. Keep it out of version control. If you move the folder or reinstall Bandroom, run `bandroom connect` in the folder. It changes only the `bandroom` entry and leaves a file it cannot read as it is |

## Commands

| Command | What it does |
|---|---|
| `bandroom init [PATH]` | Create a project in a folder |
| `bandroom connect [PATH]` | Rewrite the `bandroom` entry of `.mcp.json` for this project and this Node.js. Download Bandroom's default soundfont if `Resources/` has no default file, and its license if that soundfont is there without it. |
| `bandroom export [PATH] [--at-revision N] [-o FILE]` | Write MIDI for the latest revision or an earlier one. A file already there is replaced only if you choose **Replace** when asked. |
| `bandroom doctor [PATH]` | Check the runtime, the project and its files |
| `bandroom studio [PATH] [--port N]` | Start the studio's server on `127.0.0.1` (first free port from 8765) and print its address, for your AI app's embedded browser. It opens no browser itself. |
| `bandroom mcp [--project PATH]` | Run the MCP server over stdio. The app supplies the arguments and environment from `.mcp.json` |

## Tools the AI uses

| Tool | What it does |
|---|---|
| `join` | Which agent is calling, its role, and a summary of the song |
| `get_state` | Read the summary, song, track, section, clip or notes. Use `detail="song"` for song info, chords, effects, the library and the song's lyrics. Use `detail="performed"` with `bars` for timing and available synthesizer values. Use `detail="lyrics"` for lyrics, their fit and their render, and `detail="melody"` for the numbered notes a track plays. |
| `get_guide` | The composing guide: how to use the tools and how to make notes sound played by people |
| `get_selection` | The tracks and bars selected in the studio |
| `set_structure` | Section grids and chords, occurrence order and settings |
| `set_song_info` | Title, starting tempo, key and time signature, and other song-wide MIDI information, system exclusive (such as GS Reset) and sequencer-specific events |
| `set_effects` | The song's reverb, chorus, delay and equalizer (Roland GS) |
| `create_track`, `set_track`, `delete_track` | Tracks: instrument (by name or by program and bank numbers, and the soundfont it comes from), style, mix, pitch-bend range, tuning, GS part settings, channel mode messages, system exclusive and sequencer-specific events |
| `get_sounds` | The soundfonts in `Resources/` and the sounds each offers. A track keeps the soundfont its sound was chosen from, the default one too, and plays only that file: a track whose file is missing, unreadable or replaced is named before Play and `listen`, and the rest plays once you switch it off. |
| `get_voices` | The voicebanks and vocoders in `Resources/`: what their files say of their languages, and which vocoders match which voicebank's settings |
| `write_clips` | Notes and automation, one clip per section |
| `write_lyrics` | Lyrics with their language, pronunciation marks, voicebank and vocoder, and their fit to a track's melody. The MIDI file carries the sung syllables as lyric events, and the studio shows them as a caption. In the studio the voicebank renders the whole lyrics part (**Sing**); the render is kept with the project and Play and `listen` mix it at the lyrics' mix (volume and pan). The MIDI file has no voice: the track plays its instrument. |
| `sing` | Ask the open studio to render lyrics whole, as **Sing** does, and say how the request stands. No audio comes back, and changed voicebank files wait for you to confirm in the studio. |
| `create_tag`, `set_tag`, `delete_tag`, `restore_tag`, `write_memo`, `delete_memo`, `restore_memo`, `get_tags` | Tags on parts of the song and memos under them |
| `get_history`, `revert` | Who changed what; undo, redo, or revert to an earlier revision |
| `export_midi` | Write MIDI for the latest or an earlier revision |
| `get_backups`, `backup`, `restore`, `new_draft` | List the numbered backups in `Work/` and the active work; and, only when you ask, back up the active work, restore a backup by its number or start a new draft. The work there is backed up first and must read back as the song, or nothing is replaced; once the new work is in place, a failure after that is reported with it, and the new work stays. The studio's header shows the same work and backups beside the song's title. |
| `listen` | Only while AI listening is on (it is in a new project; you turn it off in the studio): the audio of some bars, as the studio plays the song (current renders in, what you switched off out), made by Bandroom's server (no open studio needed) and put in the answer to the AI app |

Errors come back as `{code, message, where, hint}`. `where` points at the wrong input; `hint`, when there is one, is the next step that fixes it.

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
