// How an installed Bandroom gets its singing engine (src/engine.mts), run with Node's test runner on the built command
// (npm run build; npm run test:node): a package of the test's own (installed.mjs) whose engine is a stand-in, each case with
// an empty home folder, in processes of their own as AI apps start them. Only the network is replaced (network.mjs): the
// address asked for is the one the package names, and no request leaves this computer.

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { setTimeout as pause } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { PROGRAM, SYSTEM } from "../engine/vocal/system.mjs";
import { ABOUT, archiveOf, engineFiles, engineProcess, installedIn, ship } from "./installed.mjs";

const NETWORK = path.join(path.dirname(fileURLToPath(import.meta.url)), "network.mjs");

let folder;
let network;
let root;
let main;
let engine; // the archive the package names: {file, named}

/** An archive the network can answer with: its file here, and what a package names of it. */
async function published(name, files) {
  const { bytes, named } = archiveOf(name, files);
  const file = path.join(network, `${name}.zip`);
  await fs.writeFile(file, bytes);
  return { file, bytes, named };
}

before(async () => {
  folder = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), "bandroom-engine-")));
  network = path.join(folder, "network");
  await fs.mkdir(network);
  root = await installedIn(folder);
  main = path.join(root, "dist", "main.mjs");
  engine = await published("bandroom-vocal-0.0.0-1", engineFiles());
  await ship(root, { [SYSTEM]: engine.named });
});

after(async () => {
  if (folder) await fs.rm(folder, { recursive: true, force: true });
});

/** How the network answers from now on (network.mjs). */
const answers = (file, { hold = false, cut = false } = {}) => fs.writeFile(path.join(network, "answer.json"), JSON.stringify({ file, hold, cut }));
const goOn = () => fs.writeFile(path.join(network, "go"), "");
/** The addresses asked for since the case began. */
const asked = async () => (await fs.readFile(path.join(network, "asked"), "utf8")).split("\n").filter(Boolean);

/** A user with an empty home folder and nothing asked for yet: the environment of that user's processes. */
async function user() {
  await fs.rm(path.join(network, "go"), { force: true });
  await fs.writeFile(path.join(network, "asked"), "");
  const home = await fs.mkdtemp(path.join(folder, "home-"));
  return { PATH: process.env.PATH ?? "", HOME: home, NODE_OPTIONS: `--import=${pathToFileURL(NETWORK).href}`, BANDROOM_TEST_NETWORK: network };
}

const look = (env) => engineProcess(root, env).ended;
const prepared = (env) => engineProcess(root, env, true).ended;
/** What is in that user's cache folder of Bandroom's. */
const cached = async (env) => (await fs.readdir(path.join(env.HOME, process.platform === "darwin" ? "Library/Caches" : ".cache", "bandroom-mcp"))).sort();

async function until(holds, what) {
  for (const end = Date.now() + 30_000; !(await holds()); await pause(25)) assert.ok(Date.now() < end, `Not in time: ${what}`);
}
const askedFor = (count) => until(async () => (await asked()).length === count, `${count} downloads asked for`);

function told(result) {
  assert.equal(result.isError, false, result.content[0].text);
  return JSON.parse(result.content[0].text);
}

async function connected(env, cwd) {
  const client = new Client({ name: "bandroom-test", version: "0" });
  await client.connect(new StdioClientTransport({ command: process.execPath, args: [main], env, cwd, stderr: "ignore" }));
  return client;
}

const voicesOf = async (client) => told(await client.callTool({ name: "get_voices", arguments: {} }));
const download = (client, consent) => client.callTool({ name: "download_singing_engine", arguments: { consent } });

async function opened(name) {
  const env = await user();
  const song = path.join(folder, name);
  await fs.mkdir(song);
  await answers(null); // the project is made without its soundfont
  const init = spawn(process.execPath, [main, "init", "--title", "Song"], { env, cwd: song, stdio: "ignore" });
  assert.deepEqual(await once(init, "close"), [0, null]);
  assert.ok(!(await asked()).includes(engine.named.url));
  await fs.writeFile(path.join(network, "asked"), "");
  await answers(engine.file, { hold: true });

  const studio = spawn(process.execPath, [main, "studio"], { env, cwd: song, stdio: ["ignore", "pipe", "ignore"] });
  let out = "";
  studio.stdout.on("data", (data) => (out += data));
  await until(() => studio.exitCode !== null || /Open http:\/\/\S+/.test(out), "the studio's address");
  const url = /Open (http:\/\/\S+)/.exec(out)?.[1];
  const status = async () => (await fetch(new URL("/api/status", url))).json();
  const press = (consent, project) => fetch(new URL("/api/download_singing_engine", url), {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ project, consent }),
  });
  return { env, song, studio, url, status, press };
}

