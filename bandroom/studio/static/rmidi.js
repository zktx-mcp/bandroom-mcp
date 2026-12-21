// The file and the assessment belong to one request. The browser passes on
// exactly the buffer the receiver checked. Only the person knows where it was saved.
import { api, fromBase64, projectQuery, showError, studio } from "./app.js";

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

function report(revision, lines, heading) {
  result.hidden = !lines?.length;
  result.textContent = lines?.length ? [`RMIDI · revision ${revision} · ${heading}`, ...lines.map(describe)].join("\n") : "";
}

button.addEventListener("click", async () => {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Checking RMIDI…";
  try {
    const { data, title, moves, revision } = await api(`/api/rmidi?${projectQuery(studio.song?.project)}`); // the song shown
    const url = URL.createObjectURL(new Blob([fromBase64(data)], { type: "audio/rmid" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title.replace(/[\\/:*?"<>|]/g, "_") || "song"}.rmi`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    showError(null, "rmidi");
    report(revision, moves, "Numbers changed in this file only");
  } catch (err) {
    showError(err, "rmidi");
    report(err.revision, err.affected, "Affected sounds");
  } finally {
    button.textContent = label;
    button.disabled = false;
  }
});
