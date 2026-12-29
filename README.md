# Bandroom

**Make music with AI. Stay in creative control.**

Write melodies and lyrics, arrange instruments and shape how a vocal is sung. You and your assistant work on the same song in a folder on your Mac. Your assistant edits it through a local Model Context Protocol (MCP) server. Open Bandroom Studio inside your AI app to listen, mark a passage and hear your changes.

[Get started with four bars of piano](#getting-started)

![Bandroom Studio playing Daybreak with highlighted lyrics, five tracks, a vocal waveform and the piano roll](https://raw.githubusercontent.com/zktx-mcp/bandroom-mcp/main/docs/images/bandroom-studio.jpg)

## What can you create?

- “Keep my piano melody exactly as it is. Add a walking bass and soft jazz drums.”
- “Let the strings build from a whisper in bar 17 to a dramatic swell in bar 24.”
- “In the final chorus, add a second voice singing a third above the melody.”
- “Listen to the chorus. Is the piano drowning out the lead vocal?”
- “Save the mix as WAV and the instrumental arrangement as MIDI.”

To render vocals, bring your own voicebank and any required vocoder and pronunciation files. Your assistant can hear the mix only if your app passes it the audio and the model supports listening.

## You stay in control

- **Choose what to delegate.** Lock a track to protect its contents from AI edits. Arrangement changes can still affect how it plays.
- **Point to the music.** Shift+drag across bars and tracks, then leave a memo there or tell your assistant what to change.
- **Compare ideas.** Put alternate parts, voices or performances on separate tracks and switch between them with the mute buttons.
- **Take the song with you.** WAV keeps the mix with recorded vocals. Open the MIDI file in your favorite digital audio workstation (DAW) to keep arranging the instruments.

## Getting Started

Make a four-bar piano piece and play it in your AI app. You can do this without voice files or a Python installation.

### 1. Check your setup

- Use **macOS** with [Node.js](https://nodejs.org/) **22.14.0 or later**, npm and [Git](https://git-scm.com/install/mac). Rendering vocals on a Mac requires **Apple silicon** and an arm64 Node.js installation. Connect to the internet for installation, the singing engine and the instrument download in each new project.
- Already working on a song? Check [work format compatibility before updating](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#update-bandroom). Backups keep the same format as the song.
- For Studio, use the **Code** tab in **Claude Desktop** or **Codex desktop**. Choose a local session on your Mac with an **embedded browser**. Availability varies by session. Before installing, you can ask your assistant, “Can this session open a local web page inside the app?” A terminal session can write music and export files, but it cannot open Studio for playback, mixing or vocal rendering.

### 2. Install one plugin

Choose **one** app below. These commands require its command-line tool (CLI). If it's missing, ask your local assistant to help set it up using the official instructions linked below.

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

The plugin starts Bandroom through `npx`, which downloads the package from npm if needed. Install once per account and skip manual server registration.

On supported systems, the server downloads a missing singing engine in the background from this project's GitHub release when it starts. On Apple silicon the engine alone is about 52 MB to download and 147 MB unpacked in your user cache. You can compose meanwhile. If the download fails, start a new session to try again. Only new vocal renders require the engine. Studio shows whether it is ready once the song has a vocal track.

### 3. Open a folder for your song

Create a folder such as `FirstSong` on your Mac. Its **entire path**, including parent folders, must use only ASCII characters, such as English letters, digits and spaces.

In **Claude Desktop (Code tab)** or **Codex desktop**, open that folder and start a **new local session** there. This setup uses the installation on your Mac, so avoid cloud sessions. Send this message to the assistant.

> I want to use Bandroom MCP in this folder.

If prompted, check the folder before trusting it. Allow the `bandroom` server and its tools for this song. The assistant runs Bandroom's commands for you. Approve only the actions you expect in this folder, such as `bandroom-mcp/dist/main.mjs` followed by `init` to create the project or `studio` to start Studio. If the folder is wrong, stop and reopen the intended one.

The assistant opens an existing song or creates a project here. A new project tries to download a soundfont (about 40 MB of instrument sounds) and its license. **If the download fails**, the project still exists. Ask the assistant to run `bandroom-mcp connect` in the same folder and confirm that a piano sound is available before composing.

**Audio privacy.** Opening the project or pressing Play sends no audio to the AI. The assistant can request audio of any bars as it works, even with Studio closed. Your app may send that audio to an external model.

### 4. Write and play four bars

> Write four bars of solo piano in C major at 90 BPM. Give the right hand a gentle melody over broken chords in the left. End on C. Open Bandroom Studio in this app's embedded browser.

Wait for the piano track and notes to appear in Studio. Click **Play** or press **Space**. You should hear the melody over the chords and see the playhead move across four bars. Click **Stop** or press **Space** again to pause.

To try a change, **Shift+click** the last bar in the piano lane. Tell the assistant, “Make just this bar softer and let the last chord ring.” Once the edit appears, click the first bar and play it again.

**No Bandroom tools?** Check that you're in a local session under the same Mac account, the plugin is enabled, the app can run Node.js and you allowed the server. Restart the app and reopen the folder.

**No embedded browser?** Switch to a session that has one. Studio opens only inside the app.

## Keep making music

- [Work in Studio](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/studio.md) to choose sounds, mark passages and balance the mix. **Download WAV** saves the mix with any unmuted rendered vocals. MIDI and RMIDI carry lyric events without recorded voices.
- [Add singing](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/studio.md#add-singing) with your own Classic UTAU voicebank, or a DiffSinger one and a matching vocoder, and any needed pronunciation files. You can write lyrics without them.
- [Manage projects and updates](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md) or [troubleshoot a project](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#troubleshooting).

## Other ways to install

Instead of a plugin, register **one** local stdio MCP server named `bandroom` for your account. Set it to run `npx -y bandroom-mcp@0.0.5` or install with `npm install --global bandroom-mcp` and set it to run `bandroom-mcp` without arguments.

## Reference

[Composing guide](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/index.md) · [MCP tools](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/tools.md) · [Glossary](https://github.com/zktx-mcp/bandroom-mcp/blob/main/bandroom/guide/composing/words.md) · [Commands](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#commands) · [Development](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/development.md)

Bandroom's own code is under the [MIT license](https://github.com/zktx-mcp/bandroom-mcp/blob/main/LICENSE). The package and the singing engine it downloads also bring third-party parts under their own terms. Among them is the engine's library worldline, under GPL-2.0-or-later, and other code under the LGPL and MPL. [The source of the engine, OpenUtau 0.1.576 build 1,](https://github.com/zktx-mcp/bandroom-mcp/releases/download/v0.0.5/bandroom-vocal-0.1.576-1-source.tar.gz) is free to download.

[Source and rebuilding](https://github.com/zktx-mcp/bandroom-mcp/blob/main/SOURCE-AVAILABILITY.md) · [Third-party notices](https://github.com/zktx-mcp/bandroom-mcp/blob/main/THIRD_PARTY_NOTICES.txt) · [License texts](https://github.com/zktx-mcp/bandroom-mcp/tree/main/LICENSES)