test("either consent route starts the same download, with no startup or retry traffic", async () => {
  const { env, song, studio, url, status, press } = await opened("song");
  let client;
  try {
    const before = await status();
    assert.deepEqual([before.engine_ready, before.engine_unavailable.code], [false, "SINGING_ENGINE_NOT_READY"]);
    assert.match(before.engine_unavailable.message, /not downloaded yet/);
    assert.equal(before.engine_warning, undefined);
    assert.deepEqual(await asked(), []); // the studio looks, and fetches nothing

    const notices = await (await fetch(new URL("/api/engine-notices", url))).text();
    for (const file of ["THIRD_PARTY_NOTICES.txt", "SOURCE-AVAILABILITY.md", "LICENSES/openutau.txt", "LICENSES/worldline.txt",
      "LICENSES/audio.cpp.txt", "LICENSES/dettato.txt", "LICENSES/demucs.txt"]) {
      assert.ok(notices.includes(await fs.readFile(path.join(root, file), "utf8")), file);
    }
    client = await connected(env, song);
    const offered = await voicesOf(client);
    assert.equal(offered.download_offer, engine.named.sha256);
    assert.equal(before.download_offer, offered.download_offer);
    assert.deepEqual(before.engine_unavailable, offered.engine_unavailable);
    for (const fact of [ABOUT.build, SYSTEM, engine.named.size.toLocaleString("en-US"), "GitHub", "MIT", "GPL-2.0-or-later"]) {
      assert.ok(offered.engine_unavailable.hint.includes(fact), fact);
    }
    for (const consent of [undefined, "a different archive"]) {
      assert.equal((await download(client, consent)).isError, true);
      assert.equal((await press(consent, before.project)).status, 400);
    }
    assert.equal((await press(offered.download_offer, null)).status, 400);
    assert.deepEqual(await asked(), []);

    await answers(null);
    const starting = told(await download(client, offered.download_offer));
    assert.equal(starting.download_offer, undefined);
    assert.match(starting.engine_unavailable.message, /being downloaded/);
    await askedFor(1);
    await until(async () => (await status()).download_offer, "the failed download was reported");
    assert.equal((await status()).engine_warning, true);
    await client.close();
    client = await connected(env, song);
    const retry = await voicesOf(client);
    assert.match(retry.engine_unavailable.message, /did not come through/);
    assert.deepEqual(await asked(), [engine.named.url]);
    await answers(engine.file, { hold: true });
    assert.equal((await press(retry.download_offer, before.project)).status, 200);
    await askedFor(2);
    // half of it is here and no more comes: calls are answered, with what the package says of the engine
    const voices = await voicesOf(client);
    assert.deepEqual([voices.engine, voices.engine_ready, voices.pronunciation_methods.length], [ABOUT.build, false, 1]);
    assert.match(voices.engine_unavailable.message, /being downloaded/);
    // Another caller can still have the offer on screen until the next poll.
    async function checkSameConsent(ready) {
      const viaStudio = await press(retry.download_offer, before.project);
      assert.equal(viaStudio.status, 200);
      const viaTool = told(await download(client, retry.download_offer));
      assert.deepEqual(await viaStudio.json(), viaTool);
      assert.equal(viaTool.engine_ready, ready);
      assert.equal(viaTool.download_offer, undefined);
      assert.equal(viaTool.engine_warning, undefined);
      if (!ready) assert.match(viaTool.engine_unavailable.message, /being downloaded/);
      assert.equal((await download(client, "a different archive")).isError, true);
      assert.equal((await asked()).length, 2);
    }
    await checkSameConsent(false);
    told(await client.callTool({ name: "set_song_info", arguments: { title: "Written meanwhile" } }));
    const active = await status();
    assert.match(active.engine_unavailable.message, /being downloaded/);
    assert.equal(active.engine_warning, undefined);
    await goOn();
    await until(async () => (await status()).engine_ready, "the studio told of the engine");
    await checkSameConsent(true);
    assert.equal((await voicesOf(client)).engine_ready, true);
  } finally {
    await client?.close();
    studio.kill("SIGINT");
  }
  assert.deepEqual(await asked(), [engine.named.url, engine.named.url]);
  const { folder: at, program } = await look(env);
  assert.deepEqual(await cached(env), [path.basename(at), `${path.basename(at)}.sqlite`]); // whole, and nothing beside it
  assert.equal((await fs.stat(program)).mode & 0o777, 0o700);
  assert.equal(await fs.readFile(path.join(at, "notices", "LICENSE"), "utf8"), "Terms\n");

  await answers(null); // no network from here on
  const again = await connected(env, song);
  try {
    const ready = await voicesOf(again);
    assert.equal(ready.engine_ready, true);
    assert.equal(ready.download_offer, undefined);
  } finally {
    await again.close();
  }
  assert.equal((await asked()).length, 2);
});

