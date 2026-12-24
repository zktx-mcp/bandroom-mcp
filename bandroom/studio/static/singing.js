// Sing: the vocal track focused, as the caption shows it (lyrics.js ``studio.lyricsShown``: it needs nothing more,
// core.vocals), the vocal tracks the person chose to render before Play, or the vocal track of an agent's sing request
// this page claimed, each by its id, rendered whole by its voicebank here in this page and kept with the song's work.
// Every Sing renders, the same words included. Nothing else renders: an edit, an AI listening or a WAV export never does.
//
// The server gives the track's render request and the render it keeps (``/api/sing``, decided in
// bandroom/core/singing.py: each phrase's phonemes by id, its groups and frames, its notes, the speakers, the settings,
// each model by its SHA-256, the request's ``identity``, and ``render``), each model's bytes as that
// answer named them (``/api/sing/model``, read once for a render), and each phrase's next step from what its models
// predicted (``POST /api/sing/phrases``: the frames of each phoneme, then each frame's pitch). This page runs the
// models with ONNX Runtime Web (vendor/onnxruntime-web, loaded from this server when a render first starts, one thread,
// in the runtime's own Web Worker, its proxy, so the page goes on drawing and checking the song while the models run)
// on every phrase of the part (the phrases are how the models are run, not what is kept),
// each model once for all the phrases it is run on, in order: the voicebank's duration models (only for phrases that
// need them), its pitch models (when it has them), then its linguistic and variance models (breathiness and tension,
// when it has them), the acoustic model (a mel spectrogram) and the vocoder (the waveform). Each is given only the
// inputs it names, and a model that names one a phrase does not give (language ids, note rests, breathiness or tension
// the request has none of) is refused with its name. Each waveform is cut as the
// server says (``crop``), and all of them are sent back together with what was predicted (``/api/sing/render``): the
// server makes the request again from the song and the files as they are then and keeps the part's one waveform only
// when it is that request. The render is the song's from then on: its lane shows it (vocals.js), Play, an AI's
// listening and the WAV file mix it, whatever changes after it, until the next render takes its place. A reply lost is not taken as
// kept or as not kept. While it renders, one dialog holds the page (``hold``, below) and shows each step as it goes;
// the line then says how long rendering took (reading the models and running them apart) and what was rendered.
//
// One render at a time, and one sing request at a time: taking a request (``POST /api/sing/claim``: the server decides
// whether it may) takes ``singing`` as a render does, from before the claim is asked, so a person's Sing waits for it, and
// the page renders the vocal track the request names, as asked, whatever the caption shows; it tells how it ended when
// no render was kept (``POST /api/sing/outcome``). A pending request is looked for with every song read (the first one,
// read before this module runs, included) and whenever the page can render again. Files changed since the track was
// rendered are never confirmed for a request: the page says so, names the track the person would show and Sing,
// finishes the request with that, and waits for the person.

import { api, muteWhy, offer, projectQuery, readAfterWrite, request, showError, studio, vocalWithId } from "./app.js";
import { NEEDS } from "./vocals.js";

const $ = (id) => document.getElementById(id);
const singEl = $("lyrics-sing");
const sungEl = $("lyrics-sung");

const RUNTIME = new URL("./vendor/onnxruntime-web/ort.wasm.bundle.min.mjs", import.meta.url);
const WASM = new URL("./vendor/onnxruntime-web/ort-wasm-simd-threaded.wasm", import.meta.url);

let runtime = null; // ONNX Runtime Web, once loaded
let singing = null; // the render going on, or the sing request being taken: {project, track, name, served, request, taking}
let told = false; // whether the line says what the last render did
let choosing = false; // whether the parts chosen before Play are being rendered (``studio.beforePlay``)

// The runtime as every render runs it: one thread, in its proxy worker (set before any session is made). The proxy
// moves what it is given to that worker: a model's bytes and each input's buffer are given once and not read again.
function onnx() {
  runtime ??= import(RUNTIME.href).then((ort) => {
    ort.env.wasm.numThreads = 1;
    ort.env.wasm.wasmPaths = { wasm: WASM.href };
    ort.env.wasm.proxy = true;
    return ort;
  }).catch((err) => {
    runtime = null;
    throw err;
  });
  return runtime;
}

