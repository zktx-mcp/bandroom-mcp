// AI listening: the person's permission for this project, and the common audio outputs released for an AI (the
// server's bandroom.listening). Only here does the person let an AI listen or stop it; the dialog says what that means
// before a choice can be made. What the page shows of the permission (the choices, the button, its reason and what the
// last change said) is decided in one place (``showPermission``), each time from the same two facts: a change of the
// shown project still waiting for its answer (``pending``), shown as that choice waiting to be confirmed, with no
// earlier decision, reason or answer; otherwise the server's latest observation (``seen``): a status check, or the
// answer to the person's change, whichever was asked last. A status check asked before a change was answered says
// nothing of it, and none is taken while a change is unanswered. Until one is read it shows none, and a change whose
// answer did not come is shown as not known until a status check asked after it says. A song read says nothing of the
// permission. On and Off are two separate choices, so from a permission not known the person can choose either. The
// list of outputs is read on its own and cannot change what the permission shows; a list that cannot be read is shown
// as such, never as no outputs.
// Everything here is of one project: the one whose song the page shows (studio.song.project, the server's open event
// log). Another project may be served at this address later. Its permission, list and outputs are shown, and a choice
// is offered and sent, only while the server's project (each answer names it) is the song's shown; the choice names that
// project, and a server with another one changes nothing.
// Each output is played by its output number as the very bytes that were released: read from the server, which checks
// them against the SHA-256 the release recorded. An output number names an output only within its project, so the
// selection is the number and that SHA-256 as the list read them: it stays only while the list the server gives now
// names the same bytes by that number, and the bytes are taken only when the server sends them as those. When the
// server's project changes (app.js's "project" event, from a status check or a song read), the selection and the list
// go at once, and a list or bytes still being read are not shown. The player holds the selected output's bytes or
// nothing: choosing another unloads the one before at once, so nothing else plays while the next is read or when it
// cannot be.
// An output plays alone: opening the dialog holds the song (playback.js holdPlay), and nothing starts it while open.

