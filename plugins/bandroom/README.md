# Bandroom

Write a song with your assistant, listen in Bandroom Studio and mark the bars you want to change. The project folder you open on your Mac can hold several independent songs.

## Install in Claude Code

Use macOS with Node.js 22.14.0 or later, npm, Git and the Claude Code CLI. If Bandroom is already installed or registered as an MCP server in Claude Code, skip this step. Otherwise, ask your assistant to run these commands in order or run them in Terminal under the same Mac account as Claude Desktop.

```sh
claude plugin marketplace add zktx-mcp/bandroom-mcp
claude plugin install bandroom@bandroom-mcp --scope user
```

The plugin starts a local MCP server through `npx`, which downloads Bandroom from npm if needed. Skip manual server registration. See the [installation guide](https://github.com/zktx-mcp/bandroom-mcp#2-install-one-plugin) for other installation options.

## Start a song

Open a new folder in a local session. For playback, mixing and vocal rendering, use the Code tab in Claude Desktop with an embedded browser. Check the folder before approving any commands.

Try these prompts in order.

1. “Use Bandroom in this folder. Create a project here if needed and check that a piano sound is available.”
2. “Write four bars of solo piano in C major at 90 BPM. Open Studio in this app so I can play them.”
3. “Make the last bar softer and let the final chord ring.”
4. “Save the song as a WAV file in this project.”

A new project tries to download the default soundfont and its license. If either fails, tell your assistant, “Retry the failed soundfont or license download with `connect` from the Bandroom installation this app is running, and follow any hint it gives.” If the soundfont failed and a working `.sf2`, `.sf3` or `.dls` of your own is directly in `resources/`, Bandroom uses yours and you can skip this. If only the license failed, retry even with a soundfont of your own.

To [separate or transcribe a project WAV](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/studio.md#compare-a-recording) on a Mac, use Apple silicon, arm64 Node.js and macOS 13.3 or later. Review the missing components, total download and terms. Agree in conversation or Studio to download them from Bandroom’s GitHub release. Keep your session connected while analysis runs locally.

For local singing on a Mac, use Apple silicon and arm64 Node.js. Once the project is open, ask your assistant to check the optional singing engine. If it’s missing, review the size and terms, then agree in conversation or choose **Download OpenUtau** in Studio status. Either choice starts the same background download from Bandroom’s GitHub release into your user cache. Supply a Classic UTAU voicebank, or a DiffSinger one and a matching vocoder, and any required pronunciation files in `resources/`. You can write lyrics without these files.

## Shape the music

The plugin points your assistant to the manuals your project uses. A direct npm connection follows those same manuals. You can keep a personal method or reuse settings across songs with [project presets](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/projects.md#skills-and-project-presets).

- [Separate or transcribe a recording](skills/transcribe-audio/SKILL.md) — “Separate my project WAV and transcribe only the bass.”
- [Play the instruments](skills/play-instruments/SKILL.md): “The strings sound stiff. Let them breathe with the melody.”
- [Shape the vocals](skills/shape-vocals/SKILL.md): “Sing the verse like a quiet ballad and add a harmony to the last chorus.”
- [Balance and save](skills/balance-and-save/SKILL.md): “The piano covers the voice. Then save a version without the voice as WAV.”

For a WAV, ask for the whole mix, specific bars, named tracks or both. Naming tracks includes exactly those tracks, even muted ones. Otherwise your saved mutes apply. Every included vocal needs a recording. Each mix uses the same WAV path for that work in `exports/`. See [Export your song](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/studio.md#export-your-song).

## What your assistant receives

Bandroom returns the song information your assistant requests. Reading can mark change notifications as seen across connected sessions. Opening the project or pressing Play sends no audio to the assistant. The assistant can request audio of any bars even when Studio is closed. A delegated source listening request can return an excerpt of a WAV in this project. Local analysis alone sends no audio. Your app may forward tool results, including that audio, to an external model.

[Documentation](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/README.md) · [Privacy](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/privacy.md) · [Terms](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/terms.md) · [Support on GitHub Issues](https://github.com/zktx-mcp/bandroom-mcp/issues)
