"""Rebuild SpessaSynth Core from pinned archives and compare it to Bandroom's runtime."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[1]
VENDOR = ROOT / "bandroom/studio/static/vendor/spessasynth_core"


def unpack(archive: Path, pin: dict, package: Path) -> None:
    if not archive.is_file():
        raise SystemExit(f"Missing archive: {archive}")
    data = archive.read_bytes()
    if len(data) != pin["bytes"] or hashlib.sha256(data).hexdigest() != pin["sha256"]:
        raise SystemExit(f"Archive does not match archives.json: {archive}")

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            relative = Path(member.name).relative_to("package")
            if not member.isfile() or ".." in relative.parts:
                raise SystemExit(f"Unexpected archive member in {archive}: {member.name}")
            target = package / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)


def build(stage: Path, archives: Path) -> None:
    pins = json.loads((SOURCE / "archives.json").read_bytes())
    for group in pins.values():
        for name, pin in group.items():
            unpack(archives / pin["file"], pin, stage / "node_modules" / name)

    # tsdown uses the package type for file extensions, types to emit declarations
    # and dependencies to leave the studio's import-map entries external.
    package = {
        "private": True,
        "type": "module",
        "types": "dist/index.d.ts",
        "dependencies": {name: pin["version"] for name, pin in pins["runtime"].items()},
    }
    (stage / "package.json").write_text(json.dumps(package), encoding="utf-8")
    shutil.copytree(SOURCE / "src", stage / "src")
    for filename in ("tsconfig.json", "banner.mjs"):
        shutil.copyfile(SOURCE / filename, stage / filename)

    env = dict(PATH=os.environ["PATH"], LANG="C", LC_ALL="C", CI="1", NO_COLOR="1")
    for key in ("HOME", "TMPDIR", "XDG_CACHE_HOME"):
        (stage / key).mkdir()
        env[key] = str(stage / key)
    node = ["node", "--no-global-search-paths"]
    subprocess.run([*node, "node_modules/typescript/bin/tsc", "--project", "src/tsconfig.json",
                    "--noEmit", "--incremental", "--pretty", "false", "--listFiles"],
                   cwd=stage, env=env, check=True)
    subprocess.run([*node, "node_modules/tsdown/dist/run.mjs", "src/index.ts", "--tsconfig",
                    "src/tsconfig.json", "--platform", "neutral", "--sourcemap", "--config", "banner.mjs"],
                   cwd=stage, env=env, check=True)


def javascript(folder: Path) -> dict[Path, bytes]:
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*")
            if p.suffix in {".js", ".mjs", ".cjs"} and p.is_file()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, help="Directory containing the files named in archives.json")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp).resolve()
        build(stage, args.archives)
        output = ROOT / "build"
        output.mkdir(exist_ok=True)
        result = Path(tempfile.mkdtemp(prefix="spessasynth_core-", dir=output))
        shutil.copytree(stage / "dist", result, dirs_exist_ok=True)

    print(f"Build output: {result}")
    for file in sorted(result.rglob("*")):
        if file.is_file():
            print(hashlib.sha256(file.read_bytes()).hexdigest(), file.relative_to(result))

    built, shipped = javascript(result), javascript(VENDOR)
    differences = sorted(name for name in built.keys() | shipped.keys() if built.get(name) != shipped.get(name))
    if differences:
        raise SystemExit("JavaScript differs from vendor: " + ", ".join(map(str, differences)))
    if not built:
        raise SystemExit("No JavaScript files to compare")
    print("All JavaScript files match the vendored Core byte for byte.")


if __name__ == "__main__":
    main()
