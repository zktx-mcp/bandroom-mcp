// Bandroom's input and output at its real boundaries, run with Node's test runner on the built command (npm run build;
// npm run test:node): a project made by `bandroom-mcp init`, its MCP servers started as an AI app starts them (the
// command with no arguments, in the folder the app opened), each a process of its own, and spoken to through the
// SDK's client and, where the written form of a number matters, as raw JSON-RPC lines; its studio over HTTP; and the host's download from an HTTP server. What Bandroom's Python decides is
// checked by the Python tests (tests/); here, that it reaches the wire as decided, that waits on the host (an engine
// run, the RMIDI check's child) keep the event loop serving, that a call waiting behind another is made on the work it was
// decided from, and that writers in separate processes keep one log.
//
// Offline: the default soundfont's two files are put in resources/ before init, so init downloads nothing. They are the
// stand-in server's files (tests/support.py FAKE_SERVER) under the default's names: the Python tests' own definitions,
// written by their Python as the tests load it (tests/python.mjs), so each is defined once. No voice is sung: the project
// has no voicebank.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import fs from "node:fs/promises";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { LATEST_PROTOCOL_VERSION } from "@modelcontextprotocol/sdk/types.js";
import { call, callAsync, onSessionNews } from "../dist/host.mjs";
import { PROGRAM, SYSTEM } from "../engine/vocal/system.mjs";
import { testPython } from "../tests/python.mjs";
import { installedAndReady } from "./installed.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const MAIN = path.join(ROOT, "dist", "main.mjs");
// whether the singing engine is built here (engine/vocal/build.mjs), as the release's own test has it (publish.yml)
const ENGINE = existsSync(path.join(ROOT, "engine", "vocal", "dist", SYSTEM, PROGRAM));

let py;

/** ``code`` run by the tests' Python (tests/python.mjs), loaded once: test files written from the Python tests' own
 * definitions. */
async function python(code) {
  py ??= await testPython();
  py.runPython(code);
}

/** ``args`` run with the built command, to its end: its status and what it wrote. */
function bandroom(args, env, cwd = undefined) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [MAIN, ...args], { env, cwd, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (data) => (stdout += data));
    child.stderr.on("data", (data) => (stderr += data));
    child.once("error", reject);
    child.once("close", (status) => resolve({ status, stdout, stderr }));
  });
}

let folder;
let song;
let env;

/** The default soundfont's two files, as the stand-in server has them, put in ``project``'s resources/ for its init
 * to find (made with its folder). */
function offlineSoundfont(project) {
  return python(`
from pathlib import Path
from bandroom import soundfont
from tests.support import FAKE_SERVER
resources = Path(${JSON.stringify(path.join(project, "resources"))})
resources.mkdir(parents=True)
for download, data in zip(soundfont.DEFAULT, FAKE_SERVER.values()):
    (resources / download.name).write_bytes(data)
`);
}

before(async () => {
  folder = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), "bandroom-boundaries-")));
  song = path.join(folder, "song");
  env = { PATH: process.env.PATH ?? "", HOME: folder };
  await offlineSoundfont(song);
  const init = await bandroom(["init", "--title", "Test Song"], env, song);
  assert.equal(init.status, 0, init.stderr);
});

after(async () => {
  if (folder) await fs.rm(folder, { recursive: true, force: true });
});

/** The command for what needs a singing engine that is ready: this checkout's when its engine is built, else an installed
 * copy of it with a stand-in that refuses the voice as the real one does (installed.mjs), made once. */
let ready;
const singing = () => (ready ??= ENGINE ? Promise.resolve(MAIN) : installedAndReady(folder, env));

/** An MCP client of the server an AI app starts in the folder ``cwd``: the command, with no arguments, there. */
async function connected(cwd = song, main = MAIN) {
  const transport = new StdioClientTransport({ command: process.execPath, args: [main], env, cwd, stderr: "pipe" });
  const client = new Client({ name: "bandroom-test", version: "0" });
  await client.connect(transport);
  return client;
}