// What a render did, or why it does not render: on the line, and in the choice before Play while that renders (what it
// last said stays there when a part is not rendered).
function say(text) {
  sungEl.hidden = !text;
  sungEl.textContent = text;
  if (choosing && text) $("render-status").textContent = text;
}

// While a render goes on, whichever started it (Sing, Render and play, an agent's request this page took): one dialog
// holds the whole page from the render's first step after its checks to the render kept or failed, and across all the
// parts Render and play renders. It shows only which part renders, its step, the phrases that step has run and how long
// the whole has taken, and offers nothing: no control, and Esc does not close it; any other dialog open under it is out
// of sight meanwhile (studio.css), as it was left. Each render, and Render and play, holds it while it goes on
// (``hold``) and lets it go when it ends (``release``); it closes when the last lets go. As it opens, the page is told
// ("rendering"): a gesture pressed before ends there, as each one's own cancel ends it, with nothing saved.
const holding = $("sing-progress");
const barEl = $("sing-progress-bar");
let holds = 0;
let since = 0; // when the dialog opened
let ticking = null;
function tick() {
  const s = Math.floor((performance.now() - since) / 1000);
  $("sing-progress-elapsed").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} so far`;
}
function hold() {
  if (holds++) return;
  since = performance.now();
  $("sing-progress-step").textContent = "";
  barEl.removeAttribute("value");
  tick();
  ticking = setInterval(tick, 1000);
  document.dispatchEvent(new CustomEvent("rendering"));
  holding.showModal();
}
function release() {
  if (--holds) return;
  clearInterval(ticking);
  ticking = null;
  holding.close();
}
holding.addEventListener("cancel", (e) => e.preventDefault());

// Each model's step, as a creator reads it.
const STEPS = {
  duration_linguistic: "Reading the words for timing",
  duration: "Timing the syllables",
  pitch_linguistic: "Reading the words for pitch",
  pitch: "Shaping the pitch",
  linguistic: "Reading the words for expression",
  variance: "Adding breath and tension",
  acoustic: "Making the voice",
  vocoder: "Making the sound",
};
// The step of the render of the lyrics `who` names: in the dialog while it holds the page, with the phrases the step has
// run (`progress`: {done, total}) when it runs phrases; on the line while nothing holds it (the checks before a render).
function step(who, text, progress) {
  if (!holds) return say(`${who}: ${text}…`);
  $("sing-progress-step").textContent = progress ? `${text}: ${progress.done} of ${plural(progress.total, "phrase")}` : `${text}…`;
  if (progress) Object.assign(barEl, { max: progress.total, value: progress.done });
  else barEl.removeAttribute("value"); // a step that runs no phrases: it shows going on, not how far
}

// Why Sing cannot be pressed now, or null: the song cannot be worked on, the work kept with it is not known (it could
// not be read, or a write to it has not been read back: app.js ``adoptMutes``), or a render is going on or a sing
// request is being taken.
const notSingable = () =>
  studio.readiness() ?? (!studio.mutesKnown ? "What the work keeps cannot be read now. The studio reads it again on its next check."
    : singing?.taking ? `Taking sing request ${singing.request}…` : singing ? `Rendering ${singing.name}…` : null);

// Sing as it can be pressed now: for the vocal track shown (``notSingable``); and the choice before Play, while it is open.
function draw() {
  const shown = studio.lyricsShown;
  singEl.hidden = !shown;
  singEl.textContent = shown ? `Sing ${shown.name}` : "Sing"; // the vocal track it renders, which two on one guide tell apart
  offer(singEl, notSingable());
  if (!singing && !told) say("");
  redecide();
}

// Samples as the work keeps them: float32, little-endian.
function littleEndian(samples) {
  const view = new DataView(new ArrayBuffer(samples.length * 4));
  samples.forEach((x, i) => view.setFloat32(i * 4, x, true));
  return new Uint8Array(view.buffer);
}

const seconds = (ms) => (ms / 1000).toFixed(1);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
// What a person was told (``changed_from``): that this render request, for this vocal track as shown in this project,
// would be made with other files than the track was rendered with for the same voice, vocoder or lexicon, without a
// model it had or with one it lacked (the evidence the server used). Rendering it again goes on only for that very same
// telling; another project served, another track or input, another request, or other files told ask again. A sing
// request never confirms it.
let confirmed = null;
const telling = (shown, asked) => JSON.stringify([shown.project, shown.track, shown.input, asked.identity, asked.changed_from]);

// Inputs: each a tensor, or null where a phrase has none to give; `n` is how many tokens or frames it spans.
function tensors(ort) {
  const int64 = (values) => values == null ? null : new ort.Tensor("int64", BigInt64Array.from(values, (v) => BigInt(v)), [1, values.length]);
  const flags = (values) => values == null ? null : new ort.Tensor("bool", Uint8Array.from(values, (v) => (v ? 1 : 0)), [1, values.length]);
  const floats = (values) => new ort.Tensor("float32", Float32Array.from(values), [1, values.length]);
  const filled = (value, n) => new ort.Tensor("float32", new Float32Array(n).fill(value), [1, n]);
  const all = (n, k) => new ort.Tensor("bool", new Uint8Array(n * (k ?? 1)).fill(1), k == null ? [1, n] : [1, n, k]);
  const speaker = (vector, n) => {
    if (!vector) return null;
    const data = new Float32Array(n * vector.length);
    for (let i = 0; i < n; i++) data.set(vector, i * vector.length);
    return new ort.Tensor("float32", data, [1, n, vector.length]);
  };
  const steps = (n) => new ort.Tensor("int64", BigInt64Array.of(BigInt(n)), []);
  const scalar = (x) => new ort.Tensor("float32", Float32Array.of(x), []);
  return { int64, flags, floats, filled, all, speaker, steps, scalar };
}
// A model's output as plain numbers, as the server takes what was predicted.
const numbers = (tensor) => Array.from(tensor.data, Number);

// How a sing request this page claimed ended when nothing was kept for it, kept for the agent that asked.
async function finish(target, request, outcome, message) {
  try {
    await api("/api/sing/outcome", { project: target.project, request, outcome, message: message.slice(0, 2000) });
  } catch (err) {
    showError({ code: err?.code ?? "SING_FAILED", message: `How sing request ${request} ended could not be kept. ${err?.message ?? err}`,
                hint: `The track's head names its newest request: this one while it names request ${request}.` }, Symbol("request"));
  }
}

