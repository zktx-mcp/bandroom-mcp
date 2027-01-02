// Build new CPU programs from the pinned upstream source or take the published component
// unchanged. An offline input folder contains the same files under their URL basenames.
import { strict as assert } from "node:assert";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { analysisProgram, unpack } from "../dist/engine.mjs";
import { asset, pin } from "../engine/vocal/release.mjs";
import { RELEASED } from "../engine/vocal/system.mjs";
import { had, packZip } from "./archive.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const out = join(root, "build");
const config = "bandroom/engine/analysis.json";
const recipe = "engine/analysis/build.sh";
const read = file => readFileSync(join(root, file));
const { version, revision, release, commit, upstream, llvm, zig, weights, published } = JSON.parse(read(config));
const name = `bandroom-analysis-${version}-${revision}`;
const source = asset(`${name}-source.zip`, release);
const shared = ["audio.cpp", "audio-components", "audio-runtime", "dettato"];
const platforms = { "linux-x64": ["audio-linux"], "win-x64": ["audio-windows"], "osx-arm64": [] };
const texts = names => Object.fromEntries(names.map(key => {
  const file = `LICENSES/${key}.txt`;
  const text = read(file);
  assert(text.length && read("THIRD_PARTY_NOTICES.txt").includes(file), `Missing notice for ${file}`);
  return [file, text];
}));
const inputs = createHash("sha256").update(JSON.stringify({ version, revision, commit, upstream, llvm, zig }))
  .update(read(recipe)).digest("hex");

function components() {
  assert.deepEqual(Object.keys(weights).sort(), ["separation", "transcription"]);
  return [
    ...RELEASED.map(system => ({
      system, file: analysisProgram(system), asset: asset(`${name}-${system}.zip`, release),
      pinned: published?.archives[system], notices: texts([...shared, ...platforms[system]]),
    })),
    ...Object.entries(weights).map(([task, model]) => ({
      task, file: basename(model.path), asset: asset(`bandroom-analysis-${basename(model.path)}.zip`, model.release),
      pinned: model.archive, notices: texts(task === "separation" ? ["demucs"] : ["dettato", "audio.cpp"]),
    })),
  ];
}

// Only source files in the selected CLI build, plus the original build description and embedded specs.
// CMake also reads unrelated server demo recordings at configure time. They stay in the upstream tarball.
function companion(work) {
  const files = { [recipe]: read(recipe), [config]: read(config), "LICENSE": read("LICENSE"),
    "SOURCE-AVAILABILITY.md": read("SOURCE-AVAILABILITY.md"), ...texts([...shared, ...Object.values(platforms).flat()]) };
  const tree = join(work, "source");
  const sources = new Set(["LICENSE", "CMakeLists.txt", "app/common/build_info_config.h.in", "app/server/server_frontends.cmake",
    "src/community_models/dettato/THIRD_PARTY_NOTICES.md", "external/ggml/LICENSE", "external/cJSON/LICENSE",
    "external/libyaml/License", "external/utf8proc/LICENSE.md"]);
  for (const file of readdirSync(join(tree, "model_specs"))) if (file.endsWith(".json")) sources.add(`model_specs/${file}`);
  for (const target of RELEASED) {
    const dir = join(work, target);
    for (const dep of readdirSync(dir, { recursive: true })) {
      if (!/\.o(?:bj)?\.d$/.test(dep)) continue;
      for (const line of readFileSync(join(dir, dep), "utf8").split("\n")) {
        const path = line.trim().replace(/ \\$/, "").replaceAll("\\ ", " ");
        if (!path.startsWith(tree + "/")) continue;
        const file = relative(tree, path);
        // These archive members and tools are built but absent from the CLI link.
        if (/^(external\/(sentencepiece|llama_tokenizer)\/|src\/framework\/(text\/(TN|pronunciation|transliteration|chinese_variant)|audio\/kaldi_fbank))/.test(file)) continue;
        if (/\.(cpp|cc|c|h|hpp|inc)$/.test(file)) sources.add(file);
      }
    }
  }
  for (const file of [...sources].sort()) files[`audio.cpp/${file}`] = readFileSync(join(tree, file));
  packZip(join(out, source.file), files);
}