test("a failed download records its reason and keeps no archive, a new attempt can succeed", async () => {
  const other = Buffer.from(engine.bytes);
  other[other.length - 1] ^= 1;
  const [wrong, long] = [path.join(network, "wrong.zip"), path.join(network, "long.zip")];
  await fs.writeFile(wrong, other);
  await fs.writeFile(long, Buffer.concat([engine.bytes, Buffer.alloc(1)]));
  for (const [file, how, why] of [[null, {}, "network"], [engine.file, { cut: true }, "network"], [wrong, {}, "mismatch"], [long, {}, "mismatch"]]) {
    const env = await user();
    await answers(file, how);
    assert.equal((await prepared(env)).unready, why, `${file}`);
    assert.equal((await look(env)).unready, why);
    assert.equal((await asked()).length, 1);
    assert.deepEqual((await cached(env)).filter((name) => !name.endsWith(".sqlite")), []);
    await answers(engine.file);
    assert.equal((await prepared(env)).unready, null);
  }
});

test("a server that ended in the middle leaves no failure of before to be told, and a new attempt starts over", async () => {
  const env = await user();
  await answers(null);
  assert.equal((await prepared(env)).unready, "network");
  await answers(engine.file, { hold: true });
  const cut = engineProcess(root, env, true);
  await askedFor(2);
  assert.equal((await look(env)).unready, "downloading");
  cut.child.kill("SIGKILL");
  assert.equal(await cut.ended, null);
  assert.equal((await look(env)).unready, "not_downloaded");
  await answers(engine.file);
  const ready = await prepared(env);
  assert.equal(ready.unready, null);
  assert.deepEqual(await cached(env), [path.basename(ready.folder), `${path.basename(ready.folder)}.sqlite`]);
});

test("closing the initiating server stops its transfer, releases staging and leaves no takeover waiting", async () => {
  const { env, song, studio, status, press } = await opened("closing");
  const client = await connected(env, song);
  try {
    const { project, download_offer: consent } = await status();
    const started = await press(consent, project);
    assert.equal(started.status, 200);
    await askedFor(1);
    assert.equal((await voicesOf(client)).download_offer, undefined);
    // A concurrent start completes without waiting for the owner or taking over the download.
    assert.equal((await prepared(env)).unready, "downloading");
    const ended = once(studio, "close", { signal: AbortSignal.timeout(10_000) });
    studio.kill("SIGINT");
    assert.deepEqual(await ended, [0, null]);
    assert.deepEqual((await cached(env)).filter((name) => !name.endsWith(".sqlite")), []);
    const next = await voicesOf(client);
    assert.equal(next.download_offer, consent);
    assert.equal((await asked()).length, 1);
    told(await download(client, next.download_offer));
    await askedFor(2);
  } finally {
    if (studio.exitCode === null) studio.kill("SIGKILL");
    await client.close();
  }
  assert.equal((await look(env)).unready, "not_downloaded");
  assert.deepEqual((await cached(env)).filter((name) => !name.endsWith(".sqlite")), []);
});

test("each engine has a place of its own: a version that names another one leaves the first as it is", async () => {
  const env = await user();
  await answers(engine.file);
  const first = await prepared(env);
  assert.equal(first.unready, null);
  const about = { ...ABOUT, build: "OpenUtau 0.0.0 build 2" };
  const next = await published("bandroom-vocal-0.0.0-2", engineFiles(about));
  await ship(root, { [SYSTEM]: next.named }, about);
  try {
    const missing = await look(env);
    assert.deepEqual([missing.unready, missing.about], ["not_downloaded", about]);
    await answers(next.file);
    const second = await prepared(env);
    assert.equal(second.unready, null);
    assert.notEqual(second.folder, first.folder);
  } finally {
    await ship(root, { [SYSTEM]: engine.named });
  }
  assert.deepEqual(await look(env), first);
  assert.deepEqual(await asked(), [engine.named.url, next.named.url]);
});

