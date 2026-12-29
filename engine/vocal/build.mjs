// Builds the singing engine Bandroom sings with for every system a release is for (RELEASED in system.mjs), each into
// dist/<system>/, from this folder's caller and unmodified Git checkouts of OpenUtau 0.1.576 and of csharp-pinyin, the
// library its Chinese methods read characters with. A source checkout sings with what is built there; a release packs it
// (scripts/engine-archives.mjs). Never run by an install:
//
//   node engine/vocal/build.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of NuGet packages>]
//
// With a package folder, packages are restored from it alone. DOTNET names the .NET SDK's command when it is not
// `dotnet`; global.json names the SDK. packages.<system>.lock.json holds the packages of a system: a build is held to it
// once it is there, and writes it when it is not.
//
// Only the build host's engine runs. Its "about" output, with which build it is (`build`, release.mjs), is engine.json,
// and applies to another target only when the OpenUtau and Pinyin assemblies match byte for byte.
//
// Beside each engine go licenses/, the terms each package brings, with packages.json naming the packages, what was found
// for each, and whether a lock file held them. The release check (scripts/release-check.mjs) reads all of it.
import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { BUILD } from "./release.mjs";
import { OPENUTAU, PINYIN, checkout, withoutWords } from "./sources.mjs";
import { PROGRAM, RELEASED, SYSTEM } from "./system.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const [openutau, pinyin, packages] = process.argv.slice(2);
if (!openutau || !pinyin) throw new Error("Usage: node engine/vocal/build.mjs <OpenUtau checkout> <csharp-pinyin checkout> [<folder of NuGet packages>]");
if (SYSTEM !== "linux-x64" && SYSTEM !== "osx-arm64") {
  throw new Error(`Build the singing engine on linux-x64 or osx-arm64. This host is ${SYSTEM}.`);
}

const source = checkout("OpenUtau", openutau, OPENUTAU);
const characters = checkout("csharp-pinyin", pinyin, PINYIN);

const scratch = realpathSync(mkdtempSync(join(tmpdir(), "bandroom-vocal-")));
try {
  const tables = methodTables(join(scratch, "tables"));
  publish(SYSTEM, tables);
  // OpenUtau writes where it starts from: it is given an empty folder.
  const home = join(scratch, "home");
  mkdirSync(home);
  const told = execFileSync(join(folder(SYSTEM), PROGRAM), ["about", home], {
    env: { HOME: home, TMPDIR: home, TEMP: home, TMP: home, DOTNET_EnableDiagnostics: "0" }, encoding: "utf8",
  });
  const about = `${JSON.stringify({ build: BUILD, ...JSON.parse(told) })}\n`;
  writeFileSync(join(folder(SYSTEM), "engine.json"), about);
  for (const system of RELEASED.filter((one) => one !== SYSTEM)) {
    publish(system, tables);
    for (const file of ["OpenUtau.Core.dll", "OpenUtau.Plugin.Builtin.dll", "Pinyin.dll"]) {
      if (!readFileSync(join(folder(system), file)).equals(readFileSync(join(folder(SYSTEM), file)))) {
        throw new Error(`${file} for ${system} is not the one the engine spoke of itself with`);
      }
    }
    writeFileSync(join(folder(system), "engine.json"), about);
  }
} finally {
  rmSync(scratch, { recursive: true, force: true });
}

function folder(system) {
  return join(here, "dist", system);
}

function publish(system, tables) {
  const out = folder(system);
  const locked = existsSync(join(here, `packages.${system}.lock.json`));
  rmSync(out, { recursive: true, force: true });
  // cwd: where the SDK's command looks for global.json. DebugType: OpenUtau's projects embed their symbols, which name the
  // folders of the computer they were built on.
  execFileSync(process.env.DOTNET ?? "dotnet", [
    "publish", join(here, "Bandroom.Vocal.csproj"), "--configuration", "Release", "--output", out,
    `-p:OpenUtauSource=${source}`, `-p:PinyinSource=${characters}`, `-p:System=${system}`, `-p:MethodTables=${tables}`,
    `-p:CustomAfterMicrosoftCommonTargets=${join(here, "OpenUtau.Core.targets")}`, "-p:DebugType=none",
    ...(locked ? ["-p:RestoreLockedMode=true"] : []),
    ...(packages ? ["--source", resolve(packages)] : []),
  ], { cwd: here, stdio: "inherit" });
  licenses(out, locked);
}

// A copy of the resource file of OpenUtau's methods and of the tables it names, without their words.
function methodTables(to) {
  const resources = join(source, "OpenUtau.Plugin.Builtin", "Data", "Resources.resx");
  const copy = join(to, "Data", "Resources.resx");
  const text = readFileSync(resources, "utf8");
  for (const [, name] of text.matchAll(/<value>([^;<]+);System\.Byte\[\]/g)) {
    const path = name.replaceAll("\\", "/");
    mkdirSync(dirname(join(dirname(copy), path)), { recursive: true });
    writeFileSync(join(dirname(copy), path), withoutWords(readFileSync(join(dirname(resources), path), "utf8")));
  }
  mkdirSync(dirname(copy), { recursive: true });
  writeFileSync(copy, text);
  return copy;
}

// The packages this build was restored with, .NET itself among them, and csharp-pinyin, compiled from its source, with
// the terms each one brings in its own files.
function licenses(out, locked) {
  const assets = JSON.parse(readFileSync(join(here, "obj", "project.assets.json"), "utf8"));
  const folders = Object.keys(assets.packageFolders);
  const restored = Object.entries(assets.libraries).filter(([, library]) => library.type === "package")
    .map(([name, library]) => [...name.split("/"), library.path]);
  for (const { downloadDependencies = [] } of Object.values(assets.project.frameworks)) {
    for (const { name, version } of downloadDependencies.filter((one) => one.name.startsWith("Microsoft.NETCore.App.Runtime."))) {
      const number = version.match(/[^[\](), ]+/)[0];
      restored.push([name, number, `${name}/${number}`.toLowerCase()]);
    }
  }
  const terms = (name, version, from, files) => {
    const texts = files.filter((file) => /licen[cs]e|notice|copying/i.test(basename(file)) && /(^|\.)(txt|md|rtf|html)$|^[^.]+$/i.test(basename(file)));
    for (const file of texts) cpSync(join(from, file), join(out, "licenses", `${name}.${version}`, file), { recursive: true });
    return texts.map((file) => file.replaceAll("\\", "/"));
  };
  const found = restored.map(([name, version, path]) => {
    const from = folders.map((one) => join(one, path)).find((one) => existsSync(one));
    // A pack that came with the SDK is not among the restored ones.
    if (!from) return { name, version, license: null, texts: [] };
    const files = readdirSync(from, { recursive: true });
    const nuspec = readFileSync(join(from, files.find((file) => file.endsWith(".nuspec"))), "utf8");
    return {
      name, version, license: nuspec.match(/<license\b[^>]*>([^<]*)</)?.[1] ?? nuspec.match(/<licenseUrl>([^<]*)</)?.[1] ?? null,
      texts: terms(name, version, from, files),
    };
  });
  found.push({ name: "csharp-pinyin", version: PINYIN, license: null, texts: terms("csharp-pinyin", PINYIN, characters, readdirSync(characters)) });
  mkdirSync(join(out, "licenses"), { recursive: true });
  writeFileSync(join(out, "licenses", "packages.json"), `${JSON.stringify({ locked, packages: found }, null, 2)}\n`);
}