// The person's render of the vocal track `target` names ({project, track: its id, name, input}: the caption's, or a
// track chosen to render before Play): true once its render is kept; false otherwise (the line says why).
async function sing(target = studio.lyricsShown) {
  if (!target || notSingable()) return false;
  singing = { ...target, served: studio.projectsServed(), request: null };
  return render(target, null);
}

// Render the vocal track `target` names whole, while this page holds ``singing`` for it (``sing``, ``claim``);
// `claimed`: the id of the sing request this page claimed for it. True once its render is kept.
// `target.of`: which of the tracks Render and play renders it is ("2 of 3").
async function render(target, claimed) {
  const ours = singing;
  const query = `${projectQuery(target.project)}&track=${target.track}`;
  const asking = claimed ? `&request=${claimed}` : "";
  told = false;
  showError(null, "sing");
  draw();
  const live = () => singing === ours && ours.served === studio.projectsServed();
  const who = claimed ? `${target.name} (sing request ${claimed})` : target.name;
  $("sing-progress-title").textContent = `Rendering ${who}${target.of ? ` (${target.of})` : ""}`;
  const began = performance.now();
  let reading = 0;
  let running = 0;
  let sent = false; // whether the render was sent to be kept: then the keep itself finishes a request, or is unknown
  let held = false; // whether this render holds the page (``hold``)
  try {
    step(who, "Reading the lyrics and voice files");
    // the track as shown (or as asked for): rendered as that and nothing else
    const asked = await api(`/api/sing?${query}&input=${encodeURIComponent(target.input)}${asking}`);
    if (!live()) return false; // an answer for a project no longer served tells and sets nothing
    if (asked.changed_from && (claimed || confirmed !== telling(target, asked))) {
      // the track was rendered with other files for this voice, vocoder or lexicon, or a model it no longer has: say
      // which, and render with these only when the person asks again
      const text = `${target.name} would be rendered with other files than it was rendered with before: ${asked.changed_from.join(", ")}`;
      const stays = asked.render ? ` Render ${asked.render} stays as it is.` : "";
      told = true;
      confirmed = telling(target, asked); // what the person sees on the line now, which their next render of it confirms
      if (claimed) {
        say(`${who}: ${text}.${stays} To render with the files as they are now, show ${target.name} in the caption and press Sing.`);
        await finish(target, claimed, "confirmation_needed",
          `${text}. Only the person confirms rendering with them: they show ${target.name} in the studio's caption and press Sing.`);
        return false;
      }
      say(`${who}: ${text}.${stays} Render it again to render with the files as they are now.`);
      return false;
    }
    confirmed = null;
    hold();
    held = true;
    say(""); // the line, under the dialog, says what the render did once it is done
    const todo = asked.phrases; // every phrase: the track is rendered whole
    step(who, "Starting the singing engine");
    const ort = await onnx();
    const make = tensors(ort);

    // One model, run on each of `phrases` (its inputs from `given(phrase, i)`: only those it names), then let go: its
    // outputs, phrase by phrase. Each model runs once in a render, so its bytes, as the answer named them, are read
    // once and given to the runtime's worker once; every input is made for its run or is an output of an earlier
    // model given to this one only.
    const runAll = async (name, phrases, given) => {
      if (!live()) throw { code: "SING_STOPPED", message: "Another project is served now" };
      const label = STEPS[name];
      step(who, `${label}: loading`);
      const t0 = performance.now();
      const res = await request(`/api/sing/model?${query}&model=${name}&sha256=${asked.models[name].sha256}`, { cache: "no-store" });
      const bytes = new Uint8Array(await res.arrayBuffer());
      const t1 = performance.now();
      reading += t1 - t0;
      step(who, label, { done: 0, total: phrases.length });
      const session = await ort.InferenceSession.create(bytes, { executionProviders: ["wasm"] });
      try {
        const outs = [];
        for (const [i, phrase] of phrases.entries()) {
          if (!live()) throw { code: "SING_STOPPED", message: "Another project is served now" };
          const feeds = given(phrase, i);
          const missing = session.inputNames.filter((input) => feeds[input] == null);
          if (missing.length) throw { code: "CANNOT_SING", message: `The ${name} model takes ${missing.join(", ")}, which phrase ${phrase.phrase} does not give` };
          const out = await session.run(Object.fromEntries(session.inputNames.map((input) => [input, feeds[input]])));
          outs.push((output) => {
            if (!(output in out)) throw { code: "CANNOT_SING", message: `The ${name} model gives ${session.outputNames.join(", ")}, not ${output}` };
            return out[output];
          });
          step(who, label, { done: i + 1, total: phrases.length });
        }
        running += performance.now() - t1;
        return outs;
      } finally {
        await session.release();
      }
    };
    // What the models predicted for each phrase ({durations, pitch}), and each phrase's next step as the server makes it
    // from that, for the request with the identity the page renders (by the phrase's number in it).
    const predicted = new Map(todo.map((p) => [p.phrase, {}]));
    const stepped = async () => {
      const answer = await api(`/api/sing/phrases?${query}`, { identity: asked.identity, phrases: todo.map((p) => predicted.get(p.phrase)) });
      return new Map(answer.phrases.map((p) => [p.phrase, p]));
    };
    const { speakers } = asked;

    // the frames of each phoneme, for the phrases that say more than one phoneme on a note or before their first
    const timed = todo.filter((p) => p.duration);
    if (timed.length) {
      const encoded = await runAll("duration_linguistic", timed, (p) => ({
        tokens: make.int64(p.duration.tokens), languages: make.int64(p.duration.languages),
        word_div: make.int64(p.duration.word_div), word_dur: make.int64(p.duration.word_dur),
      }));
      const spans = await runAll("duration", timed, (p, i) => ({
        encoder_out: encoded[i]("encoder_out"), x_masks: encoded[i]("x_masks"), ph_midi: make.int64(p.duration.ph_midi),
        spk_embed: make.speaker(speakers.duration, p.duration.tokens.length),
      }));
      timed.forEach((p, i) => { predicted.get(p.phrase).durations = numbers(spans[i]("ph_dur_pred")); });
    }
    let next = await stepped();
    if (!live()) return false;
    // the pitch of each frame, when the voicebank predicts it
    const pitched = todo.filter((p) => next.get(p.phrase).next === "pitch");
    if (pitched.length) {
      const encoded = await runAll("pitch_linguistic", pitched, (p) => ({
        tokens: make.int64(p.pitch.tokens), languages: make.int64(p.pitch.languages), ph_dur: make.int64(next.get(p.phrase).durations),
      }));
      const curves = await runAll("pitch", pitched, (p, i) => {
        const s = next.get(p.phrase);
        return {
          encoder_out: encoded[i]("encoder_out"), ph_dur: make.int64(s.durations), note_midi: make.floats(s.note_midi), note_dur: make.int64(s.note_dur),
          note_rest: make.flags(s.note_rest), pitch: make.filled(p.pitch.start, s.frames), expr: make.filled(p.pitch.expr, s.frames), retake: make.all(s.frames),
          spk_embed: make.speaker(speakers.pitch, s.frames), steps: make.steps(p.pitch.steps),
        };
      });
      pitched.forEach((p, i) => { predicted.get(p.phrase).pitch = numbers(curves[i]("pitch_pred")); });
      next = await stepped();
      if (!live()) return false;
    }
    // then the waveform: what each phrase's final step gives
    const final = (p) => next.get(p.phrase);
    // breathiness and tension, when the voicebank has a variance model
    const expressed = todo.filter((p) => p.variance);
    const varied = new Map();
    if (expressed.length) {
      const linguistic = await runAll("linguistic", expressed, (p) => ({
        tokens: make.int64(p.variance.tokens), languages: make.int64(p.variance.languages), ph_dur: make.int64(final(p).durations),
      }));
      const outs = await runAll("variance", expressed, (p, i) => {
        const s = final(p);
        return {
          encoder_out: linguistic[i]("encoder_out"), ph_dur: make.int64(s.durations), pitch: make.floats(s.pitch),
          breathiness: make.filled(0, s.frames), tension: make.filled(0, s.frames), retake: make.all(s.frames, p.variance.retake),
          spk_embed: make.speaker(speakers.variance, s.frames), steps: make.steps(p.variance.steps),
        };
      });
      expressed.forEach((p, i) => varied.set(p.phrase, outs[i]));
    }
    const mels = await runAll("acoustic", todo, (p) => {
      const s = final(p);
      const v = varied.get(p.phrase);
      return {
        tokens: make.int64(p.acoustic.tokens), languages: make.int64(p.acoustic.languages), durations: make.int64(s.durations),
        f0: make.floats(s.f0), breathiness: v ? v("breathiness_pred") : null, tension: v ? v("tension_pred") : null,
        gender: make.filled(p.acoustic.gender, s.frames), velocity: make.filled(p.acoustic.velocity, s.frames),
        spk_embed: make.speaker(speakers.acoustic, s.frames), depth: p.acoustic.depth == null ? null : make.scalar(p.acoustic.depth),
        steps: make.steps(p.acoustic.steps),
      };
    });
    const waves = await runAll("vocoder", todo, (p, i) => ({ mel: mels[i]("mel"), f0: make.floats(final(p).f0) }));
    const elapsed = performance.now() - began;

    // Kept only as the request asked for: the server makes it again from the song and the files as they are.
    if (!live()) return false;
    // the vocoder's output of a phrase is one float32 waveform, mono (one axis longer than 1), of its frames' samples,
    // cut where the server says: the context before and after it is not kept, and nothing is moved
    const cut = todo.map((p, i) => {
      const s = final(p);
      const waveform = waves[i]("waveform");
      const expected = s.frames * asked.hop;
      const long = waveform.dims.filter((n) => n !== 1);
      if (waveform.type !== "float32" || long.length !== 1 || long[0] !== expected || !(waveform.data instanceof Float32Array))
        throw { code: "CANNOT_SING", message: `The vocoder gave ${waveform.type} of ${waveform.dims.join(" × ")} for phrase ${p.phrase}, not one mono float32 `
                + `waveform of ${expected} samples`, hint: "This vocoder is not one this track can be sung with. Nothing was kept." };
      return waveform.data.subarray(s.crop.offset * asked.hop, (s.crop.offset + s.crop.frames) * asked.hop);
    });
    step(who, "Saving the render");
    const parts = cut.map(littleEndian);
    const header = JSON.stringify({
      identity: asked.identity,
      phrases: todo.map((p, i) => ({ ...predicted.get(p.phrase), bytes: parts[i].byteLength })),
    });
    let kept;
    try {
      sent = true;
      kept = await (await request(`/api/sing/render?${query}${asking}`, {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: new Blob([header, "\n", ...parts]),
      })).json();
    } catch (err) {
      if (err?.refused && err.code !== "WORK_UNCONFIRMED") {
        sent = false; // refused: nothing was kept
        throw err;
      }
      // not known whether it was kept: from now the work read before is no evidence, so nothing is sung or played on it,
      // until a read of this project says its work (app.js ``readAfterWrite``)
      const unread = await readAfterWrite("unconfirmed", target.project);
      throw { code: "UNCONFIRMED", message: `The render of ${target.name} may have been kept. ${err?.message ?? err}`,
              hint: unread ? `The song could not be read again (${unread.message ?? unread}); Sing and Play wait until it is. The studio reads it again on its next check.`
                : !studio.mutesKnown ? "What the work keeps cannot be read now; Sing and Play wait until the studio reads it."
                : "Its head names the render that plays and when it was kept; check it before rendering again." };
    }
    const length = cut.reduce((n, samples) => n + samples.length, 0);
    const text = `${who}: rendered whole, ${plural(todo.length, "phrase")} sung, ${(length / asked.rate).toFixed(2)} s of voice at ${asked.rate} Hz `
      + `· rendered in ${seconds(elapsed)} s: models read in ${seconds(reading)} s, run in ${seconds(running)} s `
      + `· ONNX Runtime Web ${ort.env.versions?.web ?? ""} · kept as render ${kept.render}`;
    sungEl.title = `Durations: ${asked.predict.duration}\nPitch: ${asked.predict.pitch}\nBreathiness and tension: ${asked.predict.variance}\nThe render request: ${asked.identity}\nThe track's input: ${asked.input}`;
    if (!live()) return false;
    told = true;
    say(text);
    const unread = await readAfterWrite("saved", target.project);
    if (unread)
      showError({ code: "REFRESH_FAILED", message: `The render was kept. Could not read the song again. ${unread.message ?? unread}`,
        hint: "Sing and Play wait until it is read. The studio reads it again on its next check." }, Symbol("refresh"));
    // a read whose work could not be read: the lanes' heads say so, and Sing and Play say why they wait
    return true;
  } catch (err) {
    // a request is told how it ended unless the keep itself told it, or whether it did is not known
    if (claimed && !sent && ours.served === studio.projectsServed()) await finish(target, claimed, "failed", `${err?.code ?? "SING_FAILED"}: ${err?.message ?? err}`);
    if (!live()) return false;
    const failure = err?.code ? err : { code: "SING_FAILED", message: `Rendering ${target.name} failed: ${err?.message ?? err}` };
    say("");
    showError(failure, "sing");
    if (choosing) $("render-status").textContent = `${failure.code}: ${failure.message}${failure.hint ? ` — ${failure.hint}` : ""}`;
    return false;
  } finally {
    if (held) release();
    if (singing === ours) singing = null;
    draw();
    claim(); // a pending request waits for the page to be free
  }
}