function told(result) {
  assert.equal(result.isError, false, result.content[0].text);
  return JSON.parse(result.content[0].text);
}

test("an MCP client lists the tools and writes a song through them", async () => {
  const client = await connected();
  try {
    const { tools } = await client.listTools();
    const named = Object.fromEntries(tools.map((tool) => [tool.name, tool]));
    const reads = [
      "join", "get_state", "get_selection", "get_guide", "get_sounds", "get_voices", "get_history", "get_tags", "get_works", "get_save_points", "listen",
      "check_midi", "get_transcription", "get_separation", "listen_source",
    ];
    const additions = ["create_track", "create_tag", "restore_tag", "restore_memo", "copy_work", "save_point", "create_work", "download_singing_engine", "download_transcription", "transcribe", "download_separation", "separate_stems"];
    const changes = [
      "set_structure", "set_song_info", "set_effects", "set_track", "delete_track", "write_clips", "write_lyrics", "write_expression", "sing",
      "set_tag", "delete_tag", "write_memo", "delete_memo", "import_midi", "export_midi", "export_wav", "open_work",
      "patch_midi", "set_soundfont", "update_manual",
    ];
    assert.deepEqual(tools.map(({ name }) => name).sort(), [...reads, ...additions, ...changes].sort());
    for (const { name, title, annotations } of tools) {
      assert.ok(title?.trim() && title !== name, name);
      assert.equal(annotations?.title, title, name);
      assert.equal(annotations.readOnlyHint, reads.includes(name), name);
      assert.equal(annotations.destructiveHint, changes.includes(name), name);
      assert.equal(annotations.openWorldHint, ["download_singing_engine", "download_transcription", "download_separation"].includes(name), name);
    }
    assert.deepEqual(named.get_state.inputSchema.properties.detail.default, "summary");
    told(await client.callTool({ name: "set_structure", arguments: { sections: [{ name: "A", bars: 2 }], order: ["A"] } }));
    // the file here has the default soundfont's name and another content, and a name makes no General MIDI soundfont: its
    // General MIDI names choose nothing until the person's word on it is kept
    const piano = { name: "create_track", arguments: { track: "Piano", instrument: "Acoustic Grand Piano" } };
    const unsaid = await client.callTool(piano);
    assert.equal(unsaid.isError && JSON.parse(unsaid.content[0].text).code, "BAD_INSTRUMENT", unsaid.content[0].text);
    assert.equal(told(await client.callTool({ name: "set_soundfont", arguments: { general_midi: true } })).general_midi, true);
    told(await client.callTool(piano));
    told(await client.callTool({ name: "write_clips", arguments: { track: "Piano", clips: [{ section: "A", kind: "notes", notes: [{ position: "1:1:0", pitch: "C4", duration: "4n" }] }] } }));
    assert.match(JSON.stringify(told(await client.callTool({ name: "get_state" }))), /"Piano"/);
  } finally {
    await client.close();
  }
  // init made the person's folders: references/ for reference material, resources/ with the soundfont, works/ with the work
  for (const name of ["references", "resources", "works"]) assert.ok((await fs.stat(path.join(song, name))).isDirectory(), name);
});

