// Packs the source that goes with a new singing engine: what SOURCE-AVAILABILITY.md says its libraries under the GPL,
// LGPL and MPL are owed, and all that is needed to build the engine again. publish.yml attaches it to the GitHub release
// with the engine's archives, before the package goes to npm. An engine released before keeps the source it was released
// with (engine/vocal/release.json pins it), and nothing is packed:
//
//   node scripts/source-companion.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of archives>]
//
// The checkouts are the ones engine/vocal/build.mjs takes, and Bandroom's own files are the ones Git tracks here. With a
// folder, the archives below are read from it by their names there and nothing is downloaded. Either way each is held to
// its SHA-256. The result is build/bandroom-vocal-<engine>-source.tar.gz. It takes git, tar and unzip; nothing is built.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { PINNED, SOURCE } from "../engine/vocal/release.mjs";
import { OPENUTAU, PINYIN, checkout, tracked, withoutWords } from "../engine/vocal/sources.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const [openutau, pinyin, given] = process.argv.slice(2);
if (PINNED) {
  console.log(`source companion: the engine keeps the source it was released with, ${SOURCE.url}`);
  process.exit();
}
if (!openutau || !pinyin) throw new Error("Usage: node scripts/source-companion.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of archives>]");

// Where each archive goes: its name in a given folder, its address and its SHA-256. Those in native/ are what
// OpenUtau's cpp/WORKSPACE.bazel and MODULE.bazel build its library worldline of. The packages of the ones in libraries/
// are in engine/vocal/packages.<system>.lock.json.
const github = (path) => `https://github.com/${path}`;
const ARCHIVES = {
  "native/libgvps": ["libgvps.zip", github("Sleepwalking/libgvps/archive/2f1b4106d72f8f8138dc447bf0123820c0772cbd.zip"), "eacc4ae7b1b2ba412be8a659120f77ee37de8d03e5ab6cf9990e099cb5351f7c"],
  "native/libnpy": ["libnpy.zip", github("llohse/libnpy/archive/refs/tags/v1.0.1.zip"), "3c9864c1bf7af08c88f2056478a2c6d2539674673bab9f9b4a0042a84a857f19"],
  "native/libpyin": ["libpyin.zip", github("Sleepwalking/libpyin/archive/b38135390b335c3e8cea6ef35cf5093789b36dac.zip"), "0510a68a09ceaa2282022a1d2e84e9d37d73e93e0e74d8d28956a2d370f6520a"],
  "native/spline": ["spline.zip", github("ttk592/spline/archive/5894beaf91e9adbfdbe5c6c9a1c60770e380e8e8.zip"), "0d42b77d0f398c9ad2b7290587b625c49c39a2337f6cfa88b6a7930207d91a33"],
  "native/world": ["world.zip", github("mmorise/World/archive/f8dd5fb289db6a7f7f704497752bf32b258f9151.zip"), "2054f12a8961ed391b089c401c390f983f7ef7e31f63eabcb15a135563001c95"],
  "native/miniaudio": ["miniaudio.zip", github("mackron/miniaudio/archive/refs/tags/0.11.21.zip"), "cbde908871e2619115fd216c74235265348060fe7d340f980cd14342e88d7f72"],
  "native/xxhash": ["xxHash.tar.gz", github("Cyan4973/xxHash/archive/refs/tags/v0.8.2.tar.gz"), "baee0c6afd4f03165de7a4e67988d16f0f2b257b51d0e3cb91909302a26a79c4"],
  "libraries/AsyncIO": ["AsyncIO.zip", github("somdoron/AsyncIO/archive/0b0cf4c65b049b2e483b172e530f4db970db25e4.zip"), "9ebb865fb7e9f332f44d479bfa3aa3ac35c7da363c788b99bf9fa94ac16c98e2"],
  "libraries/NaCl.Net": ["NaCl.Net.zip", github("somdoron/NaCl.net/archive/aee0c42faf09e7c4f4eea66a395aa77b2c30ce6d.zip"), "be1110d80422b64aa2136008acab25b1009bd1eec083d155ed2181b573d47187"],
  "libraries/NetMQ": ["NetMQ.zip", github("zeromq/netmq/archive/41a940c5893413ecda04f30af771deb4accaf251.zip"), "289d421272dceceb047c4e030fef9282c6db3dde8da1b579e30fac72a4906f64"],
  "libraries/UTF.Unknown": ["UTF.Unknown.zip", github("CharsetDetector/UTF-unknown/archive/0c87445567d750f685c739f92360ab43c129fe50.zip"), "7bc9e2e6c215c582910cdf0b5832f6bf5798ce526d19dea360f4ff3f6849541f"],
};
// The Bazel Central Registry's own files for xxHash 0.8.2, by which MODULE.bazel builds it.
const registry = "https://raw.githubusercontent.com/bazelbuild/bazel-central-registry/main/modules/xxhash/0.8.2/patches";
const PATCHES = {
  "add_build_file.patch": "5900dd52961ab3749b7b3ab3d1d27990c76bfdcef6f648be40b66fe22c043a3f",
  "module_dot_bazel.patch": "64b550b340816bbfdf5460f1d3cd381e0ece46c59df761b4ea6db3d4de4f78c8",
};

