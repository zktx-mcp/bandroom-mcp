# Development

[Getting Started](../README.md#getting-started) · [Project commands](projects.md#commands) · [Composing guide](../bandroom/guide/composing/index.md)

## Build and test

Run these commands from the repository root. Bandroom's Python runs in the Node.js host through Pyodide. The development environment supplies pytest to that same host.

```sh
npm ci
npm run build
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
node tests/pyodide.mjs .venv/lib/python3.11/site-packages
npm run test:node
npm run release:check
```

The Node tests check the protocol, Studio server and operations that wait on the host in `tests/waiting/`. Both workflows use `npm run test:node` to run the two test files sequentially.

## Check a release

[The release check](../scripts/release-check.mjs) compares the version in `package.json` with `server.json`, both plugins, the plugin launcher, the README's npx command and `bandroom/__init__.py`. For a GitHub release it checks the tag and prerelease flag too. It packs the built package into `release/` alongside `server.json`.

[CI](../.github/workflows/ci.yml) runs the checks on pushes and pull requests. Publishing a GitHub release starts the [publish workflow](../.github/workflows/publish.yml). It publishes the checked package to npm using Trusted Publishing with GitHub OIDC. For a stable release, once npm serves the version, the workflow registers the matching `server.json` in the MCP Registry.

## Licenses and engine sources

Bandroom uses the [MIT license](../LICENSE). See the [third-party notices](../THIRD_PARTY_NOTICES.txt) and [license texts](../LICENSES/).

- Studio uses SpessaSynth (Apache-2.0) with fflate (MIT) and stb-vorbis (Apache-2.0). See the [managed engine source and offline verification instructions](../engine/spessasynth_core/README.md) and [vendor notes](../bandroom/studio/static/vendor/README.md) for Bandroom's changes to spessasynth_core 4.4.16.
- The server uses yaml (ISC). Studio uses ONNX Runtime Web (MIT) for singing.
- Python reads MIDI with mido (MIT) and uses packaging (Apache-2.0 or BSD-2-Clause). npm installs Pyodide (MPL-2.0) and other dependencies with their own licenses.
