# Third-party files

Release files, pinned, and one file Bandroom changed (below). The screen loads them through the import map, `imports.json` (the server puts it in `index.html`); the studio's audio worklet (`../engine/worklet.js`) and the server's engine run (`bandroom/engine/held.mjs`) load the same files by the same map. `yaml/` is the server's alone: the server's reader of `resources/` (`bandroom/engine/resources.mjs`) loads it as CommonJS by its path, and it is not in the map. Nothing is built when Bandroom runs.

| Folder | Package | Version | License | Files taken |
|---|---|---|---|---|
| `spessasynth_lib/` | [spessasynth_lib](https://github.com/spessasus/spessasynth_lib) | 4.4.13 | Apache-2.0 | `dist/index.js` |
| `spessasynth_core/` | [spessasynth_core](https://github.com/spessasus/spessasynth_core) | 4.4.16 | Apache-2.0 | `dist/index.js` changed by Bandroom (below), `dist/rolldown-runtime-D8jQpDG7.js` |
| `fflate/` | [fflate](https://github.com/101arrowz/fflate) | 0.8.4 | MIT | `esm/browser.js` |
| `stb-vorbis/` | [stb-vorbis](https://www.npmjs.com/package/stb-vorbis) | 0.0.8 | Apache-2.0 | `dist/index.js` |
| `yaml/` | [yaml](https://www.npmjs.com/package/yaml) | 2.9.1 | ISC | the JavaScript files of `dist/` (CommonJS), unchanged; package archive SHA-256 `4ef6c54cf559b8a207b7b518378230805a1c84af239b14960e8c67c7d59de5d3` |

The singing engine is not here: it is built apart (`engine/vocal/` in the Bandroom Git checkout). No voicebank, vocoder or pronunciation data is shipped: Sing uses only those in the project's `resources/` folder. After download consent, the host uses the vendored fflate directly in `src/unpack.mts` to unpack the verified engine archive.

Each folder keeps the package's `LICENSE`. To update Core, follow `engine/spessasynth_core/README.md` in the Bandroom Git checkout. For other packages, replace the listed release files and their licenses; for spessasynth_lib, also carry over the release's audio worklet source, which `../engine/worklet.js` holds as plain JavaScript changed by Bandroom. Check playback in the studio after any update.

## Changed file: `spessasynth_core/index.js`

This file is not the one released. Bandroom changed spessasynth_core 4.4.16's source and built this file from it; it stays under the package's license (Apache-2.0, `spessasynth_core/LICENSE`). `rolldown-runtime-D8jQpDG7.js` and `LICENSE` are the release's, unchanged.

- Changed: SHA-256 `3228510e6528b09f65e277367ed3c645f601a92f0f0e42e16a9bdb319243c137`.
- Released `dist/index.js` it replaces: SHA-256 `b243c2f52da92614142b1e10441c1f6d4ebd83ea85b1c472e382d81fc6446a62`.

Bandroom sends this receiver each message with who sent it (its origin), the group of messages it belongs to and, on a bank select, the soundfont it binds (`../engine/dispatcher.js`). A program change that chooses a soundfont's drum kit by its program alone says so, and in XG and General MIDI 2, which have no bank number for such a kit, the receiver takes it from the bound soundfont. The server's engine run (`bandroom/engine/held.mjs`) reads the receiver’s selections and held values. For RMIDI, `bandroom/engine/rmidi.mjs` also compares the source performance with the completed file, using the receiver’s material, tuning, rhythm and controller decisions. Those two checks advance the clock without rendering audio. For `listen` and WAV export, `bandroom/engine/audio.mjs` runs the studio’s song processor on the server with the saved vocal renders and mix. Listening and WAV exports without a track list use the saved mutes. For a WAV with a track list, `bandroom/listening.py` silences only the unselected tracks from the start, leaving saved mutes unchanged.

The changed Core exposes the receiver and SoundFont decisions used by those comparisons. It reads and writes the low sample bytes in SoundFont 2.04 and can wrap and extract an exact Standard MIDI File without rewriting its events.

The pan and the reverb, chorus and delay sends of a saved vocal line are Core's own calculation, the one its voices go through. In the changed Core they are functions that need no channel, and `mixCenteredSound` calls them for a line as for a centered voice of an SF2 bank without default modulators of its own (Core's default for CC 94). Just before Core renders a span, the song processor (`../engine/worklet.js`) gives it each line's samples of that span, at Core's rate, with the line's mute and volume applied. At every update, go through the list at the top of `engine/spessasynth_core/src/synthesizer/audio_engine/channel/centered_sound.ts`: the default modulators, how a controller becomes a pan or a send, `gsDelayActive`, and where `process` takes the sends and in what order it runs the effects.

A plain release file does not have these changes: a newer release replaces this file only with Bandroom's changes carried over to it.
