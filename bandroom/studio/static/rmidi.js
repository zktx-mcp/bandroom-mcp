// The file and the assessment belong to one request. The browser passes on
// exactly the buffer the receiver checked. Only the person knows where it was saved.
import { api, fromBase64, offer, projectQuery, showError, studio } from "./app.js";

const button = document.getElementById("download-rmidi");
const result = document.getElementById("rmidi-result");

function numbers(patch) {
  return `program ${patch.program}, bank ${patch.bank}, LSB ${patch.bank_lsb}`;
}

function describe(entry) {
  const where = entry.track ?? (entry.cause === "setup" ? "Setup" : "Song");
  const move = entry.to ? ` → ${numbers(entry.to)}` : "";
  return `${where}, tick ${entry.tick}, part ${entry.part + 1} (${entry.cause}) · ${entry.sound} in ${entry.soundfont} · ${numbers(entry.from)}${move}`;
}

// ``earlier``: the title of the song asked for when another project has been served since (app.js
// ``studio.projectsServed``); the assessment is said to be that song's, not the one shown now.
function report(revision, lines, heading, earlier) {
  const of = earlier == null ? "" : ` · of "${earlier}", the song of a project served before`;
  result.hidden = !lines?.length;
  result.textContent = lines?.length ? [`RMIDI · revision ${revision}${of} · ${heading}`, ...lines.map(describe)].join("\n") : "";
}

// A request is of the song shown, and is asked for only while the studio can work on it (app.js ``studio.readiness``:
// a song read, its project the one served, the server answering): otherwise the button is off and says why, so a
// request's project and the projects served when it was asked (``asked``) are of the same song. One at a time.
let asking = false;
const why = () => (asking ? "The RMIDI file is being checked." : studio.readiness());
const offerButton = () => offer(button, why());

// The assessment shown and its error are of the song of the project served: another project served lets them go.
document.addEventListener("project", () => {
  showError(null, "rmidi");
  report(null, null);
});
document.addEventListener("readiness", offerButton);

// The file asked for is delivered whenever its answer comes: the person asked for it, and the server checked it. Its
// assessment, or its failure, is shown as the song's it was asked for.
button.addEventListener("click", async () => {
  if (why()) return;
  const label = button.textContent;
  asking = true;
  offerButton();
  button.textContent = "Checking RMIDI…";
  const asked = studio.projectsServed();
  const song = studio.song?.info.title ?? "";
  const earlier = () => (asked === studio.projectsServed() ? null : song);
  try {
    const { data, title, moves, revision } = await api(`/api/rmidi?${projectQuery(studio.song?.project)}`); // the song shown
    const url = URL.createObjectURL(new Blob([fromBase64(data)], { type: "audio/rmid" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title.replace(/[\\/:*?"<>|]/g, "_") || "song"}.rmi`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    showError(null, "rmidi");
    report(revision, moves, "Numbers changed in this file only", earlier());
  } catch (err) {
    const from = earlier();
    showError(from == null ? err : { ...err, message: `RMIDI of "${from}", the song of a project served before: ${err.message ?? err}` }, "rmidi");
    report(err.revision, err.affected, "Affected sounds", from);
  } finally {
    button.textContent = label;
    asking = false;
    offerButton();
  }
});
offerButton(); // the first status check and song read come before this script runs (index.html has the button off)
