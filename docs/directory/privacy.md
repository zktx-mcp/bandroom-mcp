# Bandroom privacy notice

Bandroom is local software maintained by zktx.io. It does not require a Bandroom account. This notice covers the plugin and the Bandroom program it launches. Your AI app, model provider, package registry and file storage services operate under their own policies.

## What stays in the project

Bandroom reads and writes the project you open. Your song can contain personal information in lyrics, track names, tags, memos and other text. Local project data includes musical edits, author labels, resource choices, synthesized vocal renders, mix settings, mutes, selections and save points. Connected assistants share the label `ai.main`. Reading can advance a shared notification cursor. File paths and error details can appear in local diagnostics.

Studio runs on the loopback interface. Stem separation and transcription run locally and save WAVs and MIDI drafts in the project. Optional singing uses the voicebanks you provide and runs on your computer. Bandroom does not upload projects to a Bandroom service or use a hosted singing service.

## What can leave the device

- Your AI app receives MCP responses. These can include song data, lyrics, memos, selections, filenames, paths, and diagnostics. The assistant can request WAV audio of any bars as it works, without a separate instruction for each request, even when Studio is closed. A delegated source listening request can also return an excerpt of a project WAV. Local analysis alone sends no audio. The app may save responses or send them to a model provider. Pressing Play does not itself send audio to the assistant. Bandroom keeps no recording of listening replies.
- Installing or updating can contact GitHub and npm. On setup or a requested retry, Bandroom can fetch the default instrument soundfont and its license from [the MuseScore mirror](https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/). Bandroom fetches missing singing, separation or transcription components from its GitHub release only with your consent in conversation or Studio. For conversation, Bandroom relies on the assistant to report your consent. It stores no consent preference and never retries on startup. These downloads send ordinary network requests, including the source IP address, without song content or project information. Bandroom does not download voicebanks or vocoders.
- If you use a synced folder or share an export, your chosen services or recipients can receive those files.

## Retention and choices

Local files remain until replaced or removed. Each work keeps an edit history, so editing or deleting an item can leave earlier text in the history or work copies. A successful new render replaces that track's stored audio. A save point stores no vocal recording. A full work copy includes saved recordings. Close Bandroom before removing a project, and account for copies in backups, exports and synced storage. Uninstalling the plugin leaves project folders in place, and downloaded optional components in the `bandroom-mcp` folder of your user cache folder, which holds no song data. You can delete that folder while Bandroom is closed. Manage chat records and tool outputs in the host app.

[Contact the maintainers through GitHub Issues](https://github.com/zktx-mcp/bandroom-mcp/issues). Posts are public. Do not include private data, credentials or full logs.
