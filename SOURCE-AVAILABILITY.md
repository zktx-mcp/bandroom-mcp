# Engine source and rebuilding

## Audio analysis

Download the [source of Bandroom’s audio.cpp 0.9.9 build 1](https://github.com/zktx-mcp/bandroom-mcp/releases/download/v0.0.12/bandroom-analysis-0.9.9-1-source.zip) from the same release as its three CPU programs. The source ZIP includes the build script, release inputs, selected upstream code and model specifications, and license texts. See the [third-party notices](https://github.com/zktx-mcp/bandroom-mcp/blob/main/THIRD_PARTY_NOTICES.txt) for the program, runtime libraries and separately downloaded GGUF weights.

To rebuild, start with the [complete unmodified upstream source](https://codeload.github.com/0xShug0/audio.cpp/tar.gz/488cdc6f4b2e16ce01f000c5d93e717e70c0ff76). CMake reads additional files at configure time, including server demo recordings. Those recordings, unrelated models and build-only libraries are omitted from the source ZIP. The release uses the original tarball, with no patches. Verify the sizes and SHA-256 values in `bandroom/engine/analysis.json` before extracting it and [Zig](https://ziglang.org/download/) for your build host.

In a clean folder, put the full source under `source/` and the extracted Zig distribution under `zig/`. Use CMake 3.20 or later, Make and Bash on Linux x64 or macOS arm64. On Linux, append the full path to LLVM’s install name tool as a third argument for Darwin configuration. If needed, extract the verified Ubuntu LLVM package named in the record with `dpkg-deb -x` and use its `usr/lib/llvm-22/bin/llvm-install-name-tool`. Run the included recipe for each of `osx-arm64`, `win-x64` and `linux-x64`, substituting the target in the command below.

```sh
bash engine/analysis/build.sh osx-arm64 0.9.9
```

The resulting file is `<target>/bin/audiocpp_cli` with an additional `.exe` on Windows. The source archive has no Git metadata. The build reports its upstream version and the package records the verified commit. Rebuilds may differ in bytes.

## Singing engine and its libraries

For Bandroom's singing engine, OpenUtau 0.1.576 build 1, download the source here, free of charge and without an account:

<https://github.com/zktx-mcp/bandroom-mcp/releases/download/v0.0.5/bandroom-vocal-0.1.576-1-source.tar.gz>

It is attached to the [GitHub release that holds the engine itself](https://github.com/zktx-mcp/bandroom-mcp/releases/tag/v0.0.5), one archive for each system: `bandroom-vocal-0.1.576-1-<system>.zip`. bandroom-mcp downloads the engine from there, and later versions of the package that name the same engine use the same archives and the same source.

## Which terms apply

Bandroom's own code is under the MIT License (`LICENSE`). That license does not cover everything in the npm package and the engine. The parts below, and the others in `THIRD_PARTY_NOTICES.txt`, keep their own terms. Each singing engine archive brings this file, the notices and the license texts in `notices/`.

| Part of the engine | Terms | Text in `LICENSES/` |
|---|---|---|
| OpenUtau's native library worldline (`libworldline.dylib`, `worldline.dll`, `libworldline.so`) | GPL-2.0-or-later as a whole, because it is compiled with spline | `worldline.txt`, `spline.txt` (GPL version 2), `GPL-3.0.txt` |
| Three files compiled into `OpenUtau.Core.dll` that are partly based on the VOICEVOX engine: `VoicevoxConfig.cs`, `VoicevoxUtils.cs` and `VoicevoxRenderer.cs` in `openutau/OpenUtau.Core/Voicevox/` of the download | LGPL version 3 | `VOICEVOX-LGPL.txt`, `GPL-3.0.txt` |
| The .NET library of NetMQ 4.0.1.13 | LGPL version 3 with NetMQ's linking exception | `NetMQ.txt`, `GPL-3.0.txt` |
| The .NET library of AsyncIO 0.1.69 | MPL-2.0 | `AsyncIO.txt` |
| The .NET library of NaCl.Net 0.1.13 | MPL-2.0 | `NaCl.Net.txt` |
| The .NET library of UTF.Unknown 2.5.1 | MPL 1.1, one of the licenses it offers | `UTF.Unknown.txt` |

Each source file keeps the notices it carries. The same GitHub release holds the engine and this source, which version 3 of the GPL allows in section 6(d). `LICENSES/worldline.txt` says what that means for worldline, which stays under GPL-2.0-or-later.

## What the download holds

| Folder | Source |
|---|---|
| `bandroom-mcp/` | Bandroom at the release the engine is from, with its caller of OpenUtau in `engine/vocal/`, the build's lock files and the texts in `LICENSES/`. The texts that NuGet packages bring themselves are in `licenses/` in each engine's archive, where `engine/vocal/build.mjs` puts them |
| `openutau/` | OpenUtau 0.1.576, commit `bc194b6fe4897427a73066390b286e11205fd10f`: the two projects the engine is built with, and worldline's source, patches and build files in `cpp/` |
| `csharp-pinyin/` | csharp-pinyin, commit `217de636b0223bb4c60b7f0b9d107d288303fed5` |
| `native/` | What worldline is compiled from besides OpenUtau's own source: spline, WORLD, libpyin, libgvps, libnpy, miniaudio and xxHash, before OpenUtau's patches. `xxhash-patches/` holds the Bazel Central Registry's build files for xxHash |
| `libraries/` | NetMQ, AsyncIO, NaCl.Net and UTF.Unknown |

Some files of the originals are left out. No build of the engine uses them: OpenUtau's models, pronunciation packs, and the word lists at the end of its methods' tables, csharp-pinyin's dictionaries, and in the archives of `native/` and `libraries/` the folders named `test` or `tests` and any `.wav`, `.exe` and `.dll` file. A library's solution file can still name a test project that is left out, so build the library's own project. `scripts/source-companion.mjs` in `bandroom-mcp/` gives the address and SHA-256 of every archive.

AsyncIO 0.1.69 is held at commit `0b0cf4c65b049b2e483b172e530f4db970db25e4`, which the debugging symbols in its package name as its source. The files at that commit still give the version 0.1.42.0, and the library in the package is 0.1.69.0.

## Build worldline

The libraries in the three engines are the ones OpenUtau keeps in `runtimes/` at the commit above. Bandroom copies them unchanged. A build of your own has the same source, but it is not promised to match them byte for byte.

You need [Bazelisk](https://github.com/bazelbuild/bazelisk) and a C++ compiler: Xcode's command-line tools on macOS, Visual Studio's on Windows or GCC on Linux. `openutau/cpp/.bazelversion` names the Bazel that Bazelisk takes. In `openutau/cpp`, run:

```sh
bazelisk build //worldline -c opt
```

This fetches the sources in `native/` from their public addresses, held to the hashes in `WORKSPACE.bazel`, and applies the patches in `third_party/`. OpenUtau's `build_mac.sh`, `build_linux.sh` and `build_win.bat` hold the options for each processor.

To build from the copies in `native/`, or from changes you make to them, prepare them once from the top of the download, in a shell on macOS or Linux:

```sh
TOP="$PWD"
for part in libgvps libnpy libpyin miniaudio spline world; do
  cp "openutau/cpp/third_party/$part.BUILD" "native/$part/BUILD.bazel"
  touch "native/$part/WORKSPACE"
done
for part in libpyin spline world; do
  patch -d "native/$part" -p1 < "openutau/cpp/third_party/$part.patch"
done
for file in add_build_file module_dot_bazel; do
  patch -d native/xxhash -p0 < "native/xxhash-patches/$file.patch"
done
touch native/xxhash/WORKSPACE
```

Then build with them:

```sh
cd openutau/cpp
bazelisk build //worldline -c opt \
  --override_repository=libgvps="$TOP/native/libgvps" \
  --override_repository=libnpy="$TOP/native/libnpy" \
  --override_repository=libpyin="$TOP/native/libpyin" \
  --override_repository=miniaudio="$TOP/native/miniaudio" \
  --override_repository=spline="$TOP/native/spline" \
  --override_repository=world="$TOP/native/world" \
  --override_module=xxhash="$TOP/native/xxhash"
```

Bazel also fetches Abseil and GoogleTest, at the versions `MODULE.bazel` names. Only OpenUtau's tests and a debugging program use them. The library is written to `bazel-bin/worldline/`.

## Use a library you changed

Worldline, NetMQ, AsyncIO, NaCl.Net and UTF.Unknown are each a file of their own in the engine's folder. An installed Bandroom keeps it in your user cache folder, as `bandroom-mcp/bandroom-vocal-0.1.576-1-<system>-<start of the archive's SHA-256>/`: in `~/Library/Caches` on a Mac, `%LOCALAPPDATA%` on Windows, and `$XDG_CACHE_HOME` or `~/.cache` on Linux. A source checkout has it in `engine/vocal/dist/<system>/`. Close Bandroom, keep a copy of the original file and put yours in its place under the same name. Bandroom checks the archive it downloads, not the files unpacked from it, so it runs with your library and does not put the original back.

Build a .NET library, NetMQ for example, from its folder in `libraries/` with the .NET SDK. It has to keep the assembly name and version and the interface that OpenUtau was compiled with. For AsyncIO, first change 0.1.42.0 to 0.1.69.0 in the project file and in `Properties/AssemblyInfo.cs` of its `Source/AsyncIO/`. If you change the name, the version or the interface, build the engine again with your library. A library you build is not promised to match the one in the engine byte for byte.

The parts based on the VOICEVOX engine are not a file of their own. They are inside `OpenUtau.Core.dll`. Change them in `openutau/OpenUtau.Core/Voicevox/` and build the whole engine as below, then use its `OpenUtau.Core.dll` in the same way.

Nothing in Bandroom's terms forbids changing these libraries and parts for your own use, or reverse engineering to debug such changes.

## Build the whole engine

`bandroom-mcp/docs/development.md` describes the release build from Git checkouts. To rebuild from this source archive on Ubuntu x64 or a Mac with Apple silicon, use the SDK in `bandroom-mcp/engine/vocal/global.json`. Copy each target's worldline library from the engine's archive or your own build to the path below, creating the directories first.

| Target | Path within the extracted source |
|---|---|
| `linux-x64` | `openutau/runtimes/linux-x64/native/libworldline.so` |
| `osx-arm64` | `openutau/runtimes/osx/native/libworldline.dylib` |
| `win-x64` | `openutau/runtimes/win-x64/native/worldline.dll` |

Build for the host first. Run the following commands from the top of the extracted source, using `host=osx-arm64` on Mac.

```sh
host=linux-x64
TOP="$PWD"
cd bandroom-mcp/engine/vocal
target="$host"
dotnet publish Bandroom.Vocal.csproj --configuration Release --output "dist/$target" \
  -p:System="$target" -p:OpenUtauSource="$TOP/openutau" -p:PinyinSource="$TOP/csharp-pinyin" \
  -p:MethodTables="$TOP/openutau/OpenUtau.Plugin.Builtin/Data/Resources.resx" \
  -p:CustomAfterMicrosoftCommonTargets="$PWD/OpenUtau.Core.targets" \
  -p:DebugType=none -p:RestoreLockedMode=true
home_dir="$(mktemp -d "$TOP/home.XXXXXX")"
env -i HOME="$home_dir" TMPDIR="$home_dir" TEMP="$home_dir" TMP="$home_dir" DOTNET_EnableDiagnostics=0 \
  "dist/$host/Bandroom.Vocal" about "$home_dir" > "$home_dir/about.json"
node --input-type=module --eval '
import { readFileSync, writeFileSync } from "node:fs";
import { BUILD } from "./release.mjs";
const [from, to] = process.argv.slice(1);
writeFileSync(to, `${JSON.stringify({ build: BUILD, ...JSON.parse(readFileSync(from, "utf8")) })}\n`);
' "$home_dir/about.json" "dist/$host/engine.json"
```

The last command adds which build it is, by its name in `release.json`, and needs Node.js as Bandroom does.

For each other target, set `target` to its name in the table and repeat only the `dotnet publish` command in the same shell. Compare `OpenUtau.Core.dll`, `OpenUtau.Plugin.Builtin.dll` and `Pinyin.dll` in `dist/$target/` with their counterparts in `dist/$host/`. Only if all three match byte for byte, copy `dist/$host/engine.json` into `dist/$target/`.

The .NET packages come from nuget.org at the versions in `packages.<system>.lock.json`. Each engine's archive lists its dependencies in `licenses/packages.json`.