// An agent's sing request the song shows pending: taken once by this page, when it can render and no render holds the
// page (``holds``: any render, or the parts chosen before Play, until it ends, also one of a project no longer served),
// then rendered. The page is held from before the claim is asked (``singing``, ``taking``), so nothing else renders
// meanwhile. The server decides whether it may be taken (``POST /api/sing/claim``); one another page took, or too old
// to take, is left alone.
const claims = new Set(); // the requests this page asked to claim, by project and id: each once
async function claim() {
  const song = studio.song;
  if (!song || singing || holds || notSingable()) return;
  const project = JSON.stringify(song.project);
  const asked = (song.vocals ?? []).map((v) => v.request).find((r) => r?.state === "pending" && !claims.has(`${project}|${r.id}`));
  if (!asked) return;
  claims.add(`${project}|${asked.id}`);
  const ours = { project: song.project, track: null, name: null, served: studio.projectsServed(), request: asked.id, taking: true };
  singing = ours;
  draw();
  let claimed;
  try {
    claimed = await api("/api/sing/claim", { project: song.project, request: asked.id });
  } catch (err) {
    if (singing === ours) singing = null;
    draw();
    if (ours.served === studio.projectsServed() && err?.code !== "SING_REQUEST_TAKEN" && err?.code !== "SING_REQUEST_LATE")
      showError(err?.code ? { ...err, message: `Sing request ${asked.id} by ${asked.agent} was not rendered. ${err.message}` } : { code: "SING_FAILED", message: `${err}` }, "sing");
    claim(); // another may be pending
    return;
  }
  if (singing !== ours) return; // another project is served: the request it took stays claimed, as its head says
  Object.assign(ours, { track: claimed.track, name: claimed.name, taking: false });
  await render({ project: song.project, track: claimed.track, name: claimed.name, input: claimed.input }, claimed.request);
}