const source = checkout("OpenUtau", openutau, OPENUTAU);
const characters = checkout("csharp-pinyin", pinyin, PINYIN);
const wanted = [...readFileSync(join(source, "cpp", "WORKSPACE.bazel"), "utf8").matchAll(/urls = \["([^"]+)"\]/g)].map(([, url]) => url);
const lacking = wanted.filter((url) => !Object.values(ARCHIVES).some(([, address]) => address === url));
if (!wanted.length || lacking.length) throw new Error(`OpenUtau's cpp/WORKSPACE.bazel builds worldline of sources that are not packed here: ${lacking.join(", ")}`);

const scratch = mkdtempSync(join(tmpdir(), "bandroom-source-"));
try {
  const top = join(scratch, SOURCE.folder);
  const put = (to, bytes) => {
    mkdirSync(dirname(join(top, to)), { recursive: true });
    writeFileSync(join(top, to), bytes);
  };
  const copy = (from, files, to) => {
    for (const file of files) {
      mkdirSync(dirname(join(top, to, file)), { recursive: true });
      copyFileSync(join(from, file), join(top, to, file));
    }
  };

  copy(ROOT, tracked(ROOT), "bandroom-mcp");
  copy(ROOT, ["SOURCE-AVAILABILITY.md"], ".");
  // What the engine is built of, without what its build leaves out (OpenUtau.Core.targets, build.mjs): the models, the
  // pronunciation packs, the dictionaries and the words of the methods' tables.
  const engine = tracked(source).filter((file) => /^(cpp|OpenUtau\.Core|OpenUtau\.Plugin\.Builtin)\/|^LICENSE\.txt$/.test(file) && !/\.(onnx|zip|csv)$/i.test(file));
  copy(source, engine, "openutau");
  for (const file of engine.filter((one) => /^OpenUtau\.Plugin\.Builtin\/.*\.yaml$/.test(one))) {
    put(join("openutau", file), withoutWords(readFileSync(join(source, file), "utf8")));
  }
  copy(characters, tracked(characters).filter((file) => !file.includes("/") || /^Pinyin\/(?!dict\/)/.test(file)), "csharp-pinyin");

  for (const [to, [file, url, sha256]] of Object.entries(ARCHIVES)) {
    const [packed, opened] = [join(scratch, file), join(scratch, "opened")];
    writeFileSync(packed, await fetched(file, url, sha256));
    mkdirSync(opened);
    execFileSync(...(file.endsWith(".zip") ? ["unzip", ["-q", packed, "-d", opened]] : ["tar", ["-xf", packed, "-C", opened]]), { stdio: ["ignore", "ignore", "inherit"] });
    const [folder, ...more] = readdirSync(opened);
    if (!folder || more.length) throw new Error(`${file} is not one folder of source`);
    // Its own tests, whose data can be under terms of its own, and any recording or compiled program elsewhere: no build
    // of a library reads them.
    for (const one of readdirSync(join(opened, folder), { recursive: true })) {
      if (/(^|\/)tests?(\/|$)|\.(wav|exe|dll)$/i.test(one)) rmSync(join(opened, folder, one), { recursive: true, force: true });
    }
    mkdirSync(dirname(join(top, to)), { recursive: true });
    renameSync(join(opened, folder), join(top, to));
    rmSync(opened, { recursive: true });
  }
  for (const [file, sha256] of Object.entries(PATCHES)) put(join("native", "xxhash-patches", file), await fetched(file, `${registry}/${file}`, sha256));

  const asset = join("build", SOURCE.file);
  mkdirSync(join(ROOT, "build"), { recursive: true });
  // COPYFILE_DISABLE: a Mac's tar would add its own files of the attributes it keeps.
  execFileSync("tar", ["-czf", join(ROOT, asset), "-C", scratch, basename(top)], { env: { ...process.env, COPYFILE_DISABLE: "1" }, stdio: "inherit" });
  console.log(`source companion: ${asset}, ${statSync(join(ROOT, asset)).size} bytes, SHA-256 ${hash(readFileSync(join(ROOT, asset)))}`);
} finally {
  rmSync(scratch, { recursive: true, force: true });
}

function hash(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

/** A file from the given folder, or else from its address, as it was when its hash was written here. */
async function fetched(file, url, sha256) {
  let bytes;
  if (given) {
    bytes = readFileSync(join(resolve(given), file));
  } else {
    const answer = await fetch(url);
    if (!answer.ok) throw new Error(`${url}: ${answer.status} ${answer.statusText}`);
    bytes = Buffer.from(await answer.arrayBuffer());
  }
  if (hash(bytes) !== sha256) throw new Error(`${given ? join(given, file) : url} is not the file with SHA-256 ${sha256}`);
  return bytes;
}
