// Bandroom's Python, run in Pyodide (CPython built for WebAssembly) inside this Node process: one interpreter per
// process, holding Bandroom's own Python files and the Python packages it uses (vendor/python: mido, and packaging,
// which mido reads its version with) in its in-memory file system, with the host (src/host.mts) registered as the
// module bandroom_host. What Python prints goes to this process's error output, never to its standard output, which an
// MCP server keeps for the protocol.
//
// Python is entered one request at a time (``callPython``): a request that awaits the host (a download, a child
// process) holds the next one back until it is answered, so what Python keeps while it decides a request is never
// another request's, while Node's event loop keeps serving meanwhile.

import fs from "node:fs";
import path from "node:path";
import { loadPyodide, type PyodideInterface } from "pyodide";
import { call, callAsync, initHost, ROOT, stopping } from "./host.mjs";

/** Where Bandroom's Python files are in Pyodide's own file system. */
const APP = "/bandroom";

/** The folder ``from`` on this computer's disk, copied into Pyodide's own file system at ``to``: the files ``keep``
 * takes, in every folder but Python's caches. The tests copy what they load in Pyodide with it too. */
export function copyTree(pyodide: PyodideInterface, from: string, to: string, keep: (name: string) => boolean): void {
  pyodide.FS.mkdirTree(to);
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    if (entry.name === "__pycache__") continue;
    const source = path.join(from, entry.name);
    const target = `${to}/${entry.name}`;
    if (entry.isDirectory()) copyTree(pyodide, source, target, keep);
    else if (entry.isFile() && keep(entry.name)) pyodide.FS.writeFile(target, fs.readFileSync(source));
  }
}

/** The interpreter, ready to import Bandroom's modules. */
export async function loadPython(): Promise<PyodideInterface> {
  await initHost();
  const log = (line: string) => {
    process.stderr.write(`${line}\n`);
  };
  const pyodide = await loadPyodide({ stdout: log, stderr: log });
  copyTree(pyodide, path.join(ROOT, "bandroom"), `${APP}/bandroom`, (name) => name.endsWith(".py"));
  copyTree(pyodide, path.join(ROOT, "vendor", "python"), APP, () => true);
  pyodide.registerJsModule("bandroom_host", { call, call_async: callAsync });
  pyodide.runPython(`import sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, ${JSON.stringify(APP)})`);
  return pyodide;
}

interface PyValue {
  toJs(): unknown;
  destroy(): void;
}

function isPython(value: unknown): value is PyValue {
  return typeof value === "function" || (typeof value === "object" && value !== null && typeof (value as PyValue).destroy === "function");
}

/** A Python value as JavaScript: text, numbers and None as they are (None as undefined); anything else converted
 * (bytes to a Uint8Array, a tuple or a list to an Array), and Python's own released. */
function converted(value: unknown): unknown {
  if (!isPython(value)) return value;
  try {
    return value.toJs();
  } finally {
    value.destroy();
  }
}

let turn: Promise<unknown> = Promise.resolve();

/** ``module.name(...args)`` in Python, its answer as JavaScript (``converted``), awaited when it is a coroutine: one
 * request at a time, in the order asked. Anything Python raises is thrown here as Pyodide's PythonError. */
export function callPython(pyodide: PyodideInterface, module: string, name: string, ...args: unknown[]): Promise<unknown> {
  const run = async (): Promise<unknown> => {
    // Do not start a queued edit when the preceding operation was stopped by MCP shutdown.
    if (module === "bandroom.server" && name !== "analysis_finished") stopping.throwIfAborted();
    const found = pyodide.pyimport(module);
    const fn = found[name];
    try {
      const out: unknown = fn(...args);
      if (isPython(out) && typeof (out as { then?: unknown }).then === "function") {
        try {
          return converted(await (out as unknown as PromiseLike<unknown>));
        } finally {
          out.destroy();
        }
      }
      return converted(out);
    } finally {
      fn.destroy();
      found.destroy();
    }
  };
  const done = turn.then(run, run);
  turn = done.then(() => undefined, () => undefined);
  return done;
}
