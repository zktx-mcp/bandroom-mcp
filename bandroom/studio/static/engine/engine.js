// Loads the studio's audio worklet (worklet.js) over the vendored engine files, unchanged: one copy of the engine,
// the same spessasynth_core file the server's engine run loads.
//
// An audio worklet takes no import map. So each module the worklet needs is loaded here and, when its leading import
// lines name other files, given to the worklet as a copy whose import lines name the addresses those files are
// loaded from: a bare name as the page's import map gives it (the one map, vendor/imports.json), a relative one from
// the module's own address. Nothing else in a file changes; a file without imports is loaded from its own address.

const imports = JSON.parse(document.querySelector('script[type="importmap"]').textContent).imports;
const loaded = new Map(); // a module's address -> the address the worklet loads it from

async function text(address) {
  const res = await fetch(address);
  if (!res.ok) throw { code: "ENGINE_MISSING", message: `The sound engine's file ${address} could not be loaded (${res.status})` };
  return res.text();
}

function forWorklet(address) {
  if (!loaded.has(address)) {
    loaded.set(address, (async () => {
      const lines = (await text(address)).split("\n");
      let pointed = false;
      for (let i = 0; i < lines.length; i++) {
        if (lines[i].startsWith("//") || !lines[i].trim()) continue; // comments before the imports
        const line = lines[i].match(/^(import\s.*\sfrom\s*")([^"]+)(";?)$/);
        if (!line) {
          if (lines[i].startsWith("import")) throw { code: "ENGINE_MISSING", message: `Cannot read import line ${i + 1} of ${address}` };
          break; // past the imports
        }
        const name = line[2];
        const target = name in imports ? new URL(imports[name], location.href).href : name.startsWith(".") ? new URL(name, address).href : null;
        if (!target) throw { code: "ENGINE_MISSING", message: `${address} imports ${name}, which the import map does not name` };
        lines[i] = line[1] + (await forWorklet(target)) + line[3];
        pointed = true;
      }
      return pointed ? URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/javascript" })) : address;
    })());
  }
  return loaded.get(address);
}

// The address to give audioWorklet.addModule.
export const workletModule = () => forWorklet(new URL("/static/engine/worklet.js", location.href).href);

// The song processor's name, as worklet.js registers it.
export const SONG_PROCESSOR = "bandroom-song";
