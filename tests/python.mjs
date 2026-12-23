// Bandroom's Python for the tests: loaded as the product loads it (dist/python.mjs: its Pyodide, its Python and its
// host), with the real temporary folder and the repository mounted into Pyodide's file system at their own paths, so a
// test and the host see the same files, and the repository's tests package importable. The tests' own Node scripts
// (the independent engine, the song processor's host) run from Python through the module `waiting_host`. Two runners
// use it: tests/pyodide.mjs runs the pytest tests, whose calls are synchronous; test/waits.test.mjs awaits the checks
// that wait on the host (tests/waiting), which a synchronous call cannot await in Pyodide.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

export const REPO = fs.realpathSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), ".."));
const loader = await import(pathToFileURL(path.join(REPO, "dist", "python.mjs")).href);
export const { callPython, copyTree } = loader;

/** A Node script of the tests (its path from the repository's root) run to its end with `input` on its standard input:
 * its status and what it wrote, as JSON text (tests/waiting/harness.py `node`). */
function node(script, input) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(REPO, script)], { stdio: ["pipe", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (data) => (stdout += data));
    child.stderr.setEncoding("utf8").on("data", (data) => (stderr += data));
    child.once("error", reject);
    child.once("close", (status) => resolve(JSON.stringify({ status, stdout, stderr })));
    child.stdin.end(input);
  });
}

/** The interpreter, ready for the tests. */
export async function testPython() {
  const py = await loader.loadPython();
  const temp = fs.realpathSync(os.tmpdir());
  const mounted = [];
  for (const dir of [temp, REPO]) {
    if (mounted.some((outer) => dir === outer || dir.startsWith(`${outer}/`))) continue;
    py.FS.mkdirTree(dir);
    py.FS.mount(py.FS.filesystems.NODEFS, { root: dir }, dir);
    mounted.push(dir);
  }
  py.registerJsModule("waiting_host", { node });
  py.runPython(`
import os, sys
os.environ["TMPDIR"] = ${JSON.stringify(temp)}
sys.path.append(${JSON.stringify(REPO)})
`);
  return py;
}
