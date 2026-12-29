#!/usr/bin/env node
// The `bandroom-mcp` command: Bandroom's Python runs the command (bandroom/cli.py main) with what it prints going to this
// process's own output and error output. `bandroom-mcp` (no command) and `bandroom-mcp studio` return once their server is set up, and
// it is served from here (src/mcp.mts, src/studio.mts); from then on what Python prints goes to the error output, so an
// MCP server's standard output carries protocol messages only.

import fs from "node:fs";
import { prepareEngine, served } from "./host.mjs";
import { serveMcp } from "./mcp.mjs";
import { callPython, loadPython } from "./python.mjs";
import { serveStudio } from "./studio.mjs";

function to(fd: number): { write: (buffer: Uint8Array) => number } {
  return {
    write: (buffer) => {
      for (let at = 0; at < buffer.length;) at += fs.writeSync(fd, buffer, at, buffer.length - at);
      return buffer.length;
    },
  };
}

async function main(): Promise<void> {
  const pyodide = await loadPython();
  pyodide.setStdout(to(1));
  pyodide.setStderr(to(2));
  const argv = pyodide.toPy(process.argv.slice(2));
  let status: number;
  try {
    status = (await callPython(pyodide, "bandroom.cli", "main", argv)) as number;
  } finally {
    argv.destroy();
    pyodide.runPython("import sys\nsys.stdout.flush()\nsys.stderr.flush()"); // all the command printed, before anything else is
  }
  const serving = served();
  if (status !== 0 || serving === null) {
    process.exitCode = status;
    return;
  }
  if (serving.kind === "mcp") {
    pyodide.setStdout(to(2));
    const closed = new AbortController();
    await serveMcp(pyodide, serving.settings, () => closed.abort());
    void prepareEngine(closed.signal); // beside the calls it serves already, and no longer than it serves them
  } else if (serving.kind === "studio") {
    await serveStudio(pyodide, serving.settings);
  } else {
    throw new Error(`Nothing serves ${serving.kind}`);
  }
}

main().catch((error: unknown) => {
  process.stderr.write(`${error instanceof Error ? error.stack ?? error.message : String(error)}\n`);
  process.exitCode = 1;
});
