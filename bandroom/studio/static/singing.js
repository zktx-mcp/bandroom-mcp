// Sing: the lyrics the caption shows (lyrics.js ``studio.lyricsShown``: sung by a track, naming a voice and a vocoder),
// sung by their voicebank here in this page, and kept with the song's work.
//
// The server gives what the line is sung with (``/api/sing``, decided in bandroom/core/singing.py: each phoneme's id
// and frames, each frame's pitch, the speakers, the settings, and each model by its SHA-256) and each model's bytes as
// that answer named them (``/api/sing/model``). This page runs the four models in order with ONNX Runtime Web
// (vendor/onnxruntime-web, loaded from this server when Sing is first pressed, one thread, outside the audio worklet):
// the linguistic model, the variance model (breathiness and tension), the acoustic model (a mel spectrogram) and the
// vocoder (the waveform). Each is given only the inputs it names, and a model that names one this line does not give
// is refused with its name. Then the waveform is sent back with the identity of what was sung (``/api/sing/render``):
// the server makes the request again from the song and the files as they are then and keeps the line only when it is
// that one (its lyrics, notes, tempo, voice, vocoder and every file read for it unchanged), so the one rule of which
// line is this one is the server's. A kept line is the song's from then on: its lane shows it (vocals.js), Play and an
// AI's listening mix it, and a change that makes another line out of the lyrics leaves it kept but no longer played.
// A reply lost is not taken as kept or as not kept. The line shows how long singing took (reading the models and
// running them apart) and the waveform's rate, length and place in the song.