async function build(work, local) {
  const host = { "linux-x64": "x86_64-linux", "darwin-arm64": "aarch64-macos" }[`${process.platform}-${process.arch}`];
  assert(host, "Build on Linux x64 or macOS arm64");
  // The pinned upstream CMakeLists sets the minimum. Record the generator actually used.
  execFileSync("cmake", ["--version"], { stdio: "inherit" });
  const untar = async (dir, info) => {
    const input = await had(info, work, local);
    mkdirSync(join(work, dir));
    execFileSync("tar", ["-xf", input, "--strip-components", "1", "-C", dir], { cwd: work });
  };
  await untar("source", { ...upstream, url: `https://codeload.github.com/0xShug0/audio.cpp/tar.gz/${commit}` });
  await untar("zig", { ...zig[host], url: `https://ziglang.org/download/${zig.version}/zig-${host}-${zig.version}.tar.xz` });
  // CMake requires an install name tool to configure Darwin even for this single executable.
  // On the Ubuntu runner prefer its existing LLVM, otherwise extract the pinned package locally.
  let installNameTool = "";
  if (process.platform === "linux") {
    installNameTool = execFileSync("bash", ["-c", `
      for tool in /usr/bin/llvm-install-name-tool /usr/lib/llvm-*/bin/llvm-install-name-tool; do
        if [[ -x "$tool" ]]; then echo "$tool"; break; fi
      done`], { encoding: "utf8" }).trim();
    if (!installNameTool) {
      execFileSync("dpkg-deb", ["-x", await had(llvm, work, local), "llvm"], { cwd: work });
      installNameTool = join(work, "llvm/usr/lib/llvm-22/bin/llvm-install-name-tool");
    }
    execFileSync(installNameTool, ["--version"], { stdio: "inherit" });
  }
  for (const target of RELEASED) {
    execFileSync("bash", [join(root, recipe), target, version, installNameTool], { cwd: work, stdio: "inherit" });
    const registry = readFileSync(join(work, target, "generated/model_registry_loaders.inc"), "utf8");
    for (const family of ["dettato", "htdemucs"]) assert(registry.includes(`make_${family}_loader()`), `Missing ${family}`);
  }
  companion(work);
}

async function prepare(work, local) {
  mkdirSync(out, { recursive: true });
  if (published) {
    assert.deepEqual(Object.keys(published.archives).sort(), [...RELEASED].sort());
    assert.equal(published.source.url, source.url);
    assert.equal(published.inputs, inputs, "A changed audio.cpp build needs a new revision");
    await had(published.source, out, local);
  } else {
    await build(work, local);
  }
  const pins = { inputs, archives: {}, source: pin(join(out, source.file), source), weights: {} };
  for (const item of components()) {
    const { system, task, asset, file, pinned, notices } = item;
    const archive = join(out, asset.file);
    if (pinned) {
      assert.equal(pinned.url, asset.url);
      await had(pinned, out, local);
    } else {
      const model = weights[task];
      const path = system ? join(work, system, "bin", file) : await had({
        ...model, url: `https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/${model.commit}/${model.path}`,
      }, work, local);
      const bytes = readFileSync(path);
      if (system) assert(!bytes.includes(work) && !bytes.includes(root), `Build paths in ${system}`);
      packZip(archive, { [file]: bytes, ...notices }, system ? file : undefined);
    }
    (system ? pins.archives : pins.weights)[system ?? task] = pin(archive, asset);
  }
  writeFileSync(join(out, "analysis.json"), JSON.stringify(pins));
}

