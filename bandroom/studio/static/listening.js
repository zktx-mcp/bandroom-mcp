// AI listening: the person's permission for this project (the server's bandroom.listening). Only here does the person
// let an AI listen or stop it; the dialog says what that means before a choice can be made. What an AI is given is the
// common audio output of the song as Play plays it, in its answer only: no listening audio is kept, so there is none to
// list or play here. What the page shows of the permission (the choices, the button, its reason and what the last
// change said) is decided in one place (``showPermission``), each time from the same two facts: a change of the shown
// project still waiting for its answer (``pending``), shown as that choice waiting to be confirmed, with no earlier
// decision, reason or answer; otherwise the server's latest observation (``seen``): a status check, or the answer to
// the person's change, whichever was asked last. A status check asked before a change was answered says nothing of it,
// and none is taken while a change is unanswered. Until one is read it shows none, and a change whose answer did not
// come is shown as not known until a status check asked after it says. A song read says nothing of the permission. On
// and Off are two separate choices, so from a permission not known the person can choose either.
// Everything here is of one project: the one whose song the page shows (studio.song.project, the server's open event
// log). Another project may be served at this address later. Its permission is shown, and a choice is offered and
// sent, only while the server's project (each answer names it) is the song's shown; the choice names that project, and
// a server with another one changes nothing.

import { api, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const dialog = $("listening-dialog");
const choices = [...document.querySelectorAll('input[name="listening-allowed"]')]; // On and Off

// The server's latest observation of the permission: {project (JSON), allowed (true, false, or undefined: not known),
// why (the server's reason it could not read it), said (what the person's change it answers says, kept while status
// checks read the same; null for none), asked (the status checks asked before it was observed: app.js
// studio.statusAsked)}; null before the first.
let seen = null;
let pending = null; // {project (JSON), allowed}: the change sent, while its answer has not come; null for none
let told = null; // the permission's own words the status line shows (``tell``); null for none
let project; // the project the server has open, as the last status named it (JSON)

function status(text) {
  $("listening-status").textContent = text;
}

// Whether the server's project is the one whose song is shown, and the studio can work on that song now
// (app.js ``studio.readiness``): only then is anything here offered, and the permission known.
const offered = () => project !== undefined && studio.isShown(JSON.parse(project)) && !studio.readiness();
// Why nothing is offered here (``offered``).
const notOffered = () => studio.readiness() ?? "The studio is reading the song of the project it has open now.";

// What the answer to the last change said, in the status line: written when it changes, and taken away only when the
// line still shows it. Why the choices are as they are, a change waiting included, is never here: it has its own line
// (``showPermission``).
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
// project. The choices, the button (off with why while nothing is offered) and its reason, and what the last change
// said, all from that. The reason (why the choices are off, a change is waiting, or the permission is not known) is the
// button's title and, at the choices, the dialog's own line (``listening-why``): the button is inert behind the open
// dialog, so the reason is never left to it. This is the only place any of them is drawn: on a change sent or answered,
// a status check, a song read, a change of readiness and opening the dialog alike.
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
  $("listening-open").title = why ?? "Whether an AI may listen in this project";
  $("listening-why").textContent = why ?? "";
  tell(known?.said ?? null); // what the last change's answer said (none while one is waiting)
}

$("listening-open").addEventListener("click", () => {
  if (dialog.open) return;
  status("");
  told = null; // the line starts empty: what the permission says is told again
  showPermission();
  dialog.showModal();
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
      : "The AI's next requests to listen are refused.";
    seen = { project: ours.project, allowed: kept ? answer : undefined, why: undefined, said, asked: studio.statusAsked() };
  }
  showPermission();
});

// Each status check (app.js poll; `asked`: the status checks asked up to and including it): the permission as the
// server has it, in the project it names, taken as `seen` unless a later observation was taken or a change of that
// project is unanswered; what the last change said stays while the server reads what it answered. The project is taken
// whatever is done with the permission.
studio.onListening = (now, where, asked) => {
  if (!now) return;
  const named = JSON.stringify(where ?? null);
  project = named;
  if (pending?.project !== named && asked > (seen?.asked ?? 0)) {
    const allowed = now.allowed ?? undefined; // null: the server could not read it (``why``)
    const said = seen?.project === named && seen.allowed === allowed ? seen.said : null;
    seen = { project: named, allowed, why: now.why, said, asked };
  }
  showPermission();
};

// Another project is served at this address (app.js serving, from a status check or a song read): what the last change
// said was of the one before.
document.addEventListener("project", () => {
  status("");
  told = null;
});

// The song shown changed (app.js load), or whether the studio can work on it (app.js announce): what is offered
// follows it.
document.addEventListener("song", showPermission);
document.addEventListener("readiness", showPermission);

// The button as the page is when this script starts (index.html has it off), also after a first read that failed. The
// first status check came before this script: when it left the song shown workable, the server named that song's
// project; the permission is not known until the next one.
if (!studio.readiness()) project = JSON.stringify(studio.song.project ?? null);
showPermission();
