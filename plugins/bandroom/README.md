# Bandroom

Write a song with your assistant, listen in Bandroom Studio and mark the bars you want to change. Bandroom keeps one song in the project folder you open on your Mac.

## Install in Claude Code

Use macOS with Node.js 22.14.0 or later, npm, Git and the Claude Code CLI. If Bandroom is already installed or registered as an MCP server in Claude Code, skip this step. Otherwise, ask your assistant to run these commands in order or run them in Terminal under the same Mac account as Claude Desktop.

```sh
claude plugin marketplace add zktx-mcp/bandroom-mcp
claude plugin install bandroom@bandroom-mcp --scope user
```

The plugin starts a local MCP server through `npx`, which downloads Bandroom from npm if needed. When the server first starts, it also downloads the singing engine for your computer from Bandroom's GitHub release, in the background, and keeps it in your user cache folder. Skip manual server registration. See the [installation guide](https://github.com/zktx-mcp/bandroom-mcp#2-install-one-plugin) for other installation options.

## Start a song

Open a new folder with an ASCII-only path in a local session. For playback, mixing and vocal rendering, use the Code tab in Claude Desktop with an embedded browser. Check the folder before approving any commands.

Try these prompts in order.

1. “Use Bandroom in this folder. Create a project here if needed and check that a piano sound is available.”
2. “Write four bars of solo piano in C major at 90 BPM. Open Studio in this app so I can play them.”
3. “Make the last bar softer and let the final chord ring.”
4. “Save the song as a WAV file in this project.”

A new project tries to download the default soundfont and its license. If the download fails, ask your assistant to run `bandroom-mcp connect` in the same folder. For optional local singing, supply a Classic UTAU voicebank, or a DiffSinger one and a matching vocoder, and any required pronunciation files in `Resources/`. You can write lyrics without these files.

## What your assistant receives

Bandroom returns the song information your assistant requests. Reading can mark change notifications as seen across connected sessions. Opening the project or pressing Play sends no audio to the assistant. The assistant can request audio of any bars even when Studio is closed. Your app may forward tool results, including that audio, to an external model.

[Documentation](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/README.md) · [Privacy](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/privacy.md) · [Terms](https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/terms.md) · [Support on GitHub Issues](https://github.com/zktx-mcp/bandroom-mcp/issues)
