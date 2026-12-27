# Development

[Getting Started](../README.md#getting-started) · [Project commands](projects.md#commands) · [Composing guide](../bandroom/guide/composing/index.md)

## Build and test

Run these commands from the repository root. Bandroom's Python runs in the Node.js host through Pyodide. The development environment supplies pytest to that same host.

```sh
npm ci
npm run build
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
node tests/pyodide.mjs .venv/lib/python3.11/site-packages
npm run test:node
npm run release:check
```

The Node tests check the protocol, Studio server and operations that wait on the host in `tests/waiting/`. Both workflows use `npm run test:node` to run the two test files sequentially.

## Build the singing engine

The npm package brings the engine built for each system in `RELEASED` ([system.mjs](../engine/vocal/system.mjs)): `osx-arm64`, `win-x64` and `linux-x64`. A source checkout has no engine until it is built. One command on a Mac with Apple silicon builds all three. It needs the .NET SDK that [global.json](../engine/vocal/global.json) names and unmodified Git checkouts of OpenUtau 0.1.576 (commit `bc194b6fe4897427a73066390b286e11205fd10f`) and [csharp-pinyin](https://github.com/wolfgitpr/csharp-pinyin) (commit `217de636b0223bb4c60b7f0b9d107d288303fed5`):

```sh
node engine/vocal/build.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of NuGet packages>]
```

With a folder of NuGet packages, the build takes packages from there alone. The engines go to `engine/vocal/dist/<system>/`, which Git ignores. Everything but Sing works without them. The build runs the Mac's engine to ask it for its pronunciation methods, and runs no other system's program.

The pronunciation data that OpenUtau and csharp-pinyin embed is left out; a project supplies it. The first build writes `engine/vocal/packages.<system>.lock.json` for each system; commit them, and later builds take those packages only. The license texts that the packages bring go to `licenses/` beside each engine.

To move to a newer OpenUtau, change the commit in [sources.mjs](../engine/vocal/sources.mjs) and the two workflows and the version in `bandroom/core/singing.py`, remove the lock files, build, and check the tests and a render. Check the archives in [source-companion.mjs](../scripts/source-companion.mjs) and the versions in [SOURCE-AVAILABILITY.md](../SOURCE-AVAILABILITY.md), `LICENSES/worldline.txt` and the third-party notices against it too.

## Pack the engine's source

The engine holds libraries under the GPL, LGPL and MPL, whose source goes with every release. [SOURCE-AVAILABILITY.md](../SOURCE-AVAILABILITY.md) says what they are and how to build them. One command packs that source with the same checkouts the engine is built from. It needs `git`, `tar` and `unzip`, on macOS or Linux, and builds nothing:

```sh
node scripts/source-companion.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of archives>]
```

It takes Bandroom's own files as Git tracks them, so run it in a Git checkout. It downloads the other archives, or reads them from the folder, under the names the script gives. Each one has to match its SHA-256. From these archives it leaves out folders named `test` or `tests` and any `.wav`, `.exe` and `.dll` file, as no build of the engine uses them. The result is `build/bandroom-mcp-<version>-source.tar.gz`, which Git ignores.

## Check a release

The release check needs the singing engine built for every system in `RELEASED`, the address of this version's source in the README, `SOURCE-AVAILABILITY.md` and `LICENSES/worldline.txt`, and every text in `LICENSES/` that the third-party notices or `LICENSES/worldline.txt` name. A release also needs a lock file for each system and a license text for every package (its own, or `LICENSES/<package>.txt`); elsewhere the check names what is missing of these and goes on.

[The release check](../scripts/release-check.mjs) compares the version in `package.json` with `server.json`, both plugins, the plugin launcher, the README's npx command and `bandroom/__init__.py`. For a GitHub release it checks the tag and prerelease flag too. It packs the built package into `release/` alongside `server.json`.

[CI](../.github/workflows/ci.yml) runs the checks on pushes and pull requests. Publishing a GitHub release starts the [publish workflow](../.github/workflows/publish.yml). It attaches the engine's source to that release, unless the release already has the file, and never replaces one. It then downloads the file from its public address and stops if its contents differ from the source it packed. Only after that does it publish the checked package to npm, using Trusted Publishing with GitHub OIDC. For a stable release, once npm serves the version, the workflow registers the matching `server.json` in the MCP Registry.

## Licenses and engine sources

Bandroom's own code uses the [MIT license](../LICENSE). The package's third-party parts keep their own: see the [third-party notices](../THIRD_PARTY_NOTICES.txt), the [license texts](../LICENSES/) and the [engine's source](../SOURCE-AVAILABILITY.md).

- Studio uses SpessaSynth (Apache-2.0) with fflate (MIT) and stb-vorbis (Apache-2.0). See the [managed engine source and offline verification instructions](../engine/spessasynth_core/README.md) and [vendor notes](../bandroom/studio/static/vendor/README.md) for Bandroom's changes to spessasynth_core 4.4.16.
- The server uses yaml (ISC). For singing it runs OpenUtau (MIT, with its native library worldline under GPL-2.0-or-later) as a process of its own, called by [Bandroom's program](../engine/vocal/).
- Python reads MIDI with mido (MIT) and uses packaging (Apache-2.0 or BSD-2-Clause). npm installs Pyodide (MPL-2.0) and other dependencies with their own licenses.
