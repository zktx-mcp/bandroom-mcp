// AI listening: the person's permission for this project, and the common audio outputs released for an AI (the
// server's bandroom.listening). Only here does the person let an AI listen or stop it; the dialog says what that means
// before a choice can be made. What the page shows of the permission is only what the server last said of it: the
// status check, or the answer to the person's change. Until one is read it shows none, and a change whose answer did not
// come is shown as not known until the next status check says. On and Off are two separate choices, so from a
// permission not known the person can choose either. The list of outputs is read on its own and cannot change what the
// permission shows; a list that cannot be read is shown as such, never as no outputs.
// Everything here is of one project: the one whose song the page shows (studio.song.project, the server's open event
// log). Another project may be served at this address later. Its permission, list and outputs are shown, and a choice
// is offered and sent, only while the server's project (each answer names it) is the song's shown; the choice names that
// project, and a server with another one changes nothing.
// Each output is played by its output number as the very bytes that were released: read from the server, which checks
// them against the SHA-256 the release recorded. An output number names an output only within its project, so the
// selection is the number and that SHA-256 as the list read them: it stays only while the list the server gives now
// names the same bytes by that number, and the bytes are taken only when the server sends them as those. When the
// server's project changes, the selection and the list go at once. The player holds the selected output's bytes or
// nothing: choosing another unloads the one before at once, so nothing else plays while the next is read or when it
// cannot be.
// An output plays alone: opening the dialog holds the song (playback.js holdPlay), and nothing starts it while open.

import { request, api, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const dialog = $("listening-dialog");
const player = $("listening-audio");
const choices = [...document.querySelectorAll('input[name="listening-allowed"]')]; // On and Off

let permission; // true or false as the server last said it, for the song shown; undefined while not known
let noted = null; // the permission the status line last spoke of, after the person's change; null for none
let outputs = null; // the released outputs as last listed, newest first; null while not known (not read, or cannot be)
let listing = 0; // the latest list asked for: an earlier answer arriving after it is not shown
let latest; // the newest output's number as the status last named it
let project; // the project the server has open, as the last status named it (JSON)
let heard = null; // the last status's listening part
// {id, sha256, url, failed}: the selected output by its number and its bytes' SHA-256 as listed, its object URL once
// its bytes are held, and whether reading or playing them failed (choosing it again reads it again)
let selected = null;

function status(text) {
  $("listening-status").textContent = text;
}

// Whether the server's project is the one whose song is shown: only then is anything here offered.
const offered = () => project !== undefined && studio.isShown(JSON.parse(project));

// The permission as it is known: the choices, and the button outside.
function showPermission() {
  for (const choice of choices) {
    choice.checked = permission !== undefined && (choice.value === "on") === permission;
    choice.disabled = !offered();
  }
  $("listening-song").textContent = studio.song?.info.title ?? "";
  $("listening-open").textContent = `AI listening: ${permission === undefined ? "not known" : permission ? "on" : "off"}`;
  $("listening-open").title = !offered()
    ? "The studio is reading the song of the project it has open now"
    : heard?.why ?? "Whether an AI may listen in this project, and the audio released for it";
}

// The permission of the song shown, from the last status: not known while the server has another project open.
function applyStatus() {
  permission = offered() ? heard?.allowed ?? undefined : undefined; // null: the server could not read it (``why``)
  if (noted !== null && noted !== permission) {
    noted = null; // what the last change said is no longer what the server reads
    status("");
  }
  showPermission();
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
  list.replaceChildren(
    ...outputs.map((o) => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "listening-row fits";
      row.textContent = o.error ?? label(o);
      row.title = row.textContent;
      row.disabled = !!o.error;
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
    if (!studio.isShown(listed.project)) throw { message: "The studio is reading the song of the project it has open now." };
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
$("listening-allowed").addEventListener("change", async (e) => {
  const asked = e.target.value === "on";
  for (const choice of choices) choice.disabled = true;
  try {
    ({ allowed: permission } = await api("/api/listening", { allowed: asked, project: studio.song?.project ?? null }));
    noted = permission;
    status(permission
      ? "An AI may now ask to listen in this project."
      : "The AI's next requests to listen are refused. The outputs already released stay in this project.");
  } catch (err) {
    // The change may or may not have been kept: nothing is shown as decided until the next status check says.
    permission = undefined;
    noted = null;
    status(`Not confirmed: AI listening may or may not have changed. ${err.message ?? err}`);
  } finally {
    showPermission();
  }
});

// Each status check (app.js poll): the permission as the server has it, in the project it names. Another project
// served at this address names other outputs by the same numbers: what was listed and selected goes at once. An open
// dialog lists the outputs again when the project changed or a newer one was released.
studio.onListening = (now, where) => {
  if (!now) return;
  heard = now;
  const named = JSON.stringify(where ?? null);
  const moved = project !== undefined && named !== project;
  project = named;
  if (moved) {
    listing++; // a list asked of the project before is not shown
    outputs = null;
    forget();
    render();
    status("");
  }
  applyStatus();
  const newer = moved || now.latest !== latest;
  latest = now.latest;
  if (newer && dialog.open && offered()) refresh();
};

// The song shown changed (app.js load): what is offered follows it, and an open dialog lists that project's outputs.
document.addEventListener("song", () => {
  const listed = outputs !== null;
  applyStatus();
  if (dialog.open && offered() && !listed) refresh();
});
