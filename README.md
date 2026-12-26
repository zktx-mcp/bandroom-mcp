# Bandroom

Write a song with an AI assistant in plain words. Ask it to arrange the instruments, write or fit lyrics to a melody and revise a passage you mark. Open the studio inside your AI app to hear the instruments and rendered vocals together, change sounds and balance the mix.

![Bandroom Studio playing Daybreak with highlighted lyrics, five tracks, a vocal waveform and the piano roll](docs/images/bandroom-studio.jpg)

- **Your song** lives in one project folder on your computer. You and the assistant work on the same current song, and every edit is recorded with who made it. The assistant uses a local MCP (Model Context Protocol) server that your AI app starts, and that works only in the folder it is started in.
- **AI listening**: your assistant can request audio of song bars through MCP, and your app may send it to an external model.
- **Singing** needs files that you supply: a DiffSinger voicebank (the singing voice), a vocoder that matches it and sometimes pronunciation files. Bandroom neither includes nor downloads them. Everything else works without them, writing lyrics included. See [Hear lyrics sung](#hear-lyrics-sung).
- **Export** a standard MIDI file (`.mid`) with conductor and instrument tracks, or RMIDI (`.rmi`) with instrument sounds. Both carry lyric events; the rendered voice is not in them. You can work further on the MIDI in a digital audio workstation (DAW). The finished song, as the studio plays it with the rendered vocals, exports as a WAV file (`.wav`).

## Getting started

You need macOS, Node.js 22.14.0 or later, and Claude Code or Codex (see [Requirements](#requirements)). Installing Bandroom and writing the song work wherever the app runs Bandroom's MCP server, a terminal session included. The studio, where you play and mix the song and render its vocals, opens only in an embedded browser of the app: in a session with none, such as one in a terminal, the assistant can still write the song, `listen` to it and export MIDI or WAV, but no vocal is rendered.

1. **Install Bandroom once.** It then works in any folder you open. The app gets Bandroom's plugin from GitHub with Git, so [install Git](https://git-scm.com/install/mac) first if your Mac does not have it.
   - In **Claude Code**, run these two commands in a session. The plugin is installed for your user account, so it is there in every folder:

     ```text
     /plugin marketplace add zktx-mcp/bandroom-mcp
     /plugin install bandroom@bandroom-mcp
     ```

     To install from a copy of this repository on your computer, give its folder in the first command instead: `/plugin marketplace add /path/to/bandroom-mcp`.
   - In **Codex**, run these two commands in a terminal, or ask Codex to run them for you:

     ```text
     codex plugin marketplace add zktx-mcp/bandroom-mcp
     codex plugin add bandroom@bandroom-mcp
     ```

     To install from a copy of this repository on your computer, give its folder in the first command instead: `codex plugin marketplace add /path/to/bandroom-mcp`.

   Add one marketplace, this repository or your copy, and install the plugin once. Other ways to add Bandroom are under [Other ways to install](#other-ways-to-install); use only one way.
2. **Open your song's folder** in the app: a new folder for a new song, or the folder of a song you made before. Its full path must use only ASCII characters (letters, digits and common symbols).
3. **Tell the assistant:** “I want to use Bandroom MCP in this folder.” In a new folder it makes the song's project there, downloading the default soundfont (about 40 MB) into it; in a song's folder it opens the song as it is. If the app asks whether to trust the folder or to allow the `bandroom` server and its tools, allow them. It may also ask before the assistant runs one of Bandroom's own commands, such as `init`, which makes the project, or `studio`, which starts the studio. Allow those too; they have `bandroom-mcp/dist/main.mjs` in them.
4. **Make music:** “Write a gentle piano accompaniment.” Then: “Open the studio.” The assistant opens it in your app's embedded browser, where you hear the song and change it together. If the app has no embedded browser, the assistant tells you so and does not open an external one.

Once Bandroom is installed, you don't run any commands yourself: the assistant runs what Bandroom needs. Bandroom works only in the folder your app starts it in. If that is not the folder you opened, the assistant makes nothing there and asks you to open your song's folder.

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
| Agent | The assistant working on the project. Every call your AI app makes through Bandroom's MCP tools is the main agent's (`ai.main`), the one you talk to; Bandroom does not tell apps apart. Its edits respect track ownership. |
| Style | A note kept with an instrument track on how it should be played. It does not change the sound. |
| Studio | The local web page where you see and hear the song and select tracks and bars. It opens in your AI app's embedded browser. |
| Tag, memo | A name on part of the song and notes under it, for you and the AI to talk about the music. Not in the MIDI file. Each can be deleted and restored on its own. |
| Soundfont | A file of instrument sounds the studio plays the song with. |

## Requirements

- macOS
- An AI app that can run local MCP servers over standard input and output (stdio) in the folder you open, with an embedded browser for the studio
- Node.js 22.14.0 or later (its built-in `node:sqlite` without a flag), with npm. Bandroom runs on it; its Python part runs inside it (Pyodide), so no Python installation is needed.
- An internet connection to install Bandroom from npm, and for the default soundfont (about 40 MB) and its license. If the soundfont download fails, the project is still created. `bandroom-mcp connect` downloads that soundfont again only when `Resources/` has no default soundfont, and its license whenever that soundfont is there without it. Bandroom does not connect to the internet otherwise.

## Other ways to install

Bandroom is the npm package `bandroom-mcp`. Add it to your AI app once, for your user account, in one of these ways. Nothing is set up per project.

- **Plugin** ([Getting started](#getting-started)). This repository is a plugin marketplace for Claude Code and Codex. Its `bandroom` plugin starts the version of the package named below with `npx`. If you install the plugin, do not also register the server yourself.
- **npx.** Register a local stdio MCP server named `bandroom` that runs `npx -y bandroom-mcp@0.0.2`.
- **Installed command.** Run `npm install --global bandroom-mcp`, then register a local stdio MCP server named `bandroom` that runs `bandroom-mcp` with no arguments.

npx, and so the plugin, downloads that version of the package from npm when it is not already on your computer.

## Update Bandroom

An update replaces the Bandroom program your AI app starts. Your songs are not part of it: each stays in its project folder, with its history, backups and resources, and the update changes nothing there.

1. **Let the work in hand finish:** an edit the assistant is making, a vocal render, an export. To keep the song as it is now beside the work, ask the assistant to back up the active work; the backup stays in `Work/`.
2. **Update Bandroom the way you added it:**
   - **Claude Code plugin:** choose **Update now** for the installed `bandroom` plugin, or run `claude plugin update bandroom@bandroom-mcp` in a terminal.
   - **Codex plugin:** run `codex plugin marketplace upgrade bandroom-mcp` in a terminal. It refreshes Codex's copy of the marketplace. After step 3, check the version (step 4); if it is not the new one, install the plugin again with `codex plugin add bandroom@bandroom-mcp`.
   - **npx:** change the version in the command you registered to the new one.
   - **Installed command:** run `npm install --global bandroom-mcp` again.

   If you added the marketplace from a copy of this repository, bring that copy up to date first.
3. **Restart Bandroom:** restart your AI app, or its `bandroom` MCP server, and ask the assistant to stop the studio it started and start it again. A server or studio that was running during the update is not updated, and a studio address opened before the update still shows the earlier one.
4. **Open your song's folder** and ask to use Bandroom there, as before. Ask the assistant which version your app now runs: it runs `--version` with the command line the restarted server gives, which is the installation the app started. A `bandroom-mcp` typed in a terminal is the installed command, and can be another version than the one a plugin or npx runs. Check the song in the studio.

A work file records the format it was saved in, and a backup keeps the format of the work it is a copy of. An installation older than that format does not use the file: Bandroom answers `WORK_NEWER`, naming the file, and does not read or change the song in it. When the file is the active work (`Work/work.bandroom`), the song is not read or edited there, and no backup, restore or new draft is made. When it is a backup, only restoring that backup is refused. This happens when a project is opened by two installations, in two apps or on two computers, and only one was updated. Update the other one too, and leave the files in `Work/` where they are, under their names.

## How Bandroom works in a folder

Bandroom works only in the folder your app started it in. It never looks in a folder above it and never switches to another folder by itself: to work on another song, open that song's folder in the app. Unless you ask, the assistant does not look in other folders for a song or copy or move files into or out of this one.

When you ask to use Bandroom, the assistant calls `join`. In a folder that holds a project, that opens the song as it is. In a folder without one, Bandroom answers `NOT_A_PROJECT`; when that folder is the one you opened, the assistant makes the project there, then calls `join` again. For a song in A minor, for example, it runs this in that folder:

```bash
bandroom-mcp init --title "My Song" --key Am --bpm 96
```

The assistant runs Bandroom's commands with the command line the server gives in its instructions. That is the installation your app started, whether or not a `bandroom-mcp` is on your PATH (with npx or the plugin there may be none, and an installed command can be another version). Other files of yours in the folder are no reason not to make the project there. `init` never makes a project over an existing one, and changes none of the files already in the folder except for writing its own section into an `AGENTS.md` there. An `AGENTS.md` that is a link, or not a plain file, is left as it is, and no project is made.

Once the song is open, the assistant reads `AGENTS.md`, the project instructions `init` writes, as Bandroom's server instructions tell it to. To open the studio it runs `bandroom-mcp studio` and opens the printed address in your app's embedded browser. The first address it tries is `http://127.0.0.1:8765/`.

### Move or copy a project

A project is its whole folder, the hidden `.bandroom` folder included, and nothing outside it names the folder: after you move or copy all of it, open it where it is now. A copy is a project of its own. A copy made without `.bandroom` is not a project: Bandroom answers `NOT_A_PROJECT` there and makes no new project over the work file in it. Copy the whole folder again, hidden entries included. If the folder the app has open is moved or swapped while Bandroom works in it, Bandroom stops working there; restart the MCP server in your app. If something fails, the assistant can check the project with `bandroom-mcp doctor` in that folder.

## Work in the studio

**Track** and **Mix** show the same arrangement. Switching views keeps the playhead and mutes in place. Use **Play** or Space to start and stop. Each instrument or vocal track has one row, in creation order. Names are unique across both kinds. Renaming a track keeps its place and its settings. Click a lane to jump to a bar or drag along it to move the playhead.

### Focus a part or mark bars

- In **Track**, click an instrument name to see its notes and automation. Click its sound to preview a different starting instrument. Applying it keeps any later instrument changes. If the listed file has changed, reopen the list to choose from the new file.
- The padlock on a track blocks AI edits to its contents; press it again to unlock. In **Mix** a locked track shows the padlock before its name, as part of the name; lock and unlock in **Track**. You can still mix locked tracks. Rearranging sections can change how they play. The padlock button and the speaker never focus or pick their track, and clicking a track's name keeps the bars you marked.
- To tell the assistant “change this part,” Shift+click a bar in a lane or Shift+drag across bars and lanes. The assistant can read those marks with `get_selection`. The focused part and the names picked in Mix are separate from the marked bars.
- In **Memos**, enter a title (the tag's #name), a memo or both. Press **Save** or Cmd/Ctrl+Enter to keep it. **Cancel** leaves just the selection. The assistant can read and answer memos.

### Hear lyrics sung

1. Put your DiffSinger voicebank, vocoder and any pronunciation files in `Resources/`. Ask the assistant to check them with `get_voices`: it lists each voicebank (a folder whose `dsconfig.yaml` names an acoustic model), what its files say of its languages, and the vocoders (folders with a `vocoder.yaml`) whose settings match it. Ask the assistant to make a vocal track, check the choices, name its voice and vocoder and fit its words to an instrument's melody. Several vocal tracks can follow the same guide instrument, each with its own words and voice. A locked or muted guide still supplies its melody. Mute the guide to hear the vocal without the instrument.
2. In **Track**, click the vocal track's name or choose its lyrics in the caption selector, even when the caption already shows them. Check the words and guiding melody. A caption by itself does not choose a vocal for rendering. To render, focus the vocal track with a current fit that sings at least one note, a voice and a vocoder.
3. Press **Sing** with that track's name. The studio renders the whole vocal, including rests, and keeps the result in the work file. This can take several times as long as the vocal lasts, depending on your computer. Until it ends, a progress dialog blocks the studio, and you cannot pause or cancel. Keep the studio open, or this render is lost. You can use other apps meanwhile, and the assistant can work on other parts. If this vocal's words, voice, melody or timing change before it ends, the render is not kept. The track’s lane shows the waveform. Press ⓘ for the inputs to the vocal models. The assistant can also request a render with `sing` while this studio is open. That request returns status without audio. Only you can confirm a change to previously used synthesis files.

The studio uses a pronunciation hint, then a lexicon named for the language, then the voicebank's dictionary. It reports words it cannot pronounce. Some voicebanks list a language but have few of its words in their dictionary: to sing in that language, put a lexicon (a pronunciation file) for it in `Resources/` and ask the assistant to choose it for the vocal track, or give each missing word a hint. It uses the voicebank’s duration and pitch models when available. Each vocal track sings one note at a time. Use separate vocal tracks for a choir. A voicebank supports at most one speaker. Its optional variance model must take phoneme durations and predict only breathiness and tension. Without one, the acoustic model must require no variance parameters. Its phoneme table must be a JSON object mapping each phoneme to a whole number. A lexicon, like the dictionary step, needs the voicebank's dictionary of that language, `dsdur/dsdict-<language>.yaml`. That dictionary also gives each phoneme's type, such as vowel or consonant, which places each note's start among its syllable's phonemes and shares a word among its syllables. Without one, only a pronunciation hint of a single phoneme says a word, and only on one syllable. The vocoder's sample rate, hop size, window size, FFT size, mel bins, lowest and highest mel frequency and mel scale must equal the voicebank's. When a choice falls short, **Sing** and `sing` render nothing and say what is missing or unreadable (`CANNOT_SING`, `VOICE_UNAVAILABLE`).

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
| `.bandroom/` | A hidden folder. With `Work/`, it is what makes the folder a Bandroom project, and it holds Bandroom's own working files: the bars you marked in the studio and what the assistant was last told of others' changes. Leave it as it is, and keep it with the rest when you move or copy the project. |
| `Work/work.bandroom` | The active song and its edit history, plus the last whole render kept for each vocal track, the resource choices and the current mutes. Keep one file with this name directly in `Work/`. If multiple work files are there, resolve that before editing. |
| `Work/NNN.name.bak` | A numbered backup of the work, made when you ask for one, and before a restore or a new draft replaces the work. You may rename the part between the number and `.bak`; a backup is found by its number. Sing requests are excluded. Folders in `Work/` are yours and are left alone. |
| `Library/` | Reference material you bring in (songs, MIDI files), arranged as you like. Bandroom makes the folder and changes nothing in it. It does not import: no MIDI, RMIDI or audio file becomes the song or a track of it. |
| `Resources/` | Soundfonts, voicebanks, vocoders and pronunciation files, arranged as you like (names not starting with `.`). Bandroom tries to download MuseScore_General (MIT) and its license at setup, checks each download against a fixed size and hash, and never puts one over a file already there. A sound chosen without naming a soundfont comes from the first eligible `.sf2` or `.sf3` file by name directly in this folder; the song keeps the soundfont each sound came from, by path and content, so adding, renaming or replacing files never changes a sound chosen before. If the selected file becomes unavailable, mute the affected track to play the rest. A sound chosen without an available soundfont must be chosen again once a file is available. For voicebanks and vocoders Bandroom reads their configuration files and checks that the model files they name are there; for **Sing** the studio server supplies the chosen files to the embedded studio, which runs the models in a Web Worker. It follows no link and reads nothing outside this folder. |
| `common.mid` | Where an export of the current song goes. It is written only when you or the assistant export, never by an edit. |
| `common.wav` | Where the assistant's WAV export of the finished song goes, written only when asked for. |
| `exports/` | Where exports of earlier revisions go |
| `AGENTS.md` | `bandroom-mcp init` writes the project instructions for the assistant, in a section of their own; the rest of the file stays as it is. The assistant reads them once the song is open. `bandroom-mcp connect` does not refresh them. |

Bandroom writes no MCP settings in the folder: a `.mcp.json` there is yours, and Bandroom leaves it as it is.

## Commands

Every command acts on the folder it is run in, and none takes a project's path.

| Command | What it does |
|---|---|
| `bandroom-mcp` | Run the MCP server over stdio for the project in this folder: how your AI app starts Bandroom. Until the folder holds a project, each tool call answers `NOT_A_PROJECT` with the command that makes one; the first call after it is made in this folder opens it. |
| `bandroom-mcp init [--title TITLE] [--key KEY] [--bpm BPM] [--time-sig SIGNATURE]` | Create a project in this folder with an optional song title, key, tempo and time signature. |
| `bandroom-mcp connect` | Download Bandroom's default soundfont if `Resources/` has no default file, and its license if that soundfont is there without it. |
| `bandroom-mcp export [--at-revision N] [-o FILE]` | Write MIDI for the latest revision or an earlier one. A file already there is replaced only if you choose **Replace** when asked. |
| `bandroom-mcp doctor` | Check the Python runtime, project, event log and default soundfont list. It does not start the MCP server or test playback. |
| `bandroom-mcp studio [--port N]` | Start the studio's server on `127.0.0.1` (first free port from 8765) and print its address, for your AI app's embedded browser. It opens no browser itself. |
| `bandroom-mcp --version` | Print the version of the installation the command is run from. For the one your app runs, the assistant uses the server's command line ([Update Bandroom](#update-bandroom)). |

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

## Troubleshooting

The assistant reads Bandroom's errors and their hints, carries on with what you asked of it, and asks you about choices beyond that. When a hint and `bandroom-mcp doctor` do not resolve a problem, it stops that task and tells you what is needed. It reads and changes the song only through Bandroom's tools, never through the files in `Work/` or `.bandroom/`, and when it checks a problem it reports only the facts it needs, without showing whole settings files, tokens or other credentials. These need something from you:

| What you see | What to do |
|---|---|
| The assistant has no `bandroom` tools | Until they are there, the assistant cannot read or change the song. Check that Bandroom is added to your app in one way ([Getting started](#getting-started)) and that Node.js 22.14.0 or later is installed. If the app asks whether to allow the `bandroom` server, allow it. Then restart the app. |
| `NOT_A_PROJECT` | The folder your app started Bandroom in is not a Bandroom project. For a new song, ask the assistant to use Bandroom in this folder. For a song you made before, open its folder in the app. If this is a copy of that folder, part of the project may have been left behind, such as its hidden `.bandroom` folder or `Work/`: copy the whole folder again ([Move or copy a project](#move-or-copy-a-project)). |
| `NON_ASCII_PATH` | Move or rename the folder so that its full path uses only ASCII characters, then open it in the app. |
| `NO_SOUNDFONT` | A sound has no soundfont to play from. Either `Resources/` has no default soundfont now, or a track's sound was chosen while it had none; the message names such tracks. Ask the assistant which soundfonts there are (`get_sounds`). Only if none is directly in `Resources/`, have it run `bandroom-mcp connect` or put an `.sf2` or `.sf3` file there. Then ask it to choose the sound of the named tracks again. |
| `WORK_NEWER` | A newer Bandroom than the one your app runs saved the file the message names: the song, or a backup you asked to restore. Update the Bandroom your app runs ([Update Bandroom](#update-bandroom)) and leave the files in `Work/` as they are. A refused backup stops nothing else. |
| Anything else | Ask the assistant to run `bandroom-mcp doctor` in the song's folder ([Commands](#commands)) and to tell you what it reports. |

## Development

The Git checkout includes the managed engine source and offline verification instructions in `engine/spessasynth_core/README.md`.

Bandroom's Python runs only in its Node host, and so do its tests: pytest comes from a development environment and runs under Pyodide through `tests/pyodide.mjs`. The Node tests in `test/` check the protocol, the studio's server and every check that waits on the host (`tests/waiting/`); `npm run test:node` runs their two files one after the other, as both workflows do.

```bash
npm ci
npm run build
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
node tests/pyodide.mjs .venv/lib/python3.11/site-packages
npm run test:node
npm run release:check
```

`npm run release:check` checks that `server.json`, the plugins, the npx line above and `bandroom/__init__.py` name the version in `package.json`, and, for a GitHub release, that its tag and prerelease flag agree with it, then packs the built package into `release/` with `server.json` beside it. Publishing a GitHub release runs it in `.github/workflows/publish.yml`, which publishes that same package to npm and, for a release that is not a prerelease, registers `server.json` in the MCP Registry.

## License

MIT, see [LICENSE](LICENSE). The studio's sound engine is SpessaSynth (Apache-2.0) with fflate (MIT) and stb-vorbis (Apache-2.0), the server reads YAML with yaml (ISC), the studio sings with ONNX Runtime Web (MIT), and Bandroom's Python reads MIDI files with mido (MIT) and packaging (Apache-2.0 or BSD-2-Clause). `THIRD_PARTY_NOTICES.txt` lists them, with their license texts in `LICENSES/`; npm installs Pyodide (MPL-2.0) and Bandroom's other dependencies with their own. Its core file is spessasynth_core 4.4.16 as Bandroom changed it; `bandroom/studio/static/vendor/README.md` says which file changed and from what release. The default soundfont, MuseScore_General (MIT), is downloaded into each project folder with its license.
