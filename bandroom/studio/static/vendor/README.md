# Third-party files

Unmodified release files, pinned. The screen loads them through the import map, `imports.json` (the server puts it in `index.html`); the studio's audio worklet (`../engine/worklet.js`) and the server's engine run (`bandroom/engine/held.mjs`) load the same files by the same map. Nothing is built.

| Folder | Package | Version | License | Files taken |
|---|---|---|---|---|
| `spessasynth_lib/` | [spessasynth_lib](https://github.com/spessasus/spessasynth_lib) | 4.4.13 | Apache-2.0 | `dist/index.js` |
| `spessasynth_core/` | [spessasynth_core](https://github.com/spessasus/spessasynth_core) | 4.4.16 | Apache-2.0 | `dist/index.js`, `dist/rolldown-runtime-D8jQpDG7.js` |
| `fflate/` | [fflate](https://github.com/101arrowz/fflate) | 0.8.4 | MIT | `esm/browser.js` |
| `stb-vorbis/` | [stb-vorbis](https://www.npmjs.com/package/stb-vorbis) | 0.0.8 | Apache-2.0 | `dist/index.js` |

Each folder keeps the package's `LICENSE`. To update, download the new release, replace the files above, and check playback in the screen.