test("nothing is asked for where it could not be kept", { skip: process.getuid?.() === 0 ? "this user can write anywhere" : false }, async () => {
  const env = await user();
  await answers(engine.file);
  await fs.chmod(env.HOME, 0o500);
  try {
    const blocked = await look(env);
    assert.equal(blocked.unready, "storage");
    assert.equal(blocked.download_size, undefined);
    assert.deepEqual(await asked(), []);
  } finally {
    await fs.chmod(env.HOME, 0o700);
  }
});

/** Each way the engine in ``at`` cannot sing, done to it one at a time and mended after ``seen(why)``. */
async function broken(at, seen) {
  const [program, about] = [path.join(at, PROGRAM), path.join(at, "engine.json")];
  const [runs, says] = [await fs.readFile(program), await fs.readFile(about)];
  for (const [why, harm, mend] of [
    ["inaccessible", () => fs.chmod(program, 0o600), () => fs.chmod(program, 0o700)],
    ["inaccessible", () => fs.chmod(about, 0), () => fs.chmod(about, 0o600)],
    ["incomplete", () => fs.rm(program), () => fs.writeFile(program, runs, { mode: 0o700 })],
    ["incomplete", () => fs.rm(about), () => fs.writeFile(about, says)],
    ["incomplete", () => fs.writeFile(about, says.subarray(0, 9)), () => fs.writeFile(about, says)],
  ]) {
    await harm();
    try {
      await seen(why);
    } finally {
      await mend();
    }
  }
}
const ANY_FILE = { skip: process.getuid?.() === 0 ? "this user can read any file" : false };

test("an engine folder that is there but cannot sing is told so, and neither fetched again nor changed", ANY_FILE, async () => {
  const env = await user();
  await answers(engine.file);
  const { folder: at } = await prepared(env);
  const own = path.join(at, "libown.dylib"); // a library the person put there
  await fs.writeFile(own, "the person's");
  await broken(at, async (why) => {
    const there = await fs.readdir(at);
    for (const seen of [await prepared(env), await look(env)]) assert.deepEqual([seen.unready, seen.folder, seen.about], [why, at, ABOUT]);
    assert.deepEqual(await fs.readdir(at), there);
    assert.equal(await fs.readFile(own, "utf8"), "the person's");
  });
  assert.equal((await look(env)).unready, null); // mended by the person, it is ready with no download
  assert.equal((await asked()).length, 1);
  await fs.rename(at, path.join(env.HOME, "moved"));
  assert.equal((await prepared(env)).unready, null); // moved away, it is fetched as one that was never there
  assert.equal((await asked()).length, 2);
});

test("a source checkout tells of an engine it cannot use, and does not fail", ANY_FILE, async () => {
  const env = await user();
  await fs.rm(path.join(root, "engine", "vocal", "shipped.json"));
  const at = path.join(root, "engine", "vocal", "dist", SYSTEM);
  try {
    await fs.mkdir(at, { recursive: true });
    await fs.writeFile(path.join(at, "engine.json"), JSON.stringify(ABOUT));
    await fs.writeFile(path.join(at, PROGRAM), "", { mode: 0o700 });
    const built = await look(env);
    assert.deepEqual([built.unready, built.about], [null, ABOUT]);
    await broken(at, async (why) => {
      const seen = await look(env);
      assert.deepEqual([seen.unready, seen.folder, seen.about], [why === "incomplete" ? "not_built" : why, at, null]);
    });
  } finally {
    await fs.rm(path.join(root, "engine", "vocal", "dist"), { recursive: true, force: true });
    await ship(root, { [SYSTEM]: engine.named });
  }
});

test("nothing is asked for a system with no engine, nor by a source checkout, which has only what is built in it", async () => {
  const env = await user();
  await answers(engine.file);
  try {
    await ship(root, {});
    const none = await prepared(env);
    assert.deepEqual([none.unready, none.about], ["unsupported", ABOUT]);
    await fs.rm(path.join(root, "engine", "vocal", "shipped.json"));
    const checkout = await prepared(env);
    assert.deepEqual([checkout.unready, checkout.about], ["not_built", null]);
  } finally {
    await ship(root, { [SYSTEM]: engine.named });
  }
  assert.deepEqual(await asked(), []);
});