test("a server started in a folder with no project says how to make one there, then serves the project made there", async () => {
  const fresh = await fs.mkdtemp(path.join(folder, "fresh-"));
  const client = await connected(fresh);
  try {
    const refused = await client.callTool({ name: "join" });
    assert.equal(refused.isError, true);
    const why = JSON.parse(refused.content[0].text);
    assert.equal(why.code, "NOT_A_PROJECT");
    assert.ok(why.hint.includes(MAIN) && why.hint.includes(" init"), why.hint); // the init command of this installation
    await offlineSoundfont(fresh);
    const init = await bandroom(["init", "--title", "Fresh Song"], env, fresh); // as the AI runs it, in that folder
    assert.equal(init.status, 0, init.stderr);
    const joined = told(await client.callTool({ name: "join" })); // the same server, now in that project
    assert.equal(joined.agent_id, "ai.main");
    assert.equal(joined.song.title, "Fresh Song");
    const { manuals } = told(await client.callTool({ name: "get_guide" }));
    assert.deepEqual(Object.keys(manuals).sort(), ["balance-and-save", "manage-presets", "play-instruments", "project", "shape-vocals", "transcribe-audio"]);
    for (const [name, item] of Object.entries(manuals)) {
      assert.equal(item.status, "current");
      if (name === "project") continue;
      const body = await fs.readFile(path.join(fresh, item.path), "utf8");
      assert.equal(body, await fs.readFile(path.join(ROOT, "bandroom/guide/skills", name, "SKILL.md"), "utf8"));
      if (name !== "manage-presets") {
        const pointer = await fs.readFile(path.join(ROOT, "plugins/bandroom/skills", name, "SKILL.md"), "utf8");
        assert.ok(pointer.includes(item.path), name);
      }
    }
    assert.equal(existsSync(path.join(fresh, "presets.json")), false);
  } finally {
    await client.close();
  }
});

test("a server started in a copy of the project serves the copy, never the original", async () => {
  const copy = path.join(folder, "copy");
  await fs.cp(song, copy, { recursive: true });
  const client = await connected(copy);
  try {
    told(await client.callTool({ name: "set_song_info", arguments: { title: "Copied" } }));
  } finally {
    await client.close();
  }
  const original = await connected();
  try {
    assert.equal(told(await original.callTool({ name: "get_state" })).title, "Test Song");
  } finally {
    await original.close();
  }
});

test("an MCP server answers a ping while a tool call waits on an engine run", async () => {
  const client = await connected();
  try {
    const order = [];
    const reading = client.callTool({ name: "get_state", arguments: { detail: "performed", bars: "1" } }).then((result) => {
      order.push("read");
      return result;
    });
    await client.ping();
    order.push("ping");
    told(await reading);
    assert.deepEqual(order, ["ping", "read"]);
  } finally {
    await client.close();
  }
});

/** The MCP server, spoken to as raw JSON-RPC lines: ``send`` writes one line, ``answer(id)`` awaits the response to it. */
async function rawServer() {
  const child = spawn(process.execPath, [MAIN], { env, cwd: song, stdio: ["pipe", "pipe", "pipe"] });
  const answers = new Map();
  const waiting = new Map();
  let pending = "";
  child.stdout.on("data", (data) => {
    pending += data;
    for (let end = pending.indexOf("\n"); end >= 0; end = pending.indexOf("\n")) {
      const message = JSON.parse(pending.slice(0, end));
      pending = pending.slice(end + 1);
      if (message.id === undefined) continue;
      answers.set(message.id, message);
      waiting.get(message.id)?.(message);
    }
  });
  return {
    send: (line) => child.stdin.write(`${line}\n`),
    answer: (id) => (answers.has(id) ? Promise.resolve(answers.get(id)) : new Promise((resolve) => waiting.set(id, resolve))),
    close: () => {
      child.stdin.end();
      return new Promise((resolve) => child.once("close", resolve));
    },
  };
}

test("a tool call's arguments reach Bandroom as written: 73.0 is not the whole number 73", async () => {
  const server = await rawServer();
  try {
    server.send(JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: LATEST_PROTOCOL_VERSION, capabilities: {}, clientInfo: { name: "raw", version: "0" } } }));
    await server.answer(1);
    server.send('{"jsonrpc":"2.0","method":"notifications/initialized"}');
    // One input chunk queues the read and both writes before the first reply binds the sole work.
    server.send([
      '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"join"}}',
      '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"set_song_info","arguments":{"sequence_number":73.0}}}',
      '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"set_song_info","arguments":{"sequence_number":73}}}',
    ].join("\n"));
    assert.equal(told((await server.answer(4)).result).work.file, "song.bandroom");
    const fraction = (await server.answer(2)).result;
    assert.equal(fraction.isError, true);
    const refused = JSON.parse(fraction.content[0].text);
    assert.equal(refused.code, "BAD_ARGUMENT");
    assert.match(refused.message, /sequence_number takes a whole number/);
    assert.equal((await server.answer(3)).result.isError, false);
  } finally {
    await server.close();
  }
});

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

