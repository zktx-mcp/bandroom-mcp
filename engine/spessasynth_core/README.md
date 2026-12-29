# Rebuild Bandroom’s SpessaSynth Core

The studio and the Node reader load the [same vendored JavaScript](../../bandroom/studio/static/vendor/README.md).
A normal Bandroom install uses those files directly. Use this procedure to verify them or work on the engine.

## Inputs

Run from the repository root with Python 3.11 or newer and an arm64 Node.js on macOS.
The build was checked with Node.js 22.22.0. The pinned tsdown requires
`^22.18.0 || ^24.11.0 || >=26.0.0`. The native Rolldown and Yuku bindings are specific to this platform.

[archives.json](archives.json) lists each npm archive with its registry URL, local filename,
compressed byte count and SHA-256. The `runtime` group supplies the two external imports and
their type declarations. The `build` group supplies TypeScript, tsdown and their build dependencies.

Put the listed files in one directory using their **file** names, including the double hyphen
in scoped filenames. Set `archives` to that directory. To download the pinned set from npm
instead, run this optional step (about 13.1 MB) in the same shell as the build.

```sh
archives=$(mktemp -d) &&
python3 -I - "$archives" <<'PY'
import json
from pathlib import Path
import sys
from urllib.request import urlopen

pins = json.loads(Path("engine/spessasynth_core/archives.json").read_bytes())
for group in pins.values():
    for pin in group.values():
        with urlopen(pin["url"]) as response:
            (Path(sys.argv[1]) / pin["file"]).write_bytes(response.read())
PY
```

## Build and verify offline

```sh
python3 -I engine/spessasynth_core/build.py "$archives"
```

The command checks each archive before unpacking it into a fresh temporary build tree.
It runs the source type check and neutral tsdown build directly, without installing packages
or running npm scripts. The compiler lists its inputs. The command prints the output directory
under `build/` and SHA-256 values for the generated files.

A successful check means the complete set of generated JavaScript files matches the local
[vendored Core](../../bandroom/studio/static/vendor/spessasynth_core/) by relative path and bytes.
Use an unchanged checkout to compare against its commit. A missing, extra or different JavaScript
file fails the check. Neither success nor failure replaces any runtime file. The source map and
type declarations stay with the build output. The [import map](../../bandroom/studio/static/vendor/imports.json)
resolves fflate and stb-vorbis separately, so this comparison does not verify their installed bytes.

## Source and maintenance

The editable source derives from [spessasynth_core 4.4.16 at 961d979e](https://github.com/spessasus/spessasynth_core/tree/961d979e9e70f8dbcaa538f746a1ee6481fa35dc).
Compare this directory’s `src/` with `src/` at that revision using
`diff -ru -x README.md /path/to/upstream/src engine/spessasynth_core/src`.
The directory guides are omitted. The modified files describe Bandroom’s changes to note
ownership, selection, tuning, release and restart, SoundFont and RMIDI handling, the pan and send
functions saved vocals share with the voices, and Vorbis types.

When you move to another upstream version, carry its changes to the pan and the sends into those functions in
[render_voice.ts](src/synthesizer/audio_engine/channel/render_voice.ts), and check everything listed at the top of
[centered_sound.ts](src/synthesizer/audio_engine/channel/centered_sound.ts), a file Bandroom added.

The build uses a private staging package with the external dependencies pinned here.
Installing upstream’s full package would select different dependencies and run unrelated scripts.

Core stays under [Apache-2.0](LICENSE). Preserve the file notices, the generated entry banner and
the OpenMPT BSD notices in [the tracker reader](src/midi/read/tracker/). Upstream credits
spessasus with the effect architecture and identifies the DSP implementations as LLM-written.
See the upstream [GS](https://github.com/spessasus/spessasynth_core/blob/961d979e9e70f8dbcaa538f746a1ee6481fa35dc/src/synthesizer/audio_engine/effects/gs/implementation/dsp/README.md)
and [XG](https://github.com/spessasus/spessasynth_core/blob/961d979e9e70f8dbcaa538f746a1ee6481fa35dc/src/synthesizer/audio_engine/effects/xg/implementation/dsp/README.md) notices.

For an intentional engine change, edit the source here. Inspect the reported differences, then
update the vendored JavaScript set from the new output together with the vendor notice and
[identity test](../../tests/test_authority_engine.py). Rebuild to confirm equality and test studio
playback, performed reads and RMIDI. Keep archives, dependencies, maps and declarations out of Git.
