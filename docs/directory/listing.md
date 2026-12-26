# Bandroom directory listing

**Bandroom** · Make music with AI

## Description

Write music with an AI assistant in a local project on your Mac. Start with an idea in plain language. Ask for a melody or accompaniment, open Studio inside your app and press Play. Mark a passage to revise it, leave a memo, lock a track or balance the mix yourself.

Fit lyrics to a melody and render vocals locally with compatible voice files you supply. The assistant can request audio of any bars while composing. Save the full mix as WAV. Export MIDI to continue in a sequencer.

Bandroom requires a local session with access to the project folder. The repository plugin runs through Node.js and npm. Studio requires an embedded browser. Bandroom downloads a default instrument soundfont at setup when needed. Singing requires a compatible DiffSinger voicebank, vocoder and sometimes a pronunciation file. Your AI app may pass tool responses and requested audio to its model provider.

## Starter prompts

- Use Bandroom in this folder and check which piano sounds are available.
- Write a gentle four-bar piano piece in C major and open Studio.
- Back up the current song and tell me the backup number.

## Product information

| Field | Value |
| --- | --- |
| Project | Bandroom |
| Publisher | zktx.io |
| Category | Music production |
| Capabilities | MIDI composition, arrangement, lyrics, local vocal rendering, mix playback, WAV and MIDI export |
| Authentication | No Bandroom login or API key |
| Commerce | No in-plugin payments or transactions |
| Website | https://github.com/zktx-mcp/bandroom-mcp |
| Documentation | https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/README.md |
| Support | https://github.com/zktx-mcp/bandroom-mcp/issues |
| Privacy | https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/privacy.md |
| Terms | https://github.com/zktx-mcp/bandroom-mcp/blob/main/docs/directory/terms.md |
| Logo | [Square PNG](../../plugins/bandroom/assets/bandroom.png) |
| Small icon | [Square PNG](assets/composer.png) |
| Screenshot | [Studio](../images/bandroom-studio.jpg) |
| Review scenarios | [Five examples and three boundary cases](review-cases.json) |

## What the plugin provides

A local stdio server for arrangement, lyrics, rendering requests, listening, backup and export. Studio handles playback and synthesis in an embedded browser.

## Data handling

A song can contain personal data in its title, words, notes or file paths. Bandroom stores project files locally until the person removes or replaces them. History and backups can preserve earlier content. There is no Bandroom account service. GitHub and npm supply the plugin and packages. Bandroom retrieves the default soundfont and license from the MuseScore mirror when needed. The host AI app handles model requests and may store tool outputs, including audio. See the [privacy notice](privacy.md) for details.
