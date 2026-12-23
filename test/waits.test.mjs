// The checks that wait on the host (tests/waiting): each `check_*` coroutine of its modules, awaited in Bandroom's
// Python as the tests load it (tests/python.mjs), so every wait on the host (an engine run, the RMIDI check, the common
// audio output, the clock) runs on this process's event loop as in the product. pytest calls a test synchronously, and
// a synchronous call in Pyodide cannot wait for the host: these are awaited here instead. Run on the built host
// (npm run build; node --test test/).

import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { REPO, callPython, testPython } from "../tests/python.mjs";

const py = await testPython();
await callPython(py, "tests.waiting.harness", "isolated");

const folder = path.join(REPO, "tests", "waiting");
for (const file of fs.readdirSync(folder).filter((name) => name.endsWith(".py") && !["__init__.py", "harness.py"].includes(name)).sort()) {
  const module = `tests.waiting.${file.slice(0, -3)}`;
  const found = py.runPython(`
import importlib, inspect
_module = importlib.import_module(${JSON.stringify(module)})
[[name, getattr(value, "skipped", None) or ""] for name, value in vars(_module).items() if name.startswith("check_") and inspect.iscoroutinefunction(value) and value.__module__ == _module.__name__]
`);
  const checks = found.toJs();
  found.destroy();
  // A check marked skipped (harness.skipped) is reported skipped, with its reason: never run, never counted as passed.
  for (const [name, skipped] of checks) test(`${module}.${name}`, { skip: skipped || false }, () => callPython(py, module, name));
}
