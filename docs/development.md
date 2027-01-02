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
```

The Node tests check the protocol, Studio server and operations that wait on the host in `tests/waiting/`. Both workflows [prepare the singing engine](#prepare-the-engines-archives) before testing and use `npm run test:node` to run its test files sequentially.
`bandroom/export/engine_effects.py` holds what the vendored synthesizer engine takes for each effect type and generator. When that engine changes, write it again with `node scripts/engine-effects.mjs` and check by hand what no message of the engine gives: the names, meanings and units in `bandroom/export/effect_types.py` and the generator tables in `bandroom/core/lookup.py`. The tests fail while the file is of another engine.

## Build the singing engine

The npm package holds no singing engine. A GitHub release holds one archive for each target in [`RELEASED`](../engine/vocal/system.mjs) (`linux-x64`, `osx-arm64` and `win-x64`), and an installed Bandroom [downloads its own](#how-an-installed-bandroom-gets-the-engine). A source checkout sings with the engine in its own `engine/vocal/dist/` and downloads none as it runs. For the engine a release already holds, [prepare the archives](#prepare-the-engines-archives) instead of building.

Build the engine to change it or to check a build of your own. One build on Ubuntu x64 or a Mac with Apple silicon makes all three. Use the .NET SDK in [global.json](../engine/vocal/global.json) and clean Git checkouts of OpenUtau 0.1.576 (commit `bc194b6fe4897427a73066390b286e11205fd10f`) and [csharp-pinyin](https://github.com/wolfgitpr/csharp-pinyin) (commit `217de636b0223bb4c60b7f0b9d107d288303fed5`). Sing from the checkout then uses your build.

```sh
node engine/vocal/build.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of NuGet packages>]
```

With a folder of NuGet packages, the build takes packages from there alone. [OpenUtau.Core.targets](../engine/vocal/OpenUtau.Core.targets) selects the same ONNX Runtime CPU package on both hosts. The engines go to `engine/vocal/dist/<system>/`, which Git ignores. The build runs only the host's engine to get its pronunciation methods, its configuration defaults and which expression each type of voice takes. Rebuild after a change to `engine/vocal/`: Bandroom reads these from the built `engine.json`. It copies the resulting `engine.json` to each other target after comparing the OpenUtau and Pinyin assemblies byte for byte.

The pronunciation data that OpenUtau and csharp-pinyin embed is left out; a project supplies it. The first build writes `engine/vocal/packages.<system>.lock.json` for each system; commit them, and later builds take those packages only. The license texts that the packages bring go to `licenses/` beside each engine.

To move to a newer OpenUtau, change the commit in [sources.mjs](../engine/vocal/sources.mjs) and the two workflows, [give the engine a new release](#release-a-new-engine-or-the-same-one-again), remove the lock files, build, and check the tests and a render. Check the archives in [source-companion.mjs](../scripts/source-companion.mjs) and the versions in [SOURCE-AVAILABILITY.md](../SOURCE-AVAILABILITY.md), `LICENSES/worldline.txt` and the third-party notices against it too.

## Prepare the engine's archives

One script prepares the archives in `build/` for the tests and the release check. What it does depends on [`engine/vocal/release.json`](../engine/vocal/release.json), not on the arguments.

**A released engine**, when the file has `archives`. Run `npm run build` first.

```sh
node scripts/engine-archives.mjs
```

This downloads the released source and all three archives (about 163 MB), checks their size and SHA-256 and **replaces the engines in `engine/vocal/dist/`** with the released ones. It builds nothing, even when given checkouts. If you have a build of your own there, copy it elsewhere first.

**A new engine**, when the file has only the [three values of a new engine](#release-a-new-engine-or-the-same-one-again).

```sh
node scripts/engine-archives.mjs [<OpenUtau checkout> <csharp-pinyin checkout> [<folder of NuGet packages>]]
```

With the checkouts, the script builds the engines first. Without them it packs the ones already in `engine/vocal/dist/`.

Each archive, `build/bandroom-vocal-<OpenUtau version>-<revision>-<system>.zip`, holds the engine and, in `notices/`, the license, the third-party notices, the source availability and the license texts. Git ignores `build/`.

### Release a new engine, or the same one again

[`engine/vocal/release.json`](../engine/vocal/release.json) says which engine Bandroom uses: the OpenUtau version, the revision of Bandroom's build of it, and the GitHub release that holds its files.

- **A new engine.** After a change to `engine/vocal/` or the sources it is built from, write the three values alone: raise the revision (or start again at 1 for another OpenUtau version) and name the release about to be made. Change the source address in the README, `SOURCE-AVAILABILITY.md` and `LICENSES/worldline.txt` with it. That release builds, attaches and publishes the files. Rendering a track again then asks the person to confirm the changed engine.
- **The same engine again.** After that release is published, add `inputs`, `archives` and `source` to `release.json` from `engine/vocal/shipped.json` in its npm package, as they are there. Leave out `about`: it is what the engine says of itself, in the names its makers wrote, and the release check reads it from the archives. Later releases take the published archives and source by their size and SHA-256 and build no engine. A change to the engine's inputs stops `scripts/engine-archives.mjs` and the release check until the engine gets a new release.

### How an installed Bandroom gets the engine

The release check writes `engine/vocal/shipped.json` into the npm package: what the engine says of itself, and the address, size and SHA-256 of each archive and of the source. A package with that file is an installed one. Only the person’s agreement in conversation or Studio starts preparation. The MCP tool `download_singing_engine` and the Studio button both use the package’s archive SHA-256 from the offer. The host selects the archive. [src/engine.mts](../src/engine.mts) downloads it into the user cache in the background, checks its size and SHA-256 before unpacking and puts it in place whole. The initiating server owns the transfer. Other processes observe it. Stopping the server interrupts it, and startup never retries. Existing folders stay intact even when incomplete or inaccessible. When updating the engine, check the terms shown in [vocal.py](../bandroom/engine/vocal.py) against the shipped notices.

## Pack the engine's source

The engine holds libraries under the GPL, LGPL and MPL, whose source is in the same GitHub release as the engine. [SOURCE-AVAILABILITY.md](../SOURCE-AVAILABILITY.md) says what they are and how to build them. One command packs that source with the same checkouts the engine is built from. It needs `git`, `tar` and `unzip`, on macOS or Linux, and builds nothing:

```sh
node scripts/source-companion.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of archives>]
```

It takes Bandroom's own files as Git tracks them, so run it in a Git checkout. It downloads the other archives, or reads them from the folder, under the names the script gives. Each one has to match its SHA-256. From these archives it leaves out folders named `test` or `tests` and any `.wav`, `.exe` and `.dll` file, as no build of the engine uses them. The result is `build/bandroom-vocal-<OpenUtau version>-<revision>-source.tar.gz`. Once `release.json` pins the engine it packs nothing: the source published with the engine stays its source.

## Prepare transcription and separation

Run `npm run build` first. Run `node scripts/analysis-archives.mjs` in the repository on Ubuntu x64 or macOS arm64. For an offline build, append a folder containing all required files under their download names. For the codeload archive use the full commit hash as its name. The singing engine’s released files can also be prepared offline with `node scripts/engine-archives.mjs --local <folder>`.

[The analysis record](../bandroom/engine/analysis.json) identifies audio.cpp, its Bandroom build revision, the independent model files, their releases of origin and the build inputs. A source checkout can run analysis from `build/transcription/osx-arm64/` with the recorded upstream Mac CLI under `audiocpp_cli` and the exact model filenames and hashes in the record. It never fetches missing files at runtime.

For new files the script verifies the upstream source, Zig distribution and model downloads by size and SHA-256. Use CMake 3.20 or later as required by the pinned upstream source, Make, Bash and tar. The Ubuntu 26.04 build uses the runner’s LLVM install name tool to configure the Darwin target. If absent, it extracts the verified Ubuntu LLVM package in the temporary build directory using `dpkg-deb`. Include that package in the offline folder only if needed. No system installation occurs. [The recipe](../engine/analysis/build.sh) builds three CPU programs in sequence from the same unmodified source, using Zig for Windows, Linux and macOS. See [source and rebuilding](../SOURCE-AVAILABILITY.md#audio-analysis). Each program or model gets a ZIP in `build/` with its license texts. The source ZIP includes the recipe and selected code. The release check verifies those files against `build/analysis.json` and records the internal hashes in `engine/vocal/shipped.json` under `analysis`. An installed package offers only missing components after showing their terms. The same CLI serves both features.

For reuse, copy `inputs`, `archives` and `source` from the published package’s `analysis` into a `published` object in the analysis record. Copy each published `analysis.weights` entry into `archive` on its matching model. Preserve the release of origin for each unchanged component. To publish changed programs, remove `published`, update the shared revision, release of origin, source address and affected inputs. To publish a changed model remove its `archive` and update its own origin and pins. Verify the applicable notices and user guidance with every change. Unchanged files stay on the release that first supplied them.

## Check a release

Run `npm run release:check` after building Bandroom and [preparing the engine's archives](#prepare-the-engines-archives) for every system in `RELEASED` and [preparing the analysis files](#prepare-transcription-and-separation). The check unpacks each archive as an installed Bandroom does and requires what it needs to run, with its notices. It requires the address of the engine's source in the README, `SOURCE-AVAILABILITY.md` and `LICENSES/worldline.txt`, and every text in `LICENSES/` that the third-party notices or `LICENSES/worldline.txt` name. Missing lock files or package license texts (the package's own or `LICENSES/<package>.txt`) block a release and produce warnings elsewhere.

[The release check](../scripts/release-check.mjs) compares the version in `package.json` with the top-level and root package versions in `package-lock.json`, `server.json`, both plugins, the plugin launcher, the README's npx command and `bandroom/__init__.py`. For a GitHub release it checks the tag and prerelease flag too. It packs the built package into `release/` alongside `server.json`.

[CI](../.github/workflows/ci.yml) runs the checks on branch pushes and pull requests. Pushing a tag does not start CI. Publishing a GitHub release starts the [publish workflow](../.github/workflows/publish.yml). It attaches new program, source and weight archives to that release, unless the release already has a file by that name, and never replaces one. It then downloads every engine file the package names from its public address, a pinned engine's too, and stops if the size or SHA-256 differs. After such a stop, re-run only the failed jobs: running all of them builds a new engine again, and its files need not come out byte for byte the same. Only after the check does it publish the checked package to npm, using Trusted Publishing with GitHub OIDC. For a stable release, once npm serves the version, the workflow registers the matching `server.json` in the MCP Registry.

## Licenses and engine sources

Bandroom's own code uses the [MIT license](../LICENSE). The package's third-party parts keep their own: see the [third-party notices](../THIRD_PARTY_NOTICES.txt), the [license texts](../LICENSES/) and the [engine's source](../SOURCE-AVAILABILITY.md).

- Studio uses SpessaSynth (Apache-2.0) with fflate (MIT) and stb-vorbis (Apache-2.0). See the [managed engine source and offline verification instructions](../engine/spessasynth_core/README.md) and [vendor notes](../bandroom/studio/static/vendor/README.md) for Bandroom's changes to spessasynth_core 4.4.16.
- Local WAV analysis uses the audio.cpp CPU program and the selected GGUF model. See [third-party notices](../THIRD_PARTY_NOTICES.txt) for their terms.
- The server uses yaml (ISC). For singing it runs OpenUtau (MIT, with its native library worldline under GPL-2.0-or-later) as a process of its own, called by [Bandroom's program](../engine/vocal/).
- Python reads MIDI with mido (MIT) and uses packaging (Apache-2.0 or BSD-2-Clause). npm installs Pyodide (MPL-2.0) and other dependencies with their own licenses.