import { request, api, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const dialog = $("listening-dialog");
const player = $("listening-audio");
const choices = [...document.querySelectorAll('input[name="listening-allowed"]')]; // On and Off

// The server's latest observation of the permission: {project (JSON), allowed (true, false, or undefined: not known),
// why (the server's reason it could not read it), said (what the person's change it answers says, kept while status
// checks read the same; null for none), asked (the status checks asked before it was observed: app.js
// studio.statusAsked)}; null before the first.
let seen = null;
let pending = null; // {project (JSON), allowed}: the change sent, while its answer has not come; null for none
let told = null; // the permission's own words the status line shows (``tell``); null for none
let outputs = null; // the released outputs as last listed, newest first; null while not known (not read, or cannot be)
let listing = 0; // the latest list asked for: an earlier answer arriving after it is not shown
let latest; // the newest output's number as the status last named it
let project; // the project the server has open, as the last status named it (JSON)
// {id, sha256, url, failed}: the selected output by its number and its bytes' SHA-256 as listed, its object URL once
// its bytes are held, and whether reading or playing them failed (choosing it again reads it again)
let selected = null;

function status(text) {
  $("listening-status").textContent = text;
}

// Whether the server's project is the one whose song is shown, and the studio can work on that song now
// (app.js ``studio.readiness``): only then is anything here offered, and the permission known.
const offered = () => project !== undefined && studio.isShown(JSON.parse(project)) && !studio.readiness();
// Why nothing is offered here (``offered``).
const notOffered = () => studio.readiness() ?? "The studio is reading the song of the project it has open now.";

// What the answer to the last change said, in the status line: written when it changes, and taken away only when the
// line still shows it (the line also says what happened to the outputs). Why the choices are as they are, a change
// waiting included, is never here: it has its own line (``showPermission``).
function tell(words) {
  if (words === told) return;
  if (words !== null) status(words);
  else if ($("listening-status").textContent === told) status("");
  told = words;
}

const onOff = (allowed) => (allowed ? "on" : "off");

// The permission as it is known, for the song shown while the server's project is that song's and the studio can work
// on it (else not known, and nothing offered: also while the server does not answer, when what was seen may be stale):
// a change of it waiting for its answer, as that choice waiting to be confirmed; otherwise `seen` when it is of that
// project. The choices, the button (off with why while nothing is offered: the dialog lists and plays from the
// server) and its reason, and what the last change said, all from that. The reason (why the choices are off, a change
// is waiting, or the permission is not known) is the button's title and, at the choices, the dialog's own line
// (``listening-why``): the button is inert behind the open dialog, and the status line is shared with the outputs,
// whose news may replace or clear it, so the reason is never left to either. This is the only place any of them is
// drawn: on a change sent or answered, a status check, a song read, a change of readiness and opening the dialog alike.
function showPermission() {
  const here = offered();
  const waiting = here && pending?.project === project ? pending : null;
  const known = here && !waiting && seen?.project === project ? seen : null;
  const allowed = waiting ? waiting.allowed : known?.allowed; // undefined: not known
  for (const choice of choices) {
    choice.checked = allowed !== undefined && (choice.value === "on") === allowed;
    choice.disabled = !here || !!waiting;
  }
  $("listening-song").textContent = studio.song?.info.title ?? "";
  $("listening-open").textContent =
    `AI listening: ${waiting ? `changing to ${onOff(allowed)}…` : allowed === undefined ? "not known" : onOff(allowed)}`;
  $("listening-open").disabled = !here;
  const why = !here ? notOffered()
    : waiting ? `Turning AI listening ${onOff(allowed)}: waiting for the studio to say whether it is kept.`
    : known?.why || null;
  $("listening-open").title = why ?? "Whether an AI may listen in this project, and the audio released for it";
  $("listening-why").textContent = why ?? "";
  tell(known?.said ?? null); // what the last change's answer said (none while one is waiting)
}

const label = (o) =>
  `Output ${o.output_id} · bars ${o.bars} · revision ${o.revision} · released for ${o.agent} · ${new Date(o.released_at).toLocaleString()}`;

// The listed output that is the selected one: the same number naming the same bytes.
const isSelected = (o) => !o.error && o.output_id === selected?.id && o.sha256 === selected?.sha256;

// The player holds nothing: what it had loaded is let go, not only hidden.
function unload() {
  player.pause();
  player.removeAttribute("src");
  player.load();
  if (selected?.url) URL.revokeObjectURL(selected.url);
  $("listening-label").textContent = "";
}

// No output is selected any more, and the player holds nothing.
function forget() {
  unload();
  selected = null;
}

// The output whose sound the player holds, a listed row: its bytes, read by its number and taken only as the bytes the
// row names; the label is that row.
async function select(o) {
  if (isSelected(o) && !selected.failed) return; // held, or being read
  unload();
  const choice = (selected = { id: o.output_id, sha256: o.sha256, url: null, failed: false });
  render();
  try {
    const res = await request(`/api/listening/output?output_id=${o.output_id}`, { cache: "no-store" });
    if (res.headers.get("X-Output-Sha256") !== choice.sha256) {
      await res.body?.cancel();
      throw { message: "The server now names other audio by this number; the list is read again.", relist: true };
    }
    const data = await res.arrayBuffer();
    if (selected !== choice) return; // another was chosen meanwhile
    choice.url = URL.createObjectURL(new Blob([data], { type: "audio/wav" }));
    player.src = choice.url;
    $("listening-label").textContent = label(o);
    status("");
  } catch (err) {
    if (selected !== choice) return;
    choice.failed = true;
    status(`Output ${o.output_id} cannot be played. ${err.message ?? err}`);
    if (err.relist) refresh();
  }
}

function render() {
  const list = $("listening-list");
  if (!outputs?.length) {
    const none = document.createElement("div");
    none.className = "hint";
    none.textContent = outputs ? "No audio has been released for an AI in this project." : "The outputs are not listed now.";
    list.replaceChildren(none);
    return;
  }
  // an output's bytes are read from the server: a row is chosen only while the studio can work on the song shown (the
  // output the player holds plays on)
  const why = offered() ? null : notOffered();
  list.replaceChildren(
    ...outputs.map((o) => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "listening-row fits";
      row.textContent = o.error ?? label(o);
      row.title = o.error ? row.textContent : why ?? row.textContent;
      row.disabled = !!o.error || !!why;
      row.setAttribute("aria-pressed", String(isSelected(o)));
      if (!o.error) row.addEventListener("click", () => select(o));
      return row;
    }),
  );
}