// --- before Play ---------------------------------------------------------------------------------------------------------
// Play with vocal tracks switched on that have no render (playback.js ``admitted``: before
// anything is sent to start the song, and at every song read while an instance is prepared): nothing plays, and the
// person chooses first, in a dialog naming them and what each still needs, to switch them off and play, or to render them,
// whole, one after another, and play once each is rendered. Closing it (Close, Esc) changes nothing and plays nothing.
// The dialog shows the decision the song read now makes (``decide``), drawn again with every song read, mute change,
// change of whether the page can render and start or end of a preparation to play while it is open and nothing renders
// for it: a part rendered or switched
// off meanwhile (by the person, or for an agent's request) leaves it, and when none is left it closes, playing nothing.
// Each choice is of the parts it shows when pressed, as they were shown: a part rendered or switched off since is left
// as it is, and one changed since is not rendered in its place (the server refuses it: SUNG_LINE_CHANGED). Play is then
// asked again as the song is (``then``): a part that is still not rendered asks again, and nothing renders by itself.
const dialog = $("render-dialog");
let chosen = null; // the decision the dialog shows: {parts: [{id, name, input, line, needs, guide}], then, served}
// The vocal tracks Play waits for, as the song read last decides them (its ``unready``, by id: switched on, with no
// render, decided by the server, core.vocals ``unready``), each with the row the song reads it with; null while that is
// not known: the read could not read the work, or a write may have changed it since (``studio.mutesKnown``).
const unready = () => {
  const ids = studio.mutesKnown ? studio.song?.unready ?? null : null;
  return ids && ids.map(vocalWithId);
};