function checkProgram(bytes, target) {
  if (target === "osx-arm64") {
    assert.equal(bytes.readUInt32LE(), 0xfeedfacf);
    assert.equal(bytes.readUInt32LE(4), 0x100000c);
    const libraries = [];
    let signed = false;
    for (let i = 0, at = 32; i < bytes.readUInt32LE(16); i++, at += bytes.readUInt32LE(at + 4)) {
      const kind = bytes.readUInt32LE(at);
      if (kind === 29) signed = true;
      if (kind === 12) {
        const start = at + bytes.readUInt32LE(at + 8);
        libraries.push(bytes.toString("ascii", start, bytes.indexOf(0, start)));
      }
    }
    assert(signed, "Missing Mac code signature");
    assert.deepEqual(libraries, ["/usr/lib/libSystem.B.dylib"]);
  } else if (target === "linux-x64") {
    assert.equal(bytes.readUInt32BE(), 0x7f454c46);
    assert.equal(bytes.readUInt16LE(18), 62);
    const start = Number(bytes.readBigUInt64LE(32));
    for (let i = 0; i < bytes.readUInt16LE(56); i++) {
      const type = bytes.readUInt32LE(start + bytes.readUInt16LE(54) * i);
      assert(type !== 2 && type !== 3, "Expected static Linux program");
    }
  } else {
    const pe = bytes.readUInt32LE(60);
    assert.equal(bytes.readUInt32LE(pe), 0x4550);
    assert.equal(bytes.readUInt16LE(pe + 4), 0x8664);
    assert(!/(?:msvcp|vcruntime|vcomp|ggml)[\w.-]*\.dll/i.test(bytes.toString("latin1")), "Unexpected Windows runtime dependency");
  }
  for (const tag of ["dettato.window_hop_sec", "htdemucs", version]) assert(bytes.includes(tag), `Missing ${tag} in ${target}`);
}

// Inspect new and reused distributions through the same unpacker as the installed host.
export async function checkAnalysis(tag) {
  const pins = JSON.parse(readFileSync(join(out, "analysis.json"), "utf8"));
  assert.equal(pins.inputs, inputs, "Run scripts/analysis-archives.mjs after changing the native build");
  if (published) {
    assert.equal(published.inputs, inputs);
    assert.deepEqual(Object.keys(published.archives).sort(), [...RELEASED].sort());
  }
  assert.deepEqual(Object.keys(pins.archives).sort(), [...RELEASED].sort());
  assert.deepEqual(Object.keys(pins.weights).sort(), Object.keys(weights).sort());
  const verify = (asset, found, previous) => {
    if (tag) assert.equal(asset.url.includes(`/download/${tag}/`), !previous, `Unexpected release of origin: ${asset.file}`);
    assert.deepEqual(found, pin(join(out, asset.file), asset));
    if (previous) assert.deepEqual(found, previous);
  };
  verify(source, pins.source, published?.source);
  assert(read("SOURCE-AVAILABILITY.md").includes(source.url), "Missing source address for audio.cpp");
  const opened = mkdtempSync(join(tmpdir(), "bandroom-analysis-"));
  try {
    await unpack(join(out, source.file), join(opened, "source"), "");
    for (const file of [recipe, "audio.cpp/src/models/demucs/session.cpp", "audio.cpp/src/community_models/dettato/session.cpp",
      "audio.cpp/src/framework/runtime/registry.cpp", "audio.cpp/external/ggml/src/ggml.c"]) {
      const bytes = readFileSync(join(opened, "source", file));
      assert(bytes.length && (file !== recipe || bytes.equals(read(recipe))), `Wrong source: ${file}`);
    }
    for (const { system, task, file, asset, pinned, notices } of components()) {
      const folder = join(opened, system ?? task);
      const archive = (system ? pins.archives : pins.weights)[system ?? task];
      const { file_sha256, ...previous } = pinned ?? {};
      verify(asset, archive, pinned && previous);
      await unpack(join(out, asset.file), folder, system ? file : "");
      assert.deepEqual(readdirSync(folder, { recursive: true, withFileTypes: true }).filter(d => d.isFile())
        .map(d => relative(folder, join(d.parentPath, d.name))).sort(), [file, ...Object.keys(notices)].sort());
      for (const [path, expected] of Object.entries(notices)) assert(readFileSync(join(folder, path)).equals(expected), path);
      archive.file_sha256 = pin(join(folder, file), asset).sha256;
      if (pinned) assert.equal(archive.file_sha256, file_sha256);
      if (system) checkProgram(readFileSync(join(folder, file)), system);
      else assert.equal(archive.file_sha256, weights[task].sha256);
      console.log(`analysis archive: ${asset.file}, ${archive.size} bytes, SHA-256 ${archive.sha256}`);
    }
  } finally {
    rmSync(opened, { recursive: true, force: true });
  }
  return pins;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  // Bash and CMake use the physical working directory in source dependencies and debug paths.
  const work = realpathSync(mkdtempSync(join(tmpdir(), "bandroom-build-")));
  try {
    await prepare(work, process.argv[2] && resolve(process.argv[2]));
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
}
