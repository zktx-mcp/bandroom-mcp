// Sing: the vocal track focused, as the caption shows it (lyrics.js ``studio.lyricsShown``: it needs nothing more,
// core.vocals), the vocal tracks the person chose to render before Play, or the vocal track of an agent's sing request
// this page claimed, each by its id, rendered whole by the studio's server and kept with the song's work.
// Every Sing renders, the same words included. Nothing else renders: an edit, an AI listening or a WAV export never does.
//
// The page asks for the render (``POST /api/sing``: the track as shown, by its input) and then how it goes (``GET
// /api/sing``) until it has ended; the server renders it with the singing engine and keeps it itself, whether this page
// stays open or not (bandroom/studio/rendering.py). So a page opened or read again while one goes on follows it, and a
// reply lost is not taken as kept or as not kept: the song read next says it. While it renders, the progress window holds
// the page (progress.js) and shows each step as it goes; the line then says how long it took. The render is the song's
// from then on: its lane shows it (vocals.js), Play, an AI's listening and the WAV file mix it, whatever changes after it,
// until the next render takes its place.
//
// One render at a time, and one sing request at a time: taking a request (``POST /api/sing/claim``: the server decides
// whether it may) takes ``singing`` as a render does, from before the claim is asked, so a person's Sing waits for it, and
// the page has the vocal track the request names rendered, as asked, whatever the caption shows; the server finishes the
// request with how that ended. A pending request is looked for with every song read (the first one,
// read before this module runs, included) and whenever the page can render again. Files changed since the track was
// rendered are never confirmed for a request: the page says so, names the track the person would show and Sing, and
// waits for the person.

import { api, muteWhy, offer, projectQuery, readAfterWrite, showError, studio, vocalWithId } from "./app.js";
import { hold, pageHeld } from "./progress.js";
import { NEEDS } from "./vocals.js";

const $ = (id) => document.getElementById(id);
const singEl = $("lyrics-sing");
const sungEl = $("lyrics-sung");

const ASK_MS = 500; // how often the page asks how a render goes

let singing = null; // the render going on, or the sing request being taken: {project, track, name, served, request, taking}
let told = false; // whether the line says what the last render did
let choosing = false; // whether the parts chosen before Play are being rendered (``studio.beforePlay``)
let lost = null; // the render this page could no longer ask about (the server did not answer): {id}, null for none
// The page as a render holds it (progress.js ``hold``), whichever started it (Sing, Render and play, an agent's request
// this page took): from the render asked for to it kept or failed, or across all the parts Render and play renders; null
// while no render holds it.
let held = null;

// What a render did, or why it does not render: on the line, and in the choice before Play while that renders (what it
// last said stays there when a part is not rendered).
function say(text, confirmation = false) {
  sungEl.classList.toggle("confirmation", confirmation);
  sungEl.hidden = !text;
  sungEl.textContent = text;
  if (choosing && text) $("render-status").textContent = text;
}

// Each step of the engine, as a creator reads it.
const STEPS = {
  files: "Reading the lyrics and voice files",
  phonemes: "Timing the words",
  pitch: "Shaping the pitch",
  render: "Making the voice",
};

// Why Sing cannot be pressed now, or null: the song cannot be worked on, the work kept with it is not known (it could
// not be read, or a write to it has not been read back: app.js ``adoptMutes``), or a render is going on or a sing
// request is being taken.
const notSingable = () =>
  studio.readiness() ?? (!studio.mutesKnown ? "What the work keeps cannot be read now. The studio reads it again on its next check."
    : singing?.taking ? `Taking sing request ${singing.request}…` : singing ? `Rendering ${singing.name}…` : null);

// Why the person cannot have a new render made now, or null: the page cannot (``notSingable``), or the singing engine is
// not ready (app.js ``studio.engineWhy``). Only what starts one asks this: following a render that goes on and taking a
// pending request, which the server ends with why it cannot be made, do not, nor do muting and what plays.
const notRenderable = () => notSingable() ?? studio.lockReason() ?? studio.engineWhy();