test("analysis offers cover only missing files and never transfer consent between tasks", async () => {
  const program = SYSTEM.startsWith("win-") ? "audiocpp_cli.exe" : "audiocpp_cli";
  async function component(name, content) {
    const item = await published(name, { [name]: content });
    item.named.file_sha256 = createHash("sha256").update(content).digest("hex");
    return item;
  }
  const cli = await component(program, "#!/bin/sh\n: > running\nexec /bin/sleep 30\n");
  const weights = await component("dettato-f16.gguf", "Test model");
  const stems = await component("htdemucs-q8_0.gguf", "Test separator");
  await ship(root, { [SYSTEM]: engine.named }, ABOUT,
    { archives: { [SYSTEM]: cli.named }, weights: { transcription: weights.named, separation: stems.named } });
  const { env, song, studio, url, status } = await opened("recording");
  let client;
  try {
    client = await connected(env, song);
    const state = async () => told(await client.callTool({ name: "get_transcription" }));
    const accept = (consent) => client.callTool({ name: "download_transcription", arguments: { consent } });
    const separation = async () => told(await client.callTool({ name: "get_separation" }));
    const prepare = (consent) => client.callTool({ name: "download_separation", arguments: { consent } });
    const offer = await state();
    const before = await status();
    assert.match(offer.engine, /Bandroom build/);
    assert.equal(offer.engine, before.transcription.engine);
    assert.equal(offer.download_offer, before.transcription.download_offer);
    assert.equal((await separation()).download_offer, before.separation.download_offer);
    assert.equal((await prepare(offer.download_offer)).isError, true);
    assert.ok(offer.engine_unavailable.hint.includes((cli.named.size + weights.named.size).toLocaleString("en-US")));
    assert.equal((await accept(before.download_offer)).isError, true);
    assert.deepEqual(await asked(), []);
    // Both requests receive the CLI archive. Only the first pin matches.
    await answers(cli.file);
    told(await accept(offer.download_offer));
    await until(async () => (await state()).download_offer?.endsWith(weights.named.sha256), "the weights alone were offered again");
    const retry = (await status()).transcription;
    assert.equal(retry.engine_warning, true);
    assert.equal((await accept(offer.download_offer)).isError, true);
    assert.deepEqual((await asked()).sort(), [cli.named.url, weights.named.url].sort());
    await answers(weights.file);
    const response = await fetch(new URL("/api/download_transcription", url), {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ project: before.project, consent: retry.download_offer }),
    });
    assert.equal(response.status, 200);
    await until(async () => (await state()).engine_ready, "verified transcription");
    assert.equal((await status()).transcription.engine_ready, true);
    assert.equal((await voicesOf(client)).download_offer, before.download_offer);
    assert.equal((await asked()).length, 3);
    assert.equal((await asked())[2], weights.named.url);
    if (process.platform !== "win32") await stopDuringAnalysis(env, song, client, "transcribe", "transcription");
    const cache = path.join(env.HOME, process.platform === "darwin" ? "Library/Caches" : ".cache", "bandroom-mcp");
    assert.equal((await prepare(before.separation.download_offer)).isError, true);
    const current = await separation();
    assert.equal(current.engine_ready, false);
    assert.ok(current.engine_unavailable.hint.includes("HTDemucs"));
    await answers(stems.file);
    told(await prepare(current.download_offer));
    await until(async () => (await status()).separation.engine_ready, "verified separation");
    assert.deepEqual((await asked()).slice(3), [stems.named.url]);
    if (process.platform !== "win32") await stopDuringAnalysis(env, song, client, "separate_stems", "separation");
    // Only the shared CLI is missing now. Even identical files do not let one purpose authorize the other.
    const programFolder = path.join(cache, (await cached(env)).find(name => name.startsWith(program) && !name.endsWith(".sqlite")));
    await fs.rename(programFolder, programFolder + "-aside");
    const missing = await status();
    assert.ok(missing.separation.download_offer && missing.transcription.download_offer);
    assert.equal((await accept(missing.separation.download_offer)).isError, true);
    const refused = await fetch(new URL("/api/download_separation", url), {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ project: before.project, consent: missing.transcription.download_offer }),
    });
    assert.equal(refused.status, 400);
    await fs.rename(programFolder + "-aside", programFolder);
    const folder = (await cached(env)).find(name => name.startsWith("dettato") && !name.endsWith(".sqlite"));
    const installed = path.join(cache, folder, "dettato-f16.gguf");
    assert.equal(await fs.readFile(installed, "utf8"), "Test model");
    await fs.writeFile(installed, "Bad! model");
    assert.equal((await state()).engine_ready, false);
    assert.equal((await state()).download_offer, undefined);
    assert.equal((await separation()).engine_ready, true);
    assert.equal((await asked()).length, 4);
  } finally {
    await client?.close();
    studio.kill("SIGINT");
    await ship(root, { [SYSTEM]: engine.named });
  }
});

