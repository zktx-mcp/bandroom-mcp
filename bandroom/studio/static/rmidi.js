// The file and the assessment belong to one request, and come in one answer: a line of JSON (the assessment), then the
// file's own bytes, which are never read as text. The browser passes on exactly the bytes the receiver checked. Only the
// person knows where they were saved.
import { askedOf, bytes, offer, projectQuery, saveFile, showError, studio } from "./app.js";
import { hold } from "./progress.js";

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

// ``earlier``: the title of the song asked for when another project has been served since (app.js ``askedOf``); the
// assessment is said to be that song's, not the one shown now. ``absent``: what the song asks of the studio's synthesizer
// that no such file carries (``not_in_file``), by the fields that set it.
function report(revision, lines, heading, earlier, absent) {
  const of = earlier == null ? "" : ` · of "${earlier}", the song of a project served before`;
  const told = [[heading, lines?.map(describe)], ["Not in this file, which has no place for it", absent]]
    .flatMap(([what, rows]) => (rows?.length ? [`RMIDI · revision ${revision}${of} · ${what}`, ...rows] : []));
  result.hidden = !told.length;
  result.textContent = told.join("\n");
}

// A request is of the song shown, and is asked for only while the studio can work on it (app.js ``studio.readiness``:
// a song read, its project the one served, the server's status checked): otherwise the button is off and says why, so a
// request's project and the projects served when it was asked (``asked``) are of the same song. One at a time: the page is
// held until the file is handed over or refused (progress.js), and says so there.
const offerButton = () => offer(button, studio.readiness());

// The assessment shown and its error are of the song of the project served: another project served lets them go.
document.addEventListener("project", () => {
  showError(null, "rmidi");
  report(null, null);
});
document.addEventListener("readiness", offerButton);

// The file asked for is delivered whenever its answer comes: the person asked for it, and the server checked it. Its
// assessment, or its failure, is shown as the song's it was asked for.
button.addEventListener("click", async () => {
  if (studio.readiness()) return;
  const asked = askedOf("RMIDI");
  const work = hold(`Making the RMIDI file of "${asked.title}"`);
  try {
    const answer = new Uint8Array(await bytes(`/api/rmidi?${projectQuery(studio.song?.project)}`)); // the song shown
    const end = answer.indexOf(10); // the line's end: JSON keeps no line end of its own in it
    const { title, moves, revision, not_in_file: absent } = JSON.parse(new TextDecoder().decode(answer.subarray(0, end)));
    saveFile(answer.subarray(end + 1), "audio/rmid", `${title.replace(/[\\/:*?"<>|]/g, "_") || "song"}.rmi`);
    showError(null, "rmidi");
    report(revision, moves, "Numbers changed in this file only", asked.earlier(), absent);
  } catch (err) {
    showError(asked.failed(err), "rmidi");
    // The rows of a refusal are sounds, each with the numbers it asks for (core/rmidi.py), which are listed, or tracks
    // whose soundfont cannot be played (engine Performance.withheld), which the error already names, each with its reason.
    report(err.revision, err.affected?.filter((entry) => entry.from), "Affected sounds", asked.earlier());
  } finally {
    work.release();
  }
});
offerButton(); // the first status check and song read come before this script runs (index.html has the button off)