/** The project's studio, started with the built command in its folder (``args``: a free port unless given): its
 * process and the address it opened. */
async function openStudio(args = undefined, main = MAIN) {
  const given = args ?? ["--port", String(await freePort())];
  const studio = spawn(process.execPath, [main, "studio", ...given], { env, cwd: song, stdio: ["ignore", "pipe", "pipe"] });
  const url = await new Promise((resolve, reject) => {
    let out = "";
    studio.stdout.on("data", (data) => {
      out += data;
      const found = /Open (http:\/\/\S+)/.exec(out);
      if (found) resolve(found[1]);
    });
    studio.once("close", (status) => reject(new Error(`The studio ended (${status}) before it listened`)));
  });
  return { studio, url };
}

test("the studio answers over HTTP: the song with its engine run, its files whole, and a verified RMIDI file", async () => {
  const { studio, url } = await openStudio();
  try {
    const page = await fetch(url);
    assert.equal(page.status, 200);
    assert.match(page.headers.get("content-type"), /^text\/html/);
    // a file of the page reaches the browser whole, as long as it is on disk and as its length says
    const script = await fetch(new URL("/static/app.js", url));
    const sent = Buffer.from(await script.arrayBuffer());
    assert.equal(script.status, 200);
    assert.equal(Number(script.headers.get("content-length")), sent.length);
    assert.ok(sent.equals(await fs.readFile(path.join(ROOT, "bandroom", "studio", "static", "app.js"))));
    const foreign = await fetch(new URL("/api/status", url), { headers: { origin: "http://example.test" } });
    assert.equal(foreign.status, 403);
    const status = await fetch(new URL("/api/status", url));
    assert.equal(status.status, 200);
    const { project } = await status.json();
    const read = await fetch(new URL("/api/song", url));
    assert.equal(read.status, 200);
    const shown = await read.json();
    assert.deepEqual(shown.project, project);
    assert.equal(shown.playback.unavailable, undefined, JSON.stringify(shown.playback.unavailable));
    const rmidi = await fetch(new URL(`/api/rmidi?project=${encodeURIComponent(JSON.stringify(project))}`, url));
    const answer = Buffer.from(await rmidi.arrayBuffer());
    const end = answer.indexOf("\n");
    assert.equal(rmidi.status, 200, answer.toString("utf8"));
    // what is said of the file in one line, then the file as its own bytes, whole: as long as its RIFF header says. A
    // file of a soundfont's size put in the JSON as text ends the page that has to turn it back into bytes
    const said = JSON.parse(answer.subarray(0, end).toString("utf8"));
    assert.deepEqual([said.revision, said.title, said.moves], [shown.revision, shown.info.title, []]);
    const file = answer.subarray(end + 1);
    assert.deepEqual([file.toString("latin1", 0, 4), file.toString("latin1", 8, 12)], ["RIFF", "RMID"]);
    assert.equal(file.length, 8 + file.readUInt32LE(4));
  } finally {
    studio.kill("SIGINT");
  }
});

test("the studio started without a port takes the next free one when the first is busy", async () => {
  // the ports the studio tries, in order, as Bandroom's Python names them
  const tried = py.runPython("from bandroom.studio import DEFAULT_PORT\nfrom bandroom.studio.server import PORT_TRIES\n[DEFAULT_PORT, PORT_TRIES]");
  const [first, tries] = tried.toJs();
  tried.destroy();
  const other = net.createServer();
  const held = await new Promise((resolve) => {
    other.once("error", () => resolve(false)); // another program has it already: busy all the same
    other.listen(first, "127.0.0.1", () => resolve(true));
  });
  const { studio, url } = await openStudio([]);
  try {
    const port = Number(new URL(url).port);
    assert.ok(port > first && port < first + tries, url);
    assert.equal((await fetch(new URL("/api/status", url))).status, 200);
  } finally {
    studio.kill("SIGINT");
    if (held) await new Promise((resolve) => other.close(resolve));
  }
});