// Sing as it can be pressed now: for the vocal track shown (``notRenderable``); and the choice before Play, while it is open.
function draw() {
  const shown = studio.lyricsShown;
  singEl.hidden = !shown;
  singEl.textContent = shown ? `Sing ${shown.name}` : "Sing"; // the vocal track it renders, which two on one guide tell apart
  singEl.dataset.title = shown ? `Render ${shown.name} and keep its recording until rendered again` : "Sing";
  offer(singEl, notRenderable());
  if (!singing && !told) say("");
  redecide();
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
// What a person was told (``confirmation_needed``): the files the vocal track, as shown in this project, would be rendered
// with, which are not the ones it was rendered with ({shown, files}). Rendering it again confirms those files; another
// project served, another track or input, or other files found ask again. A sing request never confirms them.
let confirming = null;
const showing = (target) => JSON.stringify([target.project, target.track, target.input]);

// The person's render of the vocal track `target` names ({project, track: its id, name, input}: the caption's, or a
// track chosen to render before Play): true once its render is kept; false otherwise (the line says why).
async function sing(target = studio.lyricsShown) {
  if (!target || notRenderable()) return false;
  singing = { ...target, served: studio.projectsServed(), request: null };
  return render(target);
}

// Have the vocal track `target` names rendered whole, while this page holds ``singing`` for it (``sing``, ``claim``,
// ``attend``). True once its render is kept. `target.request`: the sing request this page claimed for it; `target.of`:
// which of the tracks Render and play renders it is ("2 of 3"); `target.run`: the render going on already (``attend``).
async function render(target) {
  const ours = singing;
  told = false;
  showError(null, "sing");
  draw();
  const live = () => singing === ours && ours.served === studio.projectsServed();
  const who = target.request ? `${target.name} (sing request ${target.request})` : target.name;
  const title = `Rendering ${who}${target.of ? ` (${target.of})` : ""}`;
  const began = performance.now();
  const holds = !held; // whether this render takes hold of the page itself, not Render and play for it
  if (holds) held = hold(title);
  let run = target.run;
  try {
    if (!run) {
      say("");
      held.show(title, `${STEPS.files}…`);
      const confirmed = !target.request && confirming?.shown === showing(target) ? confirming.files : null;
      confirming = null;
      ({ run } = await api("/api/sing", {
        project: target.project, track: target.track, input: target.input,
        ...(target.request ? { request: target.request } : {}), ...(confirmed ? { confirmed } : {}),
      }));
    }
    while (!run.outcome) {
      if (!live()) return false; // an answer for a project no longer served tells and sets nothing
      const percent = Math.floor(run.percent);
      held.show(title, percent ? `${STEPS[run.stage]}: ${percent}%` : `${STEPS[run.stage]}…`, percent ? { done: percent, total: 100 } : null);
      await new Promise((resolve) => setTimeout(resolve, ASK_MS));
      const { id } = run;
      ({ run } = await api(`/api/sing?${projectQuery(target.project)}`));
      if (run?.id !== id) throw { code: "UNCONFIRMED", message: "The studio was started again, or renders another track now" };
    }
    if (!live()) return false;
    if (run.outcome === "confirmation_needed") {
      told = true;
      if (target.request) say(`${who}: ${run.message}. To render with the files as they are now, show ${target.name} in the caption and press Sing.`, true);
      else {
        confirming = { shown: showing(target), files: run.files }; // what the person sees on the line now, which their next render of it confirms
        say(`${who}: ${run.message}. Nothing was rendered. Render it again to render with the files as they are now.`, true);
      }
      return false;
    }
    if (run.outcome === "failed") throw { ...run.error, refused: true };
    told = true;
    say(`${who}: rendered whole${target.run ? "" : ` in ${((performance.now() - began) / 1000).toFixed(1)} s`} · kept as render ${run.render}`);
    const unread = await readAfterWrite("saved", target.project);
    if (unread)
      showError({ code: "REFRESH_FAILED", message: `The render was kept. Could not read the song again. ${unread.message ?? unread}`,
        hint: "Sing and Play wait until it is read. The studio reads it again on its next check." }, Symbol("refresh"));
    // a read whose work could not be read: the lanes' heads say so, and Sing and Play say why they wait
    return true;
  } catch (err) {
    if (!live()) return false;
    let failure = err;
    if (!err?.refused || err.code === "WORK_UNCONFIRMED") {
      // not known whether it was or will be kept: from now the work read before is no evidence, so nothing is sung or
      // played on it, until a read of this project says its work (app.js ``readAfterWrite``)
      lost = { id: run?.id };
      const unread = await readAfterWrite("unconfirmed", target.project);
      if (!live()) return false;
      failure = { code: "UNCONFIRMED", message: `The render of ${target.name} may have been kept. ${err?.message ?? err}`,
        hint: unread ? `The song could not be read again (${unread.message ?? unread}); Sing and Play wait until it is. The studio reads it again on its next check.`
          : !studio.mutesKnown ? "What the work keeps cannot be read now; Sing and Play wait until the studio reads it."
          : "Its head names the render that plays and when it was kept; check it before rendering again." };
    }
    say("");
    showError(failure, "sing");
    if (choosing) $("render-status").textContent = `${failure.code}: ${failure.message}${failure.hint ? ` — ${failure.hint}` : ""}`;
    return false;
  } finally {
    if (holds) {
      held.release();
      held = null;
    }
    if (singing === ours) singing = null;
    draw();
    attend(); // a render still going on, whose answer was lost, or a pending request waits for the page to be free
  }
}

// What the server renders already, followed as if this page had asked for it: as the page opens, and once the server
// answers again after a render was lost; else a pending request (``claim``).
let opening = true;
async function attend() {
  const song = studio.song;
  if (!song || singing || held || notSingable()) return;
  if (!opening && !lost) return claim();
  let run;
  try {
    ({ run } = await api(`/api/sing?${projectQuery(song.project)}`));
  } catch {
    return; // asked again with the next song read
  }
  if (singing || held || !studio.isShown(song.project)) return;
  const known = lost?.id;
  opening = false;
  lost = null;
  if (!run || (run.outcome && run.id !== known)) return claim();
  singing = { project: song.project, track: run.track, name: run.name, served: studio.projectsServed(), request: run.request };
  await render({ project: song.project, track: run.track, name: run.name, input: vocalWithId(run.track)?.input, request: run.request, run });
}

// An agent's sing request the song shows pending: taken once by this page, when it can render and no render holds the
// page (``held``: any render, or the parts chosen before Play, until it ends, also one of a project no longer served),
// then rendered. The page is held from before the claim is asked (``singing``, ``taking``), so nothing else renders
// meanwhile. The server decides whether it may be taken (``POST /api/sing/claim``); one another page took, or too old
// to take, is left alone.
const claims = new Set(); // the requests this page asked to claim, by project and id: each once
async function claim() {
  const song = studio.song;
  if (!song || singing || held || notSingable()) return;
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
  await render({ project: song.project, track: claimed.track, name: claimed.name, input: claimed.input, request: claimed.request });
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
// The vocal tracks Play and the WAV file wait for, as the song read last decides them (its ``unready``, by id: switched
// on, with no render, decided by the server, core.vocals ``unready``), each with the row the song reads it with; null
// while that is not known: the read could not read the work, or a write may have changed it since (``studio.mutesKnown``).
export const unready = () => {
  const ids = studio.mutesKnown ? studio.song?.unready ?? null : null;
  return ids && ids.map(vocalWithId);
};

// The dialog as the song read now decides it, for Play asked again as `then`; false when no part is left to decide.
// While that is not known nothing plays, and an open dialog keeps the parts it shows with only Close offered: switching
// them off is offered as every mute is (app.js ``muteWhy``, which says why not), rendering them as Sing is
// (``notRenderable``); the next read that says them decides again.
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
  offer($("render-play"), blocked.length ? `${blocked.join(", ")} cannot be rendered yet: mute them, or give them what they need` : notRenderable());
  // in words here too: the dialog covers the line that says it (app.js ``drawEngine``)
  const engine = studio.lockReason() ?? studio.engineWhy();
  $("render-engine").hidden = !engine;
  $("render-engine").textContent = engine ?? "";
  return true;
}

// The open dialog follows the song while nothing renders for it.
function redecide() {
  if (!dialog.open || choosing || !chosen) return;
  if (!decide(chosen.then)) dialog.close();
}

// While the page is held (progress.js: by a render or a file being made), Play is decided as ever (nothing plays while a
// vocal track switched on has no render, or while that is not known: what plays stops), but no choice opens over the
// progress window; Play pressed once it has closed offers it.
studio.beforePlay = (then) => {
  if (pageHeld()) return unready()?.length !== 0;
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
  // the parts render one after another under the progress window, the page held once for all of them: rendering is not
  // stopped half way
  choosing = true;
  $("render-status").textContent = ""; // what a part not rendered says, for this choice
  held = hold(`Rendering ${plural(made.parts.length, "vocal track")}`);
  let stopped = null;
  try {
    for (const [i, part] of made.parts.entries()) {
      if (made.served !== studio.projectsServed()) return;
      const now = unready(); // null while not known: nothing renders, and notRenderable says why
      if (now && !now.some((v) => v.id === part.id)) continue; // gone, rendered or switched off meanwhile
      const why = notRenderable(); // an agent's request being taken or rendered, the work not known, or no singing engine
      if (why) $("render-status").textContent = why;
      // the track as the dialog showed it (its input), and no other
      if (why || !(await sing({ project: studio.song.project, track: part.id, name: part.name, input: part.input, of: `${i + 1} of ${made.parts.length}` }))) {
        stopped = part.name;
        break;
      }
    }
  } finally {
    choosing = false;
    held.release();
    held = null;
  }
  if (stopped) {
    // what it said stays on the dialog, over the decision as it is now: pressing Render and play again renders again,
    // as Sing does, and Mute them and play is of the parts still shown
    $("render-status").textContent = `${stopped} is not rendered, so nothing plays. ${$("render-status").textContent}`;
    redecide();
    attend();
    return;
  }
  const open = chosen === made; // a dialog closed meanwhile plays nothing
  dialog.close();
  attend();
  if (open) playAgain(made);
});

singEl.addEventListener("click", () => sing());
document.addEventListener("lyrics-shown", draw);
// whether the page can render: the readiness, and whether the work is known
for (const event of ["readiness", "mutes"]) document.addEventListener(event, () => { draw(); attend(); });
// whether the singing engine is ready: only what starts a render waits for it
document.addEventListener("singing-engine", draw);
document.addEventListener("song", () => { redecide(); attend(); });
// a preparation to play begins or ends: whether the choice may switch parts off (app.js ``muteWhy``); the choice opened
// while one was prepared, which Play then stops, offers it once stopped
document.addEventListener("transport", redecide);
// Another project is served: what is being rendered, what the line says, what the person was told and the choice
// before Play are the one before's.
document.addEventListener("project", () => {
  singing = null;
  told = false;
  confirming = null;
  lost = null;
  chosen = null;
  if (dialog.open) dialog.close();
  showError(null, "sing");
  draw();
});
draw();
attend(); // a render going on, or a request the first song read, before this module ran, shows pending