// The recording runs beside ordinary calls and belongs to one connection. SIGTERM still cleans its scratch.
async function stopDuringAnalysis(env, song, observer, tool, task) {
  const wav = Buffer.from("524946462600000057415645666d74201000000001000100401f0000803e00000200100064617461020000000000", "hex");
  await fs.writeFile(path.join(song, "take.wav"), wav);
  const cache = path.join(song, ".bandroom", "cache");
  const scratch = async () => (await fs.readdir(cache)).find(name => name.startsWith(task + "-"));
  const child = spawn(process.execPath, [main], { env, cwd: song, stdio: ["pipe", "pipe", "ignore"] });
  const closed = once(child, "close");
  const call = (id, name, args) => JSON.stringify({ jsonrpc: "2.0", id, method: "tools/call", params: { name, arguments: args } }) + "\n";
  try {
    let messages = "";
    child.stdout.on("data", chunk => { messages += chunk; });
    child.stdin.write(call(1, tool, { path: "take.wav" }) + call(2, "set_song_info", { title: "During " + task })
      + call(3, "get_" + task, {}));
    await until(async () => {
      const dir = await scratch();
      return dir && (await fs.readdir(path.join(cache, dir))).includes("running");
    }, "the " + task + " child");
    await until(() => messages.trim().split("\n").length === 3, "MCP answers during " + task);
    const replies = Object.fromEntries(messages.trim().split("\n").map(line => {
      const { id, result } = JSON.parse(line);
      return [id, told(result)];
    }));
    assert.equal(replies[1].run.state, "running");
    assert.deepEqual(replies[3].run, replies[1].run);
    assert.equal(told(await observer.callTool({ name: "get_" + task })).run, null);
    child.kill("SIGTERM");
    assert.deepEqual(await closed, [0, null]);
    assert.equal(await scratch(), undefined);
    assert.equal(told(await observer.callTool({ name: "get_state" })).title, "During " + task);
  } finally {
    if (child.exitCode === null && !child.signalCode) child.kill("SIGKILL");
  }
}

test("the separation input preserves time, channels and level and suppresses frequencies above the new Nyquist limit", async () => {
  const { core } = await import("../bandroom/engine/core.mjs");
  const work = await fs.mkdtemp(path.join(folder, "conversion-"));
  const tone = new Float32Array(4800), pulse = new Float32Array(4800);
  pulse[2400] = 1;
  for (let i = 0; i < tone.length; i++) {
    tone[i] = 1.25 * Math.sin(2 * Math.PI * 1000 * i / 48000) + 0.5 * Math.sin(2 * Math.PI * 23000 * i / 48000);
  }
  const bytes = core.AudioFiles.writeWAV([tone, pulse], 48000, { format: "f32le", normalizeAudio: false });
  await fs.writeFile(path.join(work, "input.wav"), new Uint8Array(bytes));
  const script = path.join(root, "bandroom/engine/resample.mjs");
  const child = spawn(process.execPath, [script, "48000", "2", "4800", "44100", "4410"], { cwd: work, env: await user() });
  assert.deepEqual(await once(child, "close"), [0, null]);
  const { sampleRate, format, audioData: [left, right] } = core.AudioFiles.readWAV(await fs.readFile(path.join(work, "source.wav")));
  assert.deepEqual([sampleRate, format, left.length, right.length], [44100, "f32le", 4410, 4410]);
  assert.equal(right.indexOf(Math.max(...right)), 2205);
  assert.ok(right[2205] > 0.8 && right[1100] === 0);
  for (let i = 100; i < left.length - 100; i++) {
    assert.ok(Math.abs(left[i] - 1.25 * Math.sin(2 * Math.PI * 1000 * i / 44100)) < 0.001);
  }
});
