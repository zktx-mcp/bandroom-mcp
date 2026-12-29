// Which singing engine is this computer's: the system as .NET names it, which is the folder of its build in dist/, and
// the engine's program there. Used by the build (build.mjs), the host (src/engine.mts) and the scripts that pack and check
// the archives, so all mean the same.
const OS = { darwin: "osx", win32: "win" };

/** The engine's program in the build for `system`. */
export const programOf = (system) => (system.startsWith("win-") ? "Bandroom.Vocal.exe" : "Bandroom.Vocal");

export const SYSTEM = `${OS[process.platform] ?? process.platform}-${process.arch}`;
export const PROGRAM = programOf(SYSTEM);

// The systems a release has the engine for, an archive each: build.mjs builds all of them, and the release check refuses
// a release without one of them.
export const RELEASED = ["linux-x64", "osx-arm64", "win-x64"];
