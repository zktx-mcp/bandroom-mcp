# Bandroom directory listing

## Claude

**Write a song together with Claude.**

Start with a few words about the mood you want. Ask Claude for a melody and an arrangement, then press Play in Studio. Mark the bars you want to change and leave a note for Claude. Lock the tracks you want to keep while you work on the rest together.

### Starter prompts

- Set up Bandroom in this folder and show me the available piano sounds.
- Write a gentle four-bar piano melody in C major and open Studio.
- Read my note on the last two bars and revise the ending. Keep the opening as it is.

## Codex

**Your AI can hear what it composes.**

When the app passes the requested audio to an audio-capable model, Codex can listen to the Studio mix. Ask it to listen to a passage, describe what stands out and refine the arrangement. Play the result together and decide what to keep.

### Starter prompts

- Set up Bandroom in this folder and write eight bars for piano and bass.
- Listen to bars 1–8. Can you hear the piano melody clearly over the bass?
- Adjust the balance if needed, then listen again and tell me what changed.

## Shared capabilities and requirements

Fit lyrics to a melody and render vocals locally with compatible voice files you supply. Import MIDI or RMIDI to edit an arrangement, then export MIDI for a sequencer. Save the whole mix as WAV or ask for one WAV of specific bars, named tracks or both. Naming tracks includes exactly those tracks even if muted. Otherwise your saved mutes apply. Every vocal you include needs a recording.

Bandroom requires a local session with access to the project folder. The repository plugin runs through Node.js and npm. Studio requires an embedded browser. Bandroom downloads a default instrument soundfont at setup when needed, and its singing, WAV transcription and stem separation components from GitHub only after you agree in conversation or Studio. Local WAV analysis on a Mac requires Apple silicon, arm64 Node.js and macOS 13.3 or later. On a Mac, rendering vocals requires Apple silicon and arm64 Node.js. Singing requires a Classic UTAU voicebank, or a compatible DiffSinger voicebank and vocoder, and sometimes a pronunciation file. Your AI app may pass tool responses and requested audio to its model provider.

## Product information

| Field | Value |
| --- | --- |
| Project | Bandroom |
| Publisher | zktx.io |
| Category | Music production |
| Capabilities | Local WAV transcription and stem separation, MIDI and RMIDI import, composition, arrangement, lyrics, local vocal rendering, mix playback, WAV, MIDI and RMIDI export |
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

A local stdio server for arrangement, lyrics, rendering requests, listening, work management, save points and export. Studio handles playback and synthesis in an embedded browser.

## Data handling

A song can contain personal data in its title, words, notes or file paths. Bandroom stores project files locally until the person removes or replaces them. History and work copies can preserve earlier content. There is no Bandroom account service. GitHub and npm supply the plugin, the packages and optional engines and analysis weights. Bandroom retrieves the default soundfont and license from the MuseScore mirror when needed. The host AI app handles model requests and may store tool outputs, including audio. See the [privacy notice](privacy.md) for details.
