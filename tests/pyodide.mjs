// Runs Bandroom's Python tests under Pyodide in this Node process, with the product's own loader and host
// (tests/python.mjs): every input and output a test reaches goes through the Node host, as it does in the product.
// pytest comes from the development environment. The checks that wait on the host are not pytest's: test/waits.test.mjs
// awaits them.
// Usage: node tests/pyodide.mjs <python site-packages dir> [pytest arguments]
import fs from "node:fs";
import path from "node:path";
import { REPO, copyTree, testPython } from "./python.mjs";

const [sitePackages, ...args] = process.argv.slice(2);
if (!sitePackages) {
  console.error("Usage: node tests/pyodide.mjs <python site-packages dir> [pytest arguments]");
  process.exit(2);
}
const py = await testPython();
py.setStdout({ batched: (line) => process.stdout.write(`${line}\n`) });
py.setStderr({ batched: (line) => process.stderr.write(`${line}\n`) });

const PACKAGES = "/test-packages";
py.FS.mkdirTree(PACKAGES);
for (const name of fs.readdirSync(sitePackages)) {
  if (!/^(_pytest|pytest|pluggy|iniconfig|pygments)([-.].*)?$|^py\.py$/.test(name)) continue;
  const source = path.join(sitePackages, name);
  if (fs.statSync(source).isDirectory()) copyTree(py, source, `${PACKAGES}/${name}`, () => true);
  else py.FS.writeFile(`${PACKAGES}/${name}`, fs.readFileSync(source));
}

// Pyodide starts with an environment of its own: the one variable the tests read from the command line is handed on
const code = py.runPython(`
import os, sys
os.environ["BANDROOM_UPDATE_GOLDEN"] = ${JSON.stringify(process.env.BANDROOM_UPDATE_GOLDEN ?? "")}
sys.path.insert(0, ${JSON.stringify(PACKAGES)})
os.chdir(${JSON.stringify(REPO)})
import pytest
int(pytest.main(${JSON.stringify(["-p", "no:cacheprovider", "-p", "no:faulthandler", "--capture=sys", ...args])}))
`);
process.exitCode = Number(code);