import { api, offer, projectQuery, readAfterWrite, request, showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const singEl = $("lyrics-sing");
const sungEl = $("lyrics-sung");

const RUNTIME = new URL("./vendor/onnxruntime-web/ort.wasm.bundle.min.mjs", import.meta.url);
const WASM = new URL("./vendor/onnxruntime-web/ort-wasm-simd-threaded.wasm", import.meta.url);

let runtime = null; // ONNX Runtime Web, once loaded
let singing = null; // the Sing going on: {project, lyrics, served}
let told = false; // whether the line says what the last Sing did

function onnx() {
  runtime ??= import(RUNTIME.href).then((ort) => {
    ort.env.wasm.numThreads = 1;
    ort.env.wasm.wasmPaths = { wasm: WASM.href };
    return ort;
  }).catch((err) => {
    runtime = null;
    throw err;
  });
  return runtime;
}

function say(text) {
  sungEl.hidden = !text;
  sungEl.textContent = text;
}

// Why Sing cannot be pressed now, or null: the song cannot be worked on, the work kept with it is not known (it could
// not be read, or a write to it has not been read back: app.js ``adoptMutes``), or a line is being sung.
const notSingable = () =>
  studio.readiness() ?? (!studio.mutesKnown ? "What the work keeps cannot be read now. The studio reads it again on its next check." : singing ? "Singing…" : null);

// Sing as it can be pressed now: for the lyrics shown (``notSingable``).
function draw() {
  const shown = studio.lyricsShown;
  singEl.hidden = !shown;
  offer(singEl, notSingable());
  if (!singing && !told) say("");
}

// Samples as the work keeps them: float32, little-endian.
function littleEndian(samples) {
  const view = new DataView(new ArrayBuffer(samples.length * 4));
  samples.forEach((x, i) => view.setFloat32(i * 4, x, true));
  return view.buffer;
}

const seconds = (ms) => (ms / 1000).toFixed(1);
// What a person was told (``changed_from``): that this request, for these lyrics as shown in this project, would be
// sung with other files than those lines of the part were (the evidence the server used). Sing pressed again goes on
// only for that very same telling; another project served, other lyrics or input shown, another request, or other
// lines or files told ask again.
let confirmed = null;
const telling = (shown, asked) => JSON.stringify([shown.project, shown.lyrics, shown.input, asked.identity, asked.changed_from]);

// Inputs: each a tensor, or null where the line has none to give.
function tensors(ort, asked) {
  const T = asked.frames;
  const int64 = (values) => new ort.Tensor("int64", BigInt64Array.from(values, (v) => BigInt(v)), [1, values.length]);
  const frames = (values) => new ort.Tensor("float32", Float32Array.from(values), [1, T]);
  const filled = (value) => new ort.Tensor("float32", new Float32Array(T).fill(value), [1, T]);
  const speaker = (vector) => {
    if (!vector) return null;
    const data = new Float32Array(T * vector.length);
    for (let i = 0; i < T; i++) data.set(vector, i * vector.length);
    return new ort.Tensor("float32", data, [1, T, vector.length]);
  };
  const steps = (n) => new ort.Tensor("int64", BigInt64Array.of(BigInt(n)), []);
  return { int64, frames, filled, speaker, steps };
}

async function sing() {
  const shown = studio.lyricsShown;
  if (!shown || notSingable()) return;
  const query = `${projectQuery(shown.project)}&lyrics=${encodeURIComponent(shown.lyrics)}`;
  const shownInput = `&input=${encodeURIComponent(shown.input)}`; // the sung input shown: Sing asks for it and no other
  singing = { ...shown, served: studio.projectsServed() };
  told = false;
  showError(null, "sing");
  draw();
  const ours = singing;
  const live = () => singing === ours && ours.served === studio.projectsServed();
  const began = performance.now();
  let reading = 0;
  let running = 0;
  try {
    say(`${shown.lyrics}: reading the line…`);
    const asked = await api(`/api/sing?${query}${shownInput}`);
    if (!live()) return; // an answer for a project no longer served tells and sets nothing
    if (asked.changed_from && confirmed !== telling(shown, asked)) {
      // the part's lines of this voice or vocoder were made with other files: say which, and sing with these only when asked again
      confirmed = telling(shown, asked);
      const lines = asked.changed_from.map(({ render, files }) => `line ${render} (${files.join(", ")} changed)`).join("; ");
      say(`${shown.lyrics}: ${lines}: sung with other files of the voice or vocoder ${shown.lyrics} names now. `
        + `Kept lines stay as they are. Sing again to make a line with the files as they are now.`);
      told = true;
      return;
    }
    confirmed = null;
    say(`${shown.lyrics}: loading ONNX Runtime…`);
    const ort = await onnx();
    const make = tensors(ort, asked);

    // One model: its bytes as the answer named them, run on the inputs it names, then let go.
    const run = async (name, given) => {
      if (!live()) throw { code: "SING_STOPPED", message: "Another project is served now" };
      say(`${shown.lyrics}: reading the ${name} model…`);
      const t0 = performance.now();
      const res = await request(`/api/sing/model?${query}&model=${name}&sha256=${asked.models[name].sha256}`, { cache: "no-store" });
      const bytes = new Uint8Array(await res.arrayBuffer());
      const t1 = performance.now();
      reading += t1 - t0;
      say(`${shown.lyrics}: running the ${name} model…`);
      const session = await ort.InferenceSession.create(bytes, { executionProviders: ["wasm"] });
      try {
        const missing = session.inputNames.filter((input) => given[input] == null);
        if (missing.length) throw { code: "CANNOT_SING", message: `The ${name} model takes ${missing.join(", ")}, which this line does not give` };
        const out = await session.run(Object.fromEntries(session.inputNames.map((input) => [input, given[input]])));
        running += performance.now() - t1;
        return (output) => {
          if (!(output in out)) throw { code: "CANNOT_SING", message: `The ${name} model gives ${session.outputNames.join(", ")}, not ${output}` };
          return out[output];
        };
      } finally {
        await session.release();
      }
    };

    const { variance, acoustic } = asked;
    const linguistic = await run("linguistic", {
      tokens: make.int64(variance.tokens), languages: make.int64(variance.languages), ph_dur: make.int64(asked.durations),
    });
    const T = asked.frames;
    const predicted = await run("variance", {
      encoder_out: linguistic("encoder_out"), ph_dur: make.int64(asked.durations), pitch: make.frames(asked.pitch),
      breathiness: make.filled(0), tension: make.filled(0),
      retake: new ort.Tensor("bool", new Uint8Array(T * variance.retake).fill(1), [1, T, variance.retake]),
      spk_embed: make.speaker(variance.speaker), steps: make.steps(variance.steps),
    });
    const mel = await run("acoustic", {
      tokens: make.int64(acoustic.tokens), languages: make.int64(acoustic.languages), durations: make.int64(asked.durations),
      f0: make.frames(asked.f0), breathiness: predicted("breathiness_pred"), tension: predicted("tension_pred"),
      gender: make.filled(acoustic.gender), velocity: make.filled(acoustic.velocity), spk_embed: make.speaker(acoustic.speaker),
      depth: acoustic.depth == null ? null : new ort.Tensor("float32", Float32Array.of(acoustic.depth), []), steps: make.steps(acoustic.steps),
    });
    const waveform = (await run("vocoder", { mel: mel("mel"), f0: make.frames(asked.f0) }))("waveform");
    const elapsed = performance.now() - began;

    // Kept only as the line it was asked for: the server decides that again from the song and the files as they are.
    if (!live()) return;
    say(`${shown.lyrics}: keeping the line…`);
    // the vocoder's output as a line is: one float32 waveform, mono (one axis longer than 1), of the line's samples
    const expected = T * asked.hop;
    const long = waveform.dims.filter((n) => n !== 1);
    if (waveform.type !== "float32" || long.length !== 1 || long[0] !== expected || !(waveform.data instanceof Float32Array))
      throw { code: "CANNOT_SING", message: `The vocoder gave ${waveform.type} of ${waveform.dims.join(" × ")}, not one mono float32 waveform of ${expected} samples`,
              hint: "This vocoder is not one this line can be sung with. Nothing was kept." };
    const samples = waveform.data;
    let kept;
    try {
      kept = await (await request(`/api/sing/render?${query}&identity=${asked.identity}`, {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: littleEndian(samples),
      })).json();
    } catch (err) {
      if (err?.refused && err.code !== "WORK_UNCONFIRMED") throw err; // refused: nothing was kept
      // not known whether it was kept: from now the work read before is no evidence, so nothing is sung or played on it,
      // until a read of this project says its work (app.js ``readAfterWrite``)
      const unread = await readAfterWrite("unconfirmed", shown.project);
      throw { code: "UNCONFIRMED", message: `The sung line of ${shown.lyrics} may have been kept. ${err?.message ?? err}`,
              hint: unread ? `The song could not be read again (${unread.message ?? unread}); Sing and Play wait until it is. The studio reads it again on its next check.`
                : !studio.mutesKnown ? "What the work keeps cannot be read now; Sing and Play wait until the studio reads it."
                : "Its lane's head names the line that plays and when it was kept; check it before singing again." };
    }
    const text = `${shown.lyrics}: ${(samples.length / asked.rate).toFixed(2)} s at ${asked.rate} Hz (${samples.length} samples from ${T} frames of ${asked.hop}; `
      + `in the song from ${asked.seconds.toFixed(3)} s) · sung in ${seconds(elapsed)} s: models read in ${seconds(reading)} s, run in ${seconds(running)} s `
      + `· ONNX Runtime Web ${ort.env.versions?.web ?? ""} · kept as line ${kept.render}`;
    sungEl.title = `What was sung: ${asked.identity}\nThe lyrics' sung input: ${asked.input}\nThe samples: ${kept.sha256}\nWaveform dimensions: ${waveform.dims.join(" × ")}`;
    if (!live()) return;
    told = true;
    say(text);
    const unread = await readAfterWrite("saved", shown.project);
    if (unread)
      showError({ code: "REFRESH_FAILED", message: `The line was kept. Could not read the song again. ${unread.message ?? unread}`,
        hint: "Sing and Play wait until it is read. The studio reads it again on its next check." }, Symbol("refresh"));
    // a read whose work could not be read: the lanes' heads say so, and Sing and Play say why they wait
  } catch (err) {
    if (!live()) return;
    say("");
    showError(err?.code ? err : { code: "SING_FAILED", message: `Singing ${shown.lyrics} failed: ${err?.message ?? err}` }, "sing");
  } finally {
    if (singing === ours) singing = null;
    draw();
  }
}

singEl.addEventListener("click", sing);
document.addEventListener("lyrics-shown", draw);
document.addEventListener("readiness", draw);
document.addEventListener("mutes", draw); // whether the work is known
// Another project is served: what is being sung, what the line says and what the person was told are the one before's.
document.addEventListener("project", () => {
  singing = null;
  told = false;
  confirmed = null;
  showError(null, "sing");
  draw();
});
draw();