// The dialog as the song read now decides it, for Play asked again as `then`; false when no part is left to decide.
// While that is not known nothing plays, and an open dialog keeps the parts it shows with only Close offered: switching
// them off is offered as every mute is (app.js ``muteWhy``, which says why not), rendering them as Sing is
// (``notSingable``); the next read that says them decides again.
function decide(then) {
  const found = unready();
  if (found?.length === 0) return false;
  if (found) {
    const parts = found.map(({ id, track, input, line, needs, guide }) => ({ id, name: track, input, line, needs: needs ?? [], guide }));
    chosen = { parts, then, served: studio.projectsServed() };
    $("render-parts").replaceChildren(...parts.map((v) => {
      const row = document.createElement("div");
      const needs = v.needs.map((n) => NEEDS[n] ?? n);
      row.textContent = `${v.name}${v.guide ? ` on ${v.guide}` : ""}: `
        + (needs.length ? `cannot be rendered until it has ${needs.join(", ")}` : "not rendered");
      return row;
    }));
  }
  if (!chosen) return true;
  const blocked = chosen.parts.filter((v) => v.needs.length).map((v) => v.name);
  offer($("render-mute"), muteWhy());
  offer($("render-play"), blocked.length ? `${blocked.join(", ")} cannot be rendered yet: mute them, or give them what they need` : notSingable());
  return true;
}

