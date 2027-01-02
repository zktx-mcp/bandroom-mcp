# Bandroom

**Make music with AI. Stay in creative control.**

Write melodies and lyrics with your assistant, then listen in Bandroom Studio inside your AI app. Mark a passage, describe the change you want and play it again. You both work on the same song in a folder on your Mac. Your assistant edits it through a local Model Context Protocol (MCP) server.

[Get started with four bars of piano](#getting-started)

![Bandroom Studio playing Glass Harbor with bars 7–8 selected, lyrics above the piano roll, and a memo thread beside it](https://raw.githubusercontent.com/zktx-mcp/bandroom-mcp/main/docs/images/studio-glass-harbor.jpg)

## What can you create?

- **Writing your first song?** “Try three gentle piano chords and a tune I can sing along to.”
- **Starting from a recording?** “Transcribe my WAV in this project and preview the piano part before changing the song.” Check the [workflow and limits](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/transcription.md).
- **Starting from a MIDI file?** “Preview my MIDI file, then bring the piano part into an empty work.” You can also import RMIDI files with embedded soundfonts. Imported tracks stay locked until you unlock them in Studio.
- **Have a melody but need a band?** “Keep my melody intact. Add a walking bass and brushed drums.”
- **Working with a singer?** “Let’s hear the last chorus with a second voice singing a third above the lead.”
- **Need another pair of ears?** “Listen to the chorus. Is the piano drowning out the lead vocal?”
- **Taking your music into a DAW?** “Export the instruments as MIDI for editing and the mix as WAV for reference.”

To render vocals, bring your own voicebank and any required vocoder and pronunciation files. Your assistant can hear the mix only if your app passes it the audio and the model supports listening.

## You stay in control

- **Protect a part.** Lock a track to prevent AI edits to its contents. Arrangement changes can still affect how it plays.
- **Leave a memo.** Choose **Memo** for the whole song or a range of bars. Click a memo icon on the ruler to read or reply.
- **Compare ideas.** Put alternate parts on separate tracks and use the mute buttons to switch between them.
- **Keep a draft.** Ask to mark a save point, then start a separate arrangement from it. To keep the current vocal recordings too, ask for a full work copy.

## Getting Started

Make a four-bar piano piece and play it in your AI app. You can do this without voice files or a Python installation.

### 1. Check your setup

- Use **macOS** with [Node.js](https://nodejs.org/) **22.14.0 or later**, npm and [Git](https://git-scm.com/install/mac). On a Mac, rendering vocals, transcribing WAVs and separating stems require **Apple silicon** and arm64 Node.js. WAV analysis requires macOS 13.3 or later. Connect to the internet for installation, optional singing, transcription and stem separation downloads and the instrument download in each new project.
- Already working on a song? Check [work format compatibility before updating](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#update-bandroom). Keep a separate backup of your project.
- For Studio, use the **Code** tab in **Claude Desktop** or **Codex desktop**. Choose a local session on your Mac with an **embedded browser**. Availability varies by session. Before installing, you can ask your assistant, “Can this session open a local web page inside the app?” A terminal session can write music and export files, but it cannot open Studio for playback, mixing or vocal rendering.

### 2. Install one plugin

Choose **one** app below. Its commands need that app's command-line tool (CLI), even if you only work in the desktop app. If it's missing, ask your local assistant to help set it up using the official instructions linked below. To do without it, [register the server yourself](#other-ways-to-install) instead.

Ask the assistant to run the two commands for your app in order, or run them yourself in **Terminal**. Use the same Mac account as the desktop app. Review permission prompts and approve the required steps yourself.

**Claude Desktop (Code tab)** — [Claude Code CLI setup](https://code.claude.com/docs/en/quickstart)

```sh
claude plugin marketplace add zktx-mcp/bandroom-mcp
claude plugin install bandroom@bandroom-mcp --scope user
```

**Codex desktop** — [Codex CLI setup](https://developers.openai.com/codex/cli/)

```sh
codex plugin marketplace add zktx-mcp/bandroom-mcp
codex plugin add bandroom@bandroom-mcp
```

The plugin starts Bandroom through `npx`, which downloads the package from npm if needed. Its [composing skills](https://github.com/zktx-mcp/bandroom-mcp/tree/main/plugins/bandroom/skills) point your assistant to the manuals in your project. Install once per account and skip manual server registration.

### 3. Open a folder for your song

Create a folder such as `FirstSong` on your Mac. You can name it, and the folders that hold it, in any language.

In **Claude Desktop (Code tab)** or **Codex desktop**, open that folder and start a **new local session** there. This setup uses the installation on your Mac, so avoid cloud sessions. Send this message to the assistant.

> I want to use Bandroom MCP in this folder.

If prompted, check the folder before trusting it. Allow the `bandroom` server and its tools for this song. The assistant runs Bandroom's commands for you. Approve only the actions you expect in this folder, such as `bandroom-mcp/dist/main.mjs` followed by `init` to create the project or `studio` to start Studio. If the folder is wrong, stop and reopen the intended one.

The assistant reads your chosen song or creates a project here. Keep several songs in one project and open them in separate Studio tabs with **Works**. Tell the assistant which filename to edit. Changing tabs leaves its target alone. Use **Lock work** to protect a song while you compare it with another. A new project tries to download a soundfont (about 40 MB of instrument sounds) and its license. **If either download fails**, the project still exists. Send this message before composing.

> Retry the failed soundfont or license download with `connect` from the Bandroom installation this app is running, and follow any hint it gives. Then check that a piano sound is available.

If the soundfont failed and a working `.sf2`, `.sf3` or `.dls` of your own is directly in `resources/`, Bandroom uses yours and you can skip this. If only the license failed, retry even with a soundfont of your own.

**Audio privacy.** Opening the project or pressing Play sends no audio to the AI. The assistant can request audio of any bars as it works, even with Studio closed. Your app may send that audio to an external model.

**Optional stem separation and transcription.** Ask for separate vocals, drums, bass and other instruments from a project WAV. On a Mac the first download is about 60 MB for separation or 66 MB for transcription. Both use the same program. Adding the other feature downloads only its missing model. You can keep all four estimated WAVs, transcribe only a chosen part or transcribe the original directly. If files are missing, review the components, size and terms, then agree in conversation or choose **Download separation** or **Download transcription** in Studio status. Keep the app connected while analysis runs in the background. Continue working and ask your assistant to check the saved files in `exports/`. Check the detected notes and sounds before importing. Asking the assistant to hear a source passage can send that audio through your app to its model provider.

**Optional singing engine.** You only need OpenUtau to render new vocals. Once the project is open, ask the assistant to check the engine or open **Studio status** beside **Play**. If it’s missing, review the download size and terms, then agree in conversation or choose **Download OpenUtau** in Studio. Either choice starts the same background download from Bandroom’s GitHub release. On Apple silicon it’s about 52 MB to download and 147 MB unpacked in your user cache. You can compose and play saved vocals without it. If a download fails, check the reason and approve a retry when ready. Starting a session never starts a download of the engine.

### 4. Write and play four bars

> Write four bars of solo piano in C major at 90 BPM. Give the right hand a gentle melody over broken chords in the left. End on C. Open Bandroom Studio in this app's embedded browser.

Wait for the piano track and notes to appear in Studio. Click **Play** or press **Space**. You should hear the melody over the chords and see the playhead move across four bars. Click **Stop** or press **Space** again to pause.

To try a change, **Shift+click** the last bar in the piano lane. Tell the assistant, “Make just this bar softer and let the last chord ring.” Once the edit appears, click the first bar and play it again.

Ready to add another instrument? Ask, “Add a simple bass line that follows the chords. Keep the piano as it is.”

**No Bandroom tools?** Check that you're in a local session under the same Mac account, the plugin is enabled, the app can run Node.js and you allowed the server. Restart the app and reopen the folder.

**No embedded browser?** Switch to a session that has one. Studio opens only inside the app.

## Keep making music

- [Work in Studio](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/studio.md) to choose sounds, mark passages and balance the mix. **Download WAV** saves the whole mix. Ask the assistant for one WAV of specific bars, named tracks or both. Naming tracks includes exactly those tracks, even muted ones. Otherwise your saved mutes apply. MIDI and RMIDI carry lyric events without recorded voices.
- [Add singing](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/studio.md#add-singing) with your own Classic UTAU voicebank, or a DiffSinger one and a matching vocoder, and any needed pronunciation files. You can write lyrics without them.
- **Reuse a sound.** Ask your assistant to save a piano sound and its volume as a project preset, then apply it to another song in this folder. You can also ask it to keep your mixing method as a personal skill. Both use your app’s file permissions.
- [Manage projects and updates](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md) or [troubleshoot a project](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#troubleshooting).

## Other ways to install

Instead of a plugin, register **one** local stdio MCP server named `bandroom` for your account in your app's MCP settings. Both choices need Node.js and npm from [Check your setup](#1-check-your-setup).

- **Without installing Bandroom first:** `npx -y bandroom-mcp@0.0.12`
- **An installed command:** run `npm install --global bandroom-mcp`, then register `bandroom-mcp` without arguments.

Neither needs the plugin commands above. Then continue from [Open a folder for your song](#3-open-a-folder-for-your-song). You get the same tools, composing guide, project manuals and Studio.

## Reference

[Composing guide](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/index.md) · [MCP tools](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/tools.md) · [Glossary](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/words.md) · [Commands](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#commands) · [Development](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/development.md)

Bandroom's own code is under the [MIT license](https://github.com/zktx-mcp/bandroom-mcp/blob/main/LICENSE). The package, singing engine and [local audio analysis program](https://github.com/zktx-mcp/bandroom-mcp/blob/main/SOURCE-AVAILABILITY.md#audio-analysis) and models include third-party components under their own terms. Among them is the engine's library worldline, under GPL-2.0-or-later, and other code under the LGPL and MPL. [The source of the engine, OpenUtau 0.1.576 build 1,](https://github.com/zktx-mcp/bandroom-mcp/releases/download/v0.0.5/bandroom-vocal-0.1.576-1-source.tar.gz) is free to download.

[Source and rebuilding](https://github.com/zktx-mcp/bandroom-mcp/blob/main/SOURCE-AVAILABILITY.md) · [Third-party notices](https://github.com/zktx-mcp/bandroom-mcp/blob/main/THIRD_PARTY_NOTICES.txt) · [License texts](https://github.com/zktx-mcp/bandroom-mcp/tree/main/LICENSES)