test("the studio on a port another program listens on fails as a command, and serves nothing", async () => {
  const other = net.createServer();
  await new Promise((resolve, reject) => {
    other.once("error", reject);
    other.listen(0, "127.0.0.1", resolve);
  });
  try {
    const busy = other.address().port;
    const ran = await bandroom(["studio", "--port", String(busy)], env, song);
    assert.equal(ran.status, 1, ran.stderr);
    assert.match(ran.stderr, /PORT_IN_USE/);
    assert.ok(ran.stderr.includes(`127.0.0.1:${busy} (`), ran.stderr); // the port tried, with the system's reason
    assert.doesNotMatch(ran.stdout, /Open http/);
  } finally {
    await new Promise((resolve) => other.close(resolve));
  }
});

test("the host refuses a download its server cuts short, and leaves no file behind", async () => {
  const declared = 1000;
  const server = http.createServer((request, response) => {
    response.writeHead(200, { "content-type": "application/octet-stream", "content-length": String(declared) });
    response.write(Buffer.alloc(declared / 2, 1), () => request.socket.destroy()); // half of it reaches the host, then the connection ends
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const into = await fs.mkdtemp(path.join(folder, "download-"));
  try {
    const url = `http://127.0.0.1:${server.address().port}/Default.sf3`;
    const [kind, why] = await callAsync("download", JSON.stringify({ url, folder: into, name: "Default.sf3", limit: declared }));
    assert.equal(kind, "error", why);
    assert.equal(JSON.parse(why).kind, "network", why);
    assert.deepEqual(await fs.readdir(into), []);
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test("a child no request waits on tells its lines and its end as they come, and one that goes silent is stopped", async () => {
  // as the studio's server runs the singing engine (bandroom/engine/vocal.py), here with Node itself as the child
  const host = (name, args) => {
    const [kind, value] = call(name, JSON.stringify(args));
    assert.equal(kind, "json", value);
    return JSON.parse(value);
  };
  let news = () => {};
  onSessionNews(() => news());
  const toTheEnd = async (script, quiet) => {
    const id = host("session_start", { argv: [process.execPath, "-e", script], quiet });
    const lines = [];
    for (;;) {
      const heard = new Promise((resolve) => { news = resolve; });
      const told = host("session_take", { id });
      lines.push(...told.lines.map((line) => line.trimEnd()));
      if (told.ended) {
        host("session_kill", { id });
        return { ...told, lines };
      }
      await heard;
    }
  };
  // what it says of itself goes to this process's error output, whatever its lines tell
  const write = process.stderr.write;
  let said = "";
  process.stderr.write = (chunk) => Boolean((said += chunk));
  let ended;
  try {
    ended = await toTheEnd("console.error('why'); console.log('one'); setTimeout(() => { console.log('two'); process.exitCode = 3; }, 100)", 60);
  } finally {
    process.stderr.write = write;
  }
  assert.deepEqual([ended.lines, ended.status, ended.failed], [["one", "two"], 3, null]);
  assert.match(said, /why/);
  const silent = await toTheEnd("console.log('one'); setInterval(() => {}, 1000)", 2);
  assert.deepEqual(silent.lines, ["one"]);
  assert.match(silent.failed, /wrote nothing for 2 seconds/);
});

test("listen answers over MCP with the bars' WAV audio after the text that names it, and keeps none of it", async () => {
  const client = await connected();
  try {
    const result = await client.callTool({ name: "listen", arguments: { bars: "1" } });
    const said = told(result);
    assert.deepEqual(result.content.map((item) => [item.type, item.mimeType]), [["text", undefined], ["audio", "audio/wav"]]);
    const audio = Buffer.from(result.content[1].data, "base64");
    const { work } = told(await client.callTool({ name: "join" }));
    assert.deepEqual([audio.length, said.bars, said.work], [said.bytes, "1", work.id]);
    assert.deepEqual([audio.subarray(0, 4).toString("latin1"), audio.subarray(8, 12).toString("latin1")], ["RIFF", "WAVE"]);
    for (const kept of [path.join(song, ".bandroom", "listening"), path.join(song, "exports", "song.wav")]) await assert.rejects(fs.access(kept)); // nothing of it is kept
  } finally {
    await client.close();
  }
});

test("get_voices tells the ways of the built singing engine to say a language, for both types of voice", { skip: ENGINE ? false : "the singing engine is not built" }, async () => {
  const client = await connected(); // what the engine wrote of itself as it was built (engine.json), read as it is
  try {
    const { engine, pronunciation_methods: methods } = told(await client.callTool({ name: "get_voices", arguments: {} }));
    assert.match(engine, /^OpenUtau /);
    assert.deepEqual([...new Set(methods.map(({ voice }) => voice))].sort(), ["diffsinger", "utau"]);
    for (const method of methods) {
      assert.deepEqual(Object.keys(method).sort(), ["data", "dictionary", "language", "method", "voice"]);
      assert.equal(typeof method.dictionary, method.voice === "diffsinger" ? "string" : "object", method.method);
    }
    assert.ok(methods.some(({ data }) => data !== null) && methods.some(({ data }) => data === null));
    // every method that reads Chinese characters names the dictionaries a project supplies for them
    for (const [language, data] of [["ZH", "dict/mandarin"], ["ZH-YUE", "dict/cantonese"]]) {
      const own = methods.filter((method) => method.language === language);
      assert.deepEqual([...new Set(own.map((method) => `${method.voice} ${method.data}`))].sort(), [`diffsinger ${data}`, `utau ${data}`]);
    }
  } finally {
    await client.close();
  }
});

test("sing over MCP waits for a studio page to claim its request, and answers how its render ended", async () => {
  // resources/ has no voicebank: the singing engine refuses the voice, which ends the render the page asks for, and
  // answers the agent
  const main = await singing();
  const client = await connected(song, main);
  const { studio, url } = await openStudio(undefined, main);
  try {
    const { melody } = told(await client.callTool({ name: "get_state", arguments: { detail: "melody", track: "Piano" } }));
    told(await client.callTool({ name: "create_track", arguments: { track: "lead", kind: "vocal", voice: "singer", vocoder: "vocoder" } }));
    told(await client.callTool({ name: "write_lyrics", arguments: {
      track: "lead", text: "la\n", language: "en", marks: [{ from: 0, to: 2, hint: "en/aa" }],
      fit: { track: "Piano", melody, syllables: [[3, [1]]] },
    } }));
    const asking = client.callTool({ name: "sing", arguments: { track: "lead" } });
    // as the page does: a song read names the pending request; the page claims it, then asks for its render
    let read;
    let request;
    for (let looks = 0; request?.state !== "pending"; looks += 1) {
      assert.ok(looks < 60, "No song read named the sing request");
      if (looks) await new Promise((resolve) => setTimeout(resolve, 250));
      read = await (await fetch(new URL("/api/song", url))).json();
      request = read.vocals.find((vocal) => vocal.track === "lead")?.request;
    }
    const post = async (route, body) => {
      const answer = await fetch(new URL(route, url), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ project: read.project, ...body }) });
      return { status: answer.status, data: await answer.json() };
    };
    const { status, data: claimed } = await post("/api/sing/claim", { request: request.id });
    assert.equal(status, 200, JSON.stringify(claimed.error));
    const lead = read.vocals.find((vocal) => vocal.track === "lead");
    assert.deepEqual([claimed.request, claimed.track, claimed.name, claimed.input], [request.id, lead.id, "lead", request.input]);
    const started = await post("/api/sing", { track: claimed.track, input: claimed.input, request: request.id });
    const answered = told(await asking);
    assert.deepEqual([answered.request.id, answered.request.state, answered.request.outcome.outcome], [request.id, "finished", "failed"], JSON.stringify(answered));
    // it read the job and looked for the voice; the studio tells the page the same
    assert.deepEqual([answered.request.outcome.error.code, started.status], ["CANNOT_SING", 200], JSON.stringify(answered));
    assert.match(answered.request.outcome.message, /character\.txt/);
    const { run } = await (await fetch(new URL(`/api/sing?project=${encodeURIComponent(JSON.stringify(read.project))}`, url))).json();
    assert.deepEqual([run.id, run.request, run.outcome], [started.data.run.id, request.id, "failed"]);
    // nothing is kept in the project's cache of a render that ended
    assert.deepEqual((await fs.readdir(path.join(song, ".bandroom", "cache"))).filter((name) => name.startsWith("singing-")), []);
  } finally {
    studio.kill("SIGINT");
    await client.close();
  }
});

test("a queued edit is made on the work its caller had read as it was queued, whatever a call before it reads", async () => {
  // Use the song with its vocal ready to sing. A different client can inspect the reference independently.
  const copy = path.join(folder, "replaced");
  await fs.cp(song, copy, { recursive: true });
  const main = await singing(); // for sing to wait, and not to be refused at once
  const [client, other] = await Promise.all([connected(copy, main), connected(copy, main)]);
  try {
    const edit = { name: "set_song_info", arguments: { title: "Decided before" } }; // valid in every work
    const refused = (result) => assert.equal(result.isError && JSON.parse(result.content[0].text).code, "WORK_REPLACED", result.content[0].text);
    told(await client.callTool({ name: "join" }));
    told(await other.callTool({ name: "create_work", arguments: { file: "Second.bandroom" } }));
    // no studio page is open for this folder, so sing waits; the read and the edit queue behind it
    const asking = client.callTool({ name: "sing", arguments: { track: "lead" } });
    const opening = client.callTool({ name: "open_work", arguments: { file: "Second.bandroom" } });
    const reading = client.callTool({ name: "get_state" });
    const editing = client.callTool(edit);
    await client.ping(); // answered beside the calls: the server has all four, with the first work still in place
    const { work: second } = told(await other.callTool({ name: "open_work", arguments: { file: "Second.bandroom" } }));
    const asked = await asking;
    assert.equal(JSON.parse(asked.content[0].text).code, "SING_NOT_CLAIMED");
    assert.equal(told(await opening).work.id, second.id);
    assert.equal(told(await reading).work, second.id);
    refused(await editing);
    assert.equal(told(await other.callTool({ name: "get_state" })).title, "Second");
    told(await client.callTool(edit)); // the same edit, queued once that read was answered
    assert.equal(told(await other.callTool({ name: "get_state" })).title, "Decided before");
  } finally {
    await Promise.all([client.close(), other.close()]);
  }
});

test("writers in separate processes at the same moment each take the next revision: none lost, none taken twice", async () => {
  // three MCP servers of the project, each a process of its own that has read the work before any of them writes
  const writers = await Promise.all([1, 2, 3].map(() => connected()));
  try {
    for (const writer of writers) told(await writer.callTool({ name: "get_state" }));
    const first = told(await writers[0].callTool({ name: "set_song_info", arguments: { title: "Before the writers" } })).revision;
    const written = await Promise.all(writers.flatMap((writer, n) => [1, 2, 3, 4, 5].map(async (take) => {
      const title = `Writer ${n + 1}, take ${take}`;
      return { title, revision: told(await writer.callTool({ name: "set_song_info", arguments: { title } })).revision };
    })));
    assert.deepEqual(written.map(({ revision }) => revision).sort((a, b) => a - b), written.map((_, at) => first + 1 + at));
    // the song is what the last revision wrote, as another process reads it
    const last = written.find(({ revision }) => revision === first + written.length);
    assert.equal(told(await writers[1].callTool({ name: "get_state" })).title, last.title);
  } finally {
    await Promise.all(writers.map((writer) => writer.close()));
  }
});