// The open dialog follows the song while nothing renders for it.
function redecide() {
  if (!dialog.open || choosing || !chosen) return;
  if (!decide(chosen.then)) dialog.close();
}

// While a render holds the page, Play is decided as ever (nothing plays while a vocal track switched on has no render,
// or while that is not known: what plays stops), but no choice opens over the render; Play pressed once it is done
// offers it.
studio.beforePlay = (then) => {
  if (holds) return unready()?.length !== 0;
  if (!decide(then)) return false;
  $("render-status").textContent = "";
  if (chosen && !dialog.open) dialog.showModal(); // none while what Play waits for is not known: nothing plays
  return true;
};

// Play asked again for the choice made, while the project it was made in is served.
const playAgain = (made) => made.served === studio.projectsServed() && made.then();

$("render-close").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => { chosen = null; });
$("render-mute").addEventListener("click", async () => {
  const made = chosen;
  if (!made || choosing) return;
  dialog.close();
  await studio.saveMute(made.parts.map((v) => v.id), true, studio.song.project);
  playAgain(made);
});
$("render-play").addEventListener("click", async () => {
  const made = chosen;
  if (!made || choosing) return;
  // the parts render one after another under the dialog holding the page, held once for all of them: rendering is not
  // stopped half way
  choosing = true;
  $("render-status").textContent = ""; // what a part not rendered says, for this choice
  hold();
  let stopped = null;
  try {
    for (const [i, part] of made.parts.entries()) {
      if (made.served !== studio.projectsServed()) return;
      const now = unready(); // null while not known: nothing renders, and notSingable says why
      if (now && !now.some((v) => v.id === part.id)) continue; // gone, rendered or switched off meanwhile
      const why = notSingable(); // an agent's request being taken or rendered, or the work not known
      if (why) $("render-status").textContent = why;
      // the track as the dialog showed it (its input), and no other
      if (why || !(await sing({ project: studio.song.project, track: part.id, name: part.name, input: part.input, of: `${i + 1} of ${made.parts.length}` }))) {
        stopped = part.name;
        break;
      }
    }
  } finally {
    choosing = false;
    release();
  }
  if (stopped) {
    // what it said stays on the dialog, over the decision as it is now: pressing Render and play again renders again,
    // as Sing does, and Mute them and play is of the parts still shown
    $("render-status").textContent = `${stopped} is not rendered, so nothing plays. ${$("render-status").textContent}`;
    redecide();
    claim();
    return;
  }
  const open = chosen === made; // a dialog closed meanwhile plays nothing
  dialog.close();
  claim();
  if (open) playAgain(made);
});

singEl.addEventListener("click", () => sing());
document.addEventListener("lyrics-shown", draw);
// whether the page can render: the readiness, and whether the work is known
for (const event of ["readiness", "mutes"]) document.addEventListener(event, () => { draw(); claim(); });
document.addEventListener("song", () => { redecide(); claim(); });
// a preparation to play begins or ends: whether the choice may switch parts off (app.js ``muteWhy``); the choice opened
// while one was prepared, which Play then stops, offers it once stopped
document.addEventListener("transport", redecide);
// Another project is served: what is being rendered, what the line says, what the person was told and the choice
// before Play are the one before's.
document.addEventListener("project", () => {
  singing = null;
  told = false;
  confirmed = null;
  chosen = null;
  if (dialog.open) dialog.close();
  showError(null, "sing");
  draw();
});
draw();
claim(); // a request the first song read, before this module ran, shows pending
