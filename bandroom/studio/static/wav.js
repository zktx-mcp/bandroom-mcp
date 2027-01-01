// The finished song's WAV file: the server's common audio output of the whole song, as Play plays it (/api/song.wav).
// The browser saves it where the person chooses; the server writes nothing into the project for it. Vocal tracks the
// song read names as switched on with no render keep the button off (below); a refusal the server gives (those tracks
// while that is not known, a track whose soundfont cannot be played) is shown as the server says it, naming them and
// what to do. Nothing is rendered or switched off for it here (M and Sing do that).
import { askedOf, bytes, offer, projectQuery, saveFile, showError, studio } from "./app.js";
import { hold } from "./progress.js";
import { unready } from "./singing.js";

const button = document.getElementById("download-wav");
const status = document.getElementById("wav-status");

// Why the file is not asked for now, or null: the one rule for the button, the line under the bar and the click. A
// request is of the song shown, and is asked for only while the studio can work on it (app.js ``studio.readiness``,
// said as the button's title); then not while vocal tracks Play waits for are known (singing.js ``unready``: switched
// on, with no render, which the server refuses the file for, VOCALS_NOT_RENDERED), said on the line too. While those
// are not known it is asked for, and the server decides. One at a time: the page is held until the file is handed over
// or refused (progress.js), and says so there.
function blocked() {
  const why = studio.readiness();
  if (why) return { why, shown: false };
  const names = unready()?.map((v) => v.track);
  const action = studio.lockReason() ? "Work locked. Mute or unlock and render" : "Render or mute";
  return names?.length ? { why: `${action} before downloading WAV: ${names.join(", ")}`, shown: true } : null;
}
function offerButton() {
  const now = blocked();
  const line = now?.shown ? now.why : "";
  offer(button, now?.why ?? null);
  status.hidden = !line;
  if (status.textContent !== line) status.textContent = line; // a status said again only when it changes
}

document.addEventListener("project", () => showError(null, "wav")); // a refusal shown is of the project served before
for (const event of ["readiness", "song", "mutes"]) document.addEventListener(event, offerButton);

// The file asked for is delivered whenever its answer comes: the person asked for it. A failure is shown as the
// song's it was asked for (app.js ``askedOf``).
button.addEventListener("click", async () => {
  if (blocked()) return;
  const asked = askedOf("WAV");
  const work = hold(`Making the WAV file of "${asked.title}"`);
  try {
    saveFile(await bytes(`/api/song.wav?${projectQuery(studio.song?.project)}`), "audio/wav", asked.downloads.wav); // the song shown
    showError(null, "wav");
  } catch (err) {
    showError(asked.failed(err), "wav");
  } finally {
    work.release();
  }
});
offerButton(); // the first status check and song read come before this script runs (index.html has the button off)
