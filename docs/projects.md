# Projects and updates

[Getting Started](../README.md#getting-started) · [Studio](studio.md) · [Commands](#commands) · [Troubleshooting](#troubleshooting)

## Open an existing song

Open the project folder in your AI app and ask to use Bandroom there. Your assistant calls `join` to check the selected song or open the only one, then reads the project's `AGENTS.md`. Bandroom works only in the folder where the app started its server. It never searches parent folders. The assistant needs a separate request to search elsewhere or move or copy files across the folder boundary. To switch songs here, ask to list your works and open the one you want. To change projects, open the other folder in your app.

For a new project, `NOT_A_PROJECT` is expected on the first call. Once the assistant confirms this is the folder you opened, it runs `init` and calls `join` again. Other files can stay there. Bandroom refuses to initialize over a project or an existing work file. It adds or updates only its own section in an existing `AGENTS.md`. If that file is a link, is not a plain file or has ambiguous Bandroom markers, setup stops before making a project. It also stops if `exports` is there but is not a folder. Move or rename it, then run `init` again.

Bandroom leaves your `.mcp.json` alone. It needs no per-project server registration. All connected apps share one main agent identity (`ai.main`) and its editing permissions. See the [project instructions](../bandroom/guide/project.md).

### Move or copy a project

Finish any edits, renders and exports first. Move or copy **the whole folder**, including hidden entries. The copy has its own works and histories from then on. A copy missing `.bandroom/` will not open. Copy the complete folder again. If you move or swap a folder while the app is using it, restart the Bandroom server in the app and open the intended folder.

### Find your files

| Path | Contents |
|---|---|
| `works/` | One `.bandroom` file per work, directly in this folder. Each keeps its own song, history, save points, resource choices, mutes and last successful recording per vocal track. Bandroom leaves subfolders alone. |
| `resources/` | Shared instrument soundfonts, voicebanks, vocoders and pronunciation files. Keep these originals with the project. |
| `references/` | Reference material you bring in. A local WAV can be separated into stems or transcribed to a MIDI draft. The recording stays outside the mix. |
| `imports/` | Original MIDI and RMIDI files copied when your assistant imports them. Your edits stay in the work file. |
| `.bandroom/` | Hidden project data, including bar selections, notices of edits and which soundfonts you said are General MIDI. Keep this folder intact. |
| `AGENTS.md` | Project instructions. You can update the marked Bandroom section separately. |
| `skills/system/` | Shared Bandroom usage manuals supplied at setup. |
| `skills/user/` | Personal methods you keep for this project. |
| `presets.json` | Optional named settings shared by the project's works. |
| `exports/` | Separated stems, MIDI transcription drafts and requested exports. See [Export your song](studio.md#export-your-song). |

### Skills and project presets

The plugin and direct npm connection both use this project's system skills. Your assistant reads the relevant manual and follows your instructions. It may need permission to read project files. A project skill need not appear in an app menu.

- **Keep a method.** “Save my way of comparing voices as a user skill.” A method lives in `skills/user/<name>/SKILL.md`. Name it when you want to use it. For example, “Use my voice comparison method on this chorus.”
- **Keep settings.** “Save the sound and volume of Keys as Soft Piano.” Then, in another song, “Apply Soft Piano to Intro Keys.” Your assistant manages project presets through your app's file tools, creating `presets.json` on the first save. It uses Bandroom tools to edit the song. Changing a preset later leaves both songs alone.

If access is missing, the assistant should explain what it could do and what remains. Your method and preset files belong to this project. Include them when copying it.

### Keep a draft

Project setup opens the first work as `song.bandroom`. The Studio header shows the project folder and work filename beside the title. Changing the title leaves the filename alone. You can ask for a new empty song or a copy under another filename. Ask to open it when you want to switch. Each assistant connection selects its own work by filename. Opening another [Studio tab](studio.md) leaves that choice and any render in progress alone. If a work was moved or replaced, check the list and choose the intended file again.

- **Keep a place in this song.** “Mark a save point called Quiet ending.” It saves the revision, mutes and resource comparison information inside this file. It does not preserve vocal recordings.
- **Continue separately.** “Start a new arrangement from Quiet ending and open it.” The new work keeps the edits through that point, including the mix, authors, locks and memos. It starts with no save points or vocal recordings. Rendering again may sound different. Your original song retains its later edits, points and recordings.
- **Keep the current recordings too.** Ask to copy the whole current work. The copy keeps its recordings, save points and work lock. You can unlock the copy independently.

There is no song undo or in-place rewind. Keep a separate backup of the whole project yourself. Losing a work file also loses its save points. See [History and save points](../bandroom/guide/composing/history.md) for how to check the result after an interruption.

## Update Bandroom

**Before updating**, finish any edits, analysis runs, renders and exports. Check the [release notes](https://github.com/zktx-mcp/bandroom-mcp/releases) for work format changes and note the version your app runs (`--version`). Back up the whole project, including hidden entries. Bandroom needs both `.bandroom/` and `works/` in the project and opens work files in format 12. It leaves incompatible files unchanged and does not convert them. If your project has `work/` instead of `works/` or uses another work format, keep it intact and use the version that made it. Start a new project in a separate folder. Keep one server registration in your app.

Updates leave project folders intact. When the new version uses another singing engine, you can approve its download in conversation or Studio if it is missing. The recordings in a song the new version can open keep playing without it, and rendering one of those tracks again asks you to confirm the changed engine. For incompatible files, see [Troubleshooting](#troubleshooting).

1. Update the installation your app uses. Ask your local assistant to run the relevant commands, or run them yourself in Terminal. Use the same Mac account you used for installation and review any permission prompts. If you installed from a local copy of the repository, update that copy first.
   - **Claude Desktop (Code tab)** — Use the Claude Code CLI to run `claude plugin update bandroom@bandroom-mcp`.
   - **Codex desktop** — Use the Codex CLI to run `codex plugin marketplace upgrade bandroom-mcp`. If the version check below still shows the old version, run `codex plugin add bandroom@bandroom-mcp` and repeat the restart and check.
   - **Direct npx registration** — Replace the version in your registered command with the one in [Other ways to install](../README.md#other-ways-to-install).
   - **Installed command** — Run `npm install --global bandroom-mcp` again.
2. Restart your app or its Bandroom MCP server. Ask the assistant to stop the old Studio server and start a new one. The old page still uses the earlier installation.
3. Open the project folder in a local desktop session and ask the assistant to check `--version` using the command line from the restarted server. A global command on your PATH can point to a different installation. Check the song in the new Studio page.

**Choose manual updates separately.** Your assistant compares the installed manuals with the project's copies and explains available changes. Choose which to adopt, including the Bandroom section of `AGENTS.md` separately. Your edits or deletions stay unless you explicitly ask to replace or restore them. A refusal applies to that offer across works and conversations. You can ask to revisit it. With no answer your files stay as they are. Updating manuals leaves your own guidance, personal skills, presets and songs intact. The `connect` command only retries soundfont setup.

For a first installation from a local copy, follow [Getting Started](../README.md#getting-started) and replace the repository name in the marketplace command with the path to your copy. Use just one marketplace.

## Commands

Your assistant runs these commands in the project folder. When the MCP server is available, it provides the full command line for its installation. Every command uses the current folder. None takes a project path.

| Command | Purpose |
|---|---|
| `bandroom-mcp` | Start the MCP server over stdio. Startup never downloads optional singing, transcription or separation components. See [The singing engine](studio.md#the-singing-engine). |
| `bandroom-mcp init [--title TITLE] [--key KEY] [--bpm BPM] [--time-sig SIGNATURE]` | Create the project. For example, `bandroom-mcp init --title "My Song" --key Am --bpm 96` starts a song in A minor. |
| `bandroom-mcp connect` | Retry the default soundfont download if there is no default soundfont. Fetch the designated soundfont's missing license when that soundfont is present. |
| `bandroom-mcp export [--file NAME] [--at-revision N] [-o FILE]` | Write MIDI for the named work or a past revision inside the project. Supply its filename with `--file` when several works exist. Only **Replace** in the confirmation dialog permits overwriting. Exports cannot replace works or existing backups in `works/`. |
| `bandroom-mcp doctor [--file NAME]` | Check the Python runtime, project, event log and default soundfont list. With several works, omitting the filename skips the event log check with a warning. This does not start MCP or test playback. |
| `bandroom-mcp studio [--port N]` | Start the local server on `127.0.0.1` and print its address. By default it tries ports starting at 8765. The assistant opens that address in your app's embedded browser. |
| `bandroom-mcp --version` | Show the version of the installation invoked. |

## Troubleshooting

| What you see | What to do |
|---|---|
| No tools or no Studio | Check [Getting Started](../README.md#getting-started). While tools are missing, the assistant cannot read or edit your song. |
| `NOT_A_PROJECT` on an existing song | Check the folder you opened and whether it contains both `.bandroom/` and `works/`. See [Move or copy a project](#move-or-copy-a-project). |
| `NO_SOUNDFONT` | Ask the assistant to check `get_sounds`. If no default is available, ask it to download the soundfont again with [`connect`](#commands), or put a readable `.sf2`, `.sf3` or `.dls` directly in `resources/`. Choose the affected tracks' sounds again. |
| `SINGING_ENGINE_NOT_READY` | Only new vocal renders need the engine. Follow the reason and hint shown. After a failed download, approve a retry in conversation or Studio when ready. To play or export a WAV without a track list, mute any vocal that has no recording. If you name tracks for a WAV, every vocal you name needs a recording, even when muted. You can keep editing without the engine. See [The singing engine](studio.md#the-singing-engine). |
| `WORK_NEWER` | [Update Bandroom](#update-bandroom) in the affected app. Leave the files in place under their existing names. An older installation cannot use a newer work format. Other compatible work files can still be opened. |
| `WORK_OLDER` | An older version of Bandroom saved this work, and this one does not convert it. Leave the files in place under their existing names. Use the version that made this song to open it. You can still open other compatible works in this project. |

For other [errors](../bandroom/guide/composing/errors.md), ask the assistant to explain the error and run `bandroom-mcp doctor` here. It can follow hints within your instructions. If that fails, it should stop the affected task and explain what you need to do. It must use the MCP tools to access the song, even after a failure. Never share full settings files, tokens or credentials in a diagnostic report.
