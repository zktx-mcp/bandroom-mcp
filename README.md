# Bandroom

Bandroom lets an AI assistant write music with you. You ask for music in plain words; the AI writes it as MIDI through Bandroom's tools; you listen to it in your browser, point at parts to change, and take the finished MIDI file into your music software.

- **What comes out:** a standard MIDI file (`.mid`), with one track per instrument. Bandroom makes no audio file; you give the MIDI its final sound in a digital audio workstation (DAW). The studio can also download the song as an RMIDI file (`.rmi`): the MIDI with the sounds it uses inside.
- **How the AI connects** — Your AI app starts a local MCP (Model Context Protocol) server for the project and calls its tools.
- **Where it runs:** on your computer only. Each song lives in its own folder, and every change is saved there, so any change can be undone.

## Words used here

| Word | Meaning |
|---|---|
| Project | A folder that holds one song and everything about it. |
| Section | A named stretch of the song with a length in bars, such as `Intro`, `A` or `Chorus`. A section can come back later in the song. |
| Structure | The order of the sections and the chords in each. |
| Track | One instrument, such as Piano or Drums. |
| Clip | What one track plays in one section. When a section comes back, its clips play again. |
| Automation | Values that change over time while notes sound: MIDI controllers (volume, expression, sustain pedal, ...), pitch bend, channel and per-key pressure, and NRPN parameters. |
| Revision | The number of a change. Every change gets the next number. |
| Agent | An AI app connected to the project. The main agent is the one you talk to; it may change the song. |
| Style | A note kept with a track on how it should be played. It does not change the sound. |
| Studio | The local web page where you see and hear the song and select tracks and bars. |
| Tag, memo | A name on part of the song and notes under it, for you and the AI to talk about the music. Not in the MIDI file; undo and revert do not touch them. |
| Soundfont | A file of instrument sounds the studio plays the song with. |

## Requirements

- macOS
- Python 3.11 or later
- An AI app that can run local MCP servers over standard input and output (stdio)
- A web browser, for the studio
- An internet connection when creating a project, to download its soundfont (about 40 MB). `bandroom connect` downloads it again if it is missing. Bandroom does not connect to the internet otherwise.

## Install

From a copy of this repository:

```bash
python3.11 -m pip install .
```

This installs the `bandroom` command.

## Create a project

The folder's full path must contain only ASCII characters (letters, digits and common symbols).

```bash
mkdir my-song && cd my-song
bandroom init --title "My Song" --key Am --bpm 96
```

Then:

1. Open the project folder in your AI app. If it reads `.mcp.json`, approve the `bandroom` server when prompted. Otherwise, use the app’s local MCP settings to load the command, arguments and environment from the `bandroom` entry. Keep the token private. Ask the assistant to read `AGENTS.md` and call `join` when it starts working on the project.
2. Ask for music, for example: "Write an 8-bar piano intro in A minor, slow and quiet."
3. Ask to hear it, for example: "Open the studio." The assistant starts the studio and gives you its address (`http://127.0.0.1:8765/` unless that port is busy).
4. In the studio, drag over tracks and bars to make a selection, then tell the assistant what to change there ("make this part louder"). Press **Tag** to name the selection and write a memo about it. The assistant can read and answer memos too.
5. Take `common.mid` from the folder into your DAW. It is rewritten after every change.

## What is in a project folder

| Path | Purpose |
|---|---|
| `.bandroom/project.db` | Every change to the song, in order. This is the song itself; the other files are made from it. |
| `.bandroom/config.json` | Settings for this computer: the token that tells Bandroom which agent is calling |
| `soundfonts/` | The soundfonts the song plays with. The default one is MuseScore_General (MIT) with its license, downloaded by `bandroom init` and checked against a fixed size and hash. Add your own `.sf2` or `.sf3` files, also in folders; each track may play a sound from any of them |
| `common.mid` | The song as MIDI, always the latest |
| `exports/` | MIDI files of earlier revisions |
| `AGENTS.md` | Project instructions for the assistant. Ask it to read this file if your app does not load it automatically. |
| `.mcp.json` | Local MCP server settings include the Python that runs Bandroom, this folder and the token. Keep it out of version control. If you move the folder or reinstall Bandroom, run `bandroom connect` in the folder |

## Commands

| Command | What it does |
|---|---|
| `bandroom init [PATH]` | Create a project in a folder |
| `bandroom connect [PATH]` | Rewrite `.mcp.json` for this folder and the Python running Bandroom, and download the default soundfont again if `soundfonts/` has none |
| `bandroom export [PATH] [--at-revision N] [-o FILE]` | Write MIDI for the latest revision or an earlier one |
| `bandroom doctor [PATH]` | Check Python, the project and its files |
| `bandroom studio [PATH] [--port N]` | Open the studio on `127.0.0.1` (first free port from 8765) |
| `bandroom mcp [--project PATH]` | Run the MCP server over stdio. The app supplies the arguments and environment from `.mcp.json` |

## Tools the AI uses

| Tool | What it does |
|---|---|
| `join` | Which agent is calling, its role, and a summary of the song |
| `get_state` | Read the song: a summary, the song or one track whole, one section, or one track's clip or notes in a section |
| `get_guide` | The composing guide: how to use the tools and how to make notes sound played by people |
| `get_selection` | The tracks and bars selected in the studio |
| `set_structure` | The sections and their chords |
| `set_song_info` | Title, key and time signature, bars where the time signature or key changes, the song's other MIDI file information, system exclusive (such as GS Reset) and sequencer-specific events |
| `set_tempo` | Tempo changes, instant or gradual |
| `set_effects` | The song's reverb, chorus, delay and equalizer (Roland GS) |
| `create_track`, `set_track`, `delete_track` | Tracks: instrument (by name or by program and bank numbers, and the soundfont it comes from), style, mix, pitch-bend range, tuning, GS part settings, channel mode messages, system exclusive and sequencer-specific events |
| `get_sounds` | The soundfonts in `soundfonts/` and the sounds each offers |
| `write_clips` | Notes and automation, one clip per section |
| `create_tag`, `set_tag`, `delete_tag`, `restore_tag`, `write_memo`, `delete_memo`, `restore_memo`, `get_tags` | Tags on parts of the song and memos under them |
| `get_history`, `revert` | Who changed what; undo, redo, or revert to an earlier revision |
| `export_midi` | Write MIDI for the latest or an earlier revision |

Errors come back as `{code, message, where, hint}`. `where` points at the wrong input; `hint`, when there is one, is the next step that fixes it.

## Development

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

## License

MIT, see [LICENSE](LICENSE). The studio's sound engine is SpessaSynth (Apache-2.0) with fflate (MIT) and stb-vorbis (Apache-2.0); their licenses are in `bandroom/studio/static/vendor/`. The default soundfont, MuseScore_General (MIT), is downloaded into each project folder with its license.
