// One process of an installed Bandroom's engine code (src/engine.mts), as test/installed.mjs starts it: the package's
// folder and, to fetch its singing engine as a starting MCP server does, "prepare". It writes how the engine is then.
import path from "node:path";
import { pathToFileURL } from "node:url";

const [root, prepare] = process.argv.slice(2);
const own = (...parts) => import(pathToFileURL(path.join(root, ...parts)).href);
const { prepareVocalEngine, vocalEngine } = await own("dist", "engine.mjs");
const which = await own("engine", "vocal", "system.mjs");
if (prepare !== undefined) {
  process.stdout.write("\n"); // it begins
  await prepareVocalEngine(root, which, new AbortController().signal);
}
process.stdout.write(JSON.stringify(vocalEngine(root, which)));
