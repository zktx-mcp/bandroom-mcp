# Bandroom

Bandroom is a local composing studio for AI apps. An AI app starts the Bandroom MCP server for a song folder and writes music through its tools: notes, expression curves, the mix, effects and tempo. Every change is recorded as an append-only event log that exports to MIDI, and any change can be taken back. You see and hear the song in a local track screen and finish the sound in your DAW.

## Requirements

- macOS
- Python 3.11+
- An internet connection when creating a song, to download its soundfont (about 40 MB). `bandroom connect` downloads it again if it is missing. Bandroom does not connect to the internet otherwise.
- An AI app that can run local MCP servers over standard input and output (stdio)

## Quick start

A project is a folder. Everything about the song stays in it; Bandroom keeps nothing anywhere else on the computer. Its full path must contain only ASCII characters.

```bash
mkdir my-song && cd my-song
bandroom init --title "My Song" --key Am --bpm 96
```

`bandroom init` creates:

| Path | Purpose |
|---|---|
| `.bandroom/project.db` | The event log — the source of truth |
| `.bandroom/config.json` | Machine-local settings: access tokens |
| `soundfonts/` | The soundfont the song plays with: MuseScore_General (MIT) and its license, downloaded by `init` from MuseScore's server and checked against a fixed hash. You can replace it or add your own |
| `common.mid` | Always the latest MIDI export |
| `exports/` | Point-in-time exports |
| `AGENTS.md` | Project instructions for the assistant. Ask it to read this file if your app does not load it automatically. |
| `.mcp.json` | Tells the app how to start the Bandroom MCP server |

Open the same folder in your AI app. Configure the local MCP server from the `bandroom` entry in `.mcp.json`, approve it and ask the assistant to `join` the project.

`.mcp.json` holds the path of the Python that ran `bandroom init` and this project's access token. Keep it out of version control. If you move the folder or reinstall Bandroom, run `bandroom connect` in the folder.

## Commands

| Command | What it does |
|---|---|
| `bandroom init [PATH]` | Create a project in a folder |
| `bandroom connect [PATH]` | Rewrite `.mcp.json` for this folder and this Python, and download the default soundfont again if `soundfonts/` has none |
| `bandroom export [PATH] [--at-revision N] [-o FILE]` | Write MIDI for the latest state or any past event |
| `bandroom doctor [PATH]` | Check the environment and the project |
| `bandroom mcp [--project PATH]` | Run the MCP server over stdio. The app supplies the arguments and environment from `.mcp.json` |
| `bandroom studio [PATH] [--port N]` | The track screen on `127.0.0.1` (first free port from 8765). It plays the song with the soundfont in the song folder's `soundfonts/` |

## MCP tools

| Tool | What it does |
|---|---|
| `join` | Who you are (agent and role) and a summary of the song |
| `get_state` | The song: a summary, one section, or one track's clip in a section |
| `get_guide` | The composing guide: how to use the tools and how to make notes sound played |
| `get_selection` | The part of the song selected in the track screen |
| `set_structure` | Sections and chords |
| `set_song_info` | Title, key and time signature, and where the time signature or key changes mid-song |
| `set_tempo` | Tempo changes, sudden or gradual |
| `set_effects` | The song's reverb and chorus |
| `create_track`, `set_track` | Tracks: instrument, playing direction, mix, pitch-bend range |
| `write_clips` | Notes and curves (controllers, pitch bend, pressure), one clip per section |
| `get_history`, `revert` | Who changed what; undo, or return to any earlier state |
| `export_midi` | Export MIDI, optionally as of a past change |

Errors come back as `{code, message, where, hint}`; `hint`, when there is one, is the next action that fixes the problem.

## Development

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```