// The outputs as the server lists them now, when they are of the song shown. The selected output stays selected while
// this list names the same bytes by its number; otherwise, and with none, the newest playable one. A list that cannot
// be read, or is of another project, leaves none selected.
async function refresh() {
  const asked = ++listing;
  let listed;
  try {
    listed = await api("/api/listening");
    if (!studio.isCurrent(listed.project)) throw { message: "The studio is reading the song of the project it has open now." };
  } catch (err) {
    if (asked !== listing) return;
    outputs = null;
    forget();
    render();
    status(`Cannot list the outputs. ${err.message ?? err}`);
    return;
  }
  if (asked !== listing) return;
  outputs = listed.outputs;
  const same = outputs.find(isSelected);
  if (selected && !same) forget();
  else if (same && selected.url) $("listening-label").textContent = label(same);
  render();
  const first = outputs.find((o) => !o.error);
  if (selected == null && first) await select(first);
}

// The song is held before anything is awaited: no Play, by button, key or one already waiting to start, sounds while
// the dialog is open.
$("listening-open").addEventListener("click", async () => {
  if (dialog.open) return;
  studio.holdPlay(true);
  status("");
  told = null; // the line starts empty: what the permission says is told again
  showPermission();
  dialog.showModal();
  await refresh();
});

dialog.addEventListener("close", () => {
  player.pause();
  studio.holdPlay(false);
});

// The player cannot play the bytes it was given: choosing the same output again reads it again.
player.addEventListener("error", () => {
  if (!selected?.url || player.src !== selected.url) return;
  selected.failed = true;
  status(`Output ${selected.id} cannot be played by this browser.`);
});

$("listening-close").addEventListener("click", () => dialog.close());

// The person's choice, On or Off, for the project whose song is shown: the server changes nothing if it has another.
// Its answer, or that none came, is an observation of that project, and is taken only while that project is still the
// current one (served and shown); one that comes after another project was served says nothing here.
$("listening-allowed").addEventListener("change", async (e) => {
  const asked = e.target.value === "on";
  const sent = studio.song?.project ?? null;
  const ours = (pending = { project: JSON.stringify(sent), allowed: asked });
  showPermission();
  let answer;
  try {
    ({ allowed: answer } = await api("/api/listening", { allowed: asked, project: sent }));
  } catch (err) {
    answer = err; // the change may or may not have been kept: not known until a status check asked after now says
  }
  if (pending === ours) pending = null;
  if (studio.isCurrent(sent)) {
    const kept = typeof answer === "boolean";
    const said = !kept ? `Not confirmed: AI listening may or may not have changed. ${answer?.message ?? answer}`
      : answer ? "An AI may now ask to listen in this project."
      : "The AI's next requests to listen are refused. The outputs already released stay in this project.";
    seen = { project: ours.project, allowed: kept ? answer : undefined, why: undefined, said, asked: studio.statusAsked() };
  }
  showPermission();
});

// Each status check (app.js poll; `asked`: the status checks asked up to and including it): the permission as the
// server has it, in the project it names, taken as `seen` unless a later observation was taken or a change of that
// project is unanswered; what the last change said stays while the server reads what it answered. The project and
// the newest output it names are taken whatever is done with the permission. An open dialog lists the outputs again
// when the project changed or a newer one was released.
studio.onListening = (now, where, asked) => {
  if (!now) return;
  const named = JSON.stringify(where ?? null);
  const moved = named !== project;
  project = named;
  if (pending?.project !== named && asked > (seen?.asked ?? 0)) {
    const allowed = now.allowed ?? undefined; // null: the server could not read it (``why``)
    const said = seen?.project === named && seen.allowed === allowed ? seen.said : null;
    seen = { project: named, allowed, why: now.why, said, asked };
  }
  showPermission();
  const newer = moved || now.latest !== latest;
  latest = now.latest;
  if (newer && dialog.open && offered()) refresh();
};

// Another project is served at this address (app.js serving, from a status check or a song read): it names other
// outputs by the same numbers, so what was listed and selected goes at once, and a list or bytes still being read for
// the one before are not shown.
document.addEventListener("project", () => {
  listing++;
  outputs = null;
  forget();
  render();
  status("");
  told = null;
});

// The song shown changed (app.js load), or whether the studio can work on it (app.js announce): what is offered
// follows it, and an open dialog lists that project's outputs when it has none listed.
function follow() {
  showPermission();
  render();
  if (dialog.open && offered() && outputs === null) refresh();
}
document.addEventListener("song", follow);
document.addEventListener("readiness", follow);

// The button as the page is when this script starts (index.html has it off), also after a first read that failed. The
// first status check came before this script: when it left the song shown workable, the server named that song's
// project; the permission is not known until the next one.
if (!studio.readiness()) project = JSON.stringify(studio.song.project ?? null);
showPermission();
