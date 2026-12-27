// Which singing engine is this computer's: the system as .NET names it, which is the folder of its build in dist/, and
// the engine's program there. Used by the build (build.mjs) and by the host (src/host.mts), so both mean the same.
const OS = { darwin: "osx", win32: "win" };

export const SYSTEM = `${OS[process.platform] ?? process.platform}-${process.arch}`;
export const PROGRAM = process.platform === "win32" ? "Bandroom.Vocal.exe" : "Bandroom.Vocal";

// The systems a release brings the engine for: build.mjs builds all of them, and the release check refuses a package
// without one of them.
export const RELEASED = ["linux-x64", "osx-arm64", "win-x64"];
