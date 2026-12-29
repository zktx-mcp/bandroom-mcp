// How an installed Bandroom gets its singing engine (src/engine.mts), run with Node's test runner on the built command
// (npm run build; npm run test:node): a package of the test's own (installed.mjs) whose engine is a stand-in, each case with
// an empty home folder, in processes of their own as AI apps start them. Only the network is replaced (network.mjs): the
// address asked for is the one the package names, and no request leaves this computer.

import assert from "node:assert/strict";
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

test("a starting MCP server fetches its engine once beside its calls, and the next one has it; nothing else fetches it", async () => {
  const env = await user();
  const song = path.join(folder, "song");
  await fs.mkdir(song);
  await answers(null); // the project is made without its soundfont
  const init = spawn(process.execPath, [main, "init", "--title", "Song"], { env, cwd: song, stdio: "ignore" });
  assert.deepEqual(await once(init, "close"), [0, null]);
  assert.ok(!(await asked()).includes(engine.named.url));
  await fs.writeFile(path.join(network, "asked"), "");
  await answers(engine.file, { hold: true });

  const studio = spawn(process.execPath, [main, "studio"], { env, cwd: song, stdio: ["ignore", "pipe", "ignore"] });
  let client;
  try {
    let out = "";
    studio.stdout.on("data", (data) => (out += data));
    await until(() => studio.exitCode !== null || /Open http:\/\/\S+/.test(out), "the studio's address");
    const url = /Open (http:\/\/\S+)/.exec(out)?.[1];
    const status = async () => (await fetch(new URL("/api/status", url))).json();
    const before = await status();
    assert.deepEqual([before.engine_ready, before.engine_unavailable.code], [false, "SINGING_ENGINE_NOT_READY"]);
    assert.match(before.engine_unavailable.message, /not downloaded yet/);
    assert.deepEqual(await asked(), []); // the studio looks, and fetches nothing

    client = await connected(env, song);
    await askedFor(1);
    // half of it is here and no more comes: calls are answered, with what the package says of the engine
    const voices = told(await client.callTool({ name: "get_voices", arguments: {} }));
    assert.deepEqual([voices.engine, voices.engine_ready, voices.pronunciation_methods.length], [ABOUT.build, false, 1]);
    assert.match(voices.engine_unavailable.message, /being downloaded/);
    told(await client.callTool({ name: "set_song_info", arguments: { title: "Written meanwhile" } }));
    assert.match((await status()).engine_unavailable.message, /being downloaded/);
    await goOn();
    await until(async () => (await status()).engine_ready, "the studio told of the engine");
    assert.equal(told(await client.callTool({ name: "get_voices", arguments: {} })).engine_ready, true);
  } finally {
    await client?.close();
    studio.kill("SIGINT");
  }
  assert.deepEqual(await asked(), [engine.named.url]);
  const { folder: at, program } = await look(env);
  assert.deepEqual(await cached(env), [path.basename(at), `${path.basename(at)}.sqlite`]); // whole, and nothing beside it
  assert.equal((await fs.stat(program)).mode & 0o777, 0o700);
  assert.equal(await fs.readFile(path.join(at, "notices", "LICENSE"), "utf8"), "Terms\n");

  await answers(null); // no network from here on
  const again = await connected(env, song);
  try {
    assert.equal(told(await again.callTool({ name: "get_voices", arguments: {} })).engine_ready, true);
  } finally {
    await again.close();
  }
  assert.equal((await asked()).length, 1);
});

test("a download that fails is told by one word, keeps nothing, and is tried again by the next start alone", async () => {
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

test("a server that ended in the middle leaves no failure of before to be told, and the next one starts over", async () => {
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

test("servers started together share one download, its failure too; when the one at it ends, another takes over", async () => {
  /** Two of them, the second waiting on the first, whose download is half done. */
  const together = async (how) => {
    const env = await user();
    await answers(engine.file, { hold: true, ...how });
    const first = engineProcess(root, env, true);
    await askedFor(1);
    const second = engineProcess(root, env, true);
    await second.began;
    await pause(500);
    assert.equal((await asked()).length, 1);
    return [first, second];
  };
  for (const [how, why] of [[{}, null], [{ cut: true }, "network"]]) {
    const both = await together(how);
    await goOn();
    assert.deepEqual((await Promise.all(both.map(({ ended }) => ended))).map(({ unready }) => unready), [why, why]);
    assert.equal((await asked()).length, 1);
  }
  const [first, second] = await together({});
  await answers(engine.file);
  first.child.kill("SIGKILL");
  assert.equal((await second.ended).unready, null);
  assert.equal((await asked()).length, 2);
});

test("a server whose app closes it in the middle of the download ends at once", async () => {
  const env = await user();
  await answers(engine.file, { hold: true });
  const server = spawn(process.execPath, [main], { env, cwd: env.HOME, stdio: ["pipe", "ignore", "ignore"] });
  try {
    await askedFor(1);
    const ended = once(server, "close", { signal: AbortSignal.timeout(10_000) });
    server.stdin.end();
    assert.deepEqual(await ended, [0, null]);
  } finally {
    server.kill("SIGKILL");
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
    assert.equal((await prepared(env)).unready, "storage");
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
