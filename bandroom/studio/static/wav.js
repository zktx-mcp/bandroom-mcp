// The finished song's WAV file: the server's common audio output of the whole song, as Play plays it (/api/song.wav).
// The browser saves it where the person chooses; the server writes nothing into the project for it. A refusal (lyrics
// parts switched on with no render of them as they are now, a track whose soundfont cannot be played) is shown as the
// server says it, naming them and what to do; nothing is rendered or switched off for it here (M and Sing do that).
import { askedOf, bytes, offer, projectQuery, saveFile, showError, studio } from "./app.js";

const button = document.getElementById("download-wav");

// A request is of the song shown, and is asked for only while the studio can work on it (app.js ``studio.readiness``):
// otherwise the button is off and says why. One at a time: the server makes the whole song for each.
let asking = false;
const why = () => (asking ? "The WAV file is being made." : studio.readiness());
const offerButton = () => offer(button, why());

document.addEventListener("project", () => showError(null, "wav")); // a refusal shown is of the project served before
document.addEventListener("readiness", offerButton);

// The file asked for is delivered whenever its answer comes: the person asked for it. A failure is shown as the
// song's it was asked for (app.js ``askedOf``).
button.addEventListener("click", async () => {
  if (why()) return;
  const label = button.textContent;
  asking = true;
  offerButton();
  button.textContent = "Making WAV…";
  const asked = askedOf("WAV");
  try {
    saveFile(await bytes(`/api/song.wav?${projectQuery(studio.song?.project)}`), "audio/wav", "common.wav"); // the song shown
    showError(null, "wav");
  } catch (err) {
    showError(asked.failed(err), "wav");
  } finally {
    button.textContent = label;
    asking = false;
    offerButton();
  }
});
offerButton(); // the first status check and song read come before this script runs (index.html has the button off)
