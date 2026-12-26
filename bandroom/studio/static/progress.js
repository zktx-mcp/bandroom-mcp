// The progress window: one dialog that holds the whole page while something the page was asked for is made: a render
// (singing.js), or the RMIDI or WAV file of a download (rmidi.js, wav.js). It shows only what is being made, the step it
// is at and how far that is when that is known, and how long the window has been open, and offers nothing: no control,
// and Esc does not close it; any other dialog open under it is out of sight meanwhile (studio.css), as it was left. Each
// work holds the page while it goes on (``hold``) and lets it go when it ends (``release``); the window closes when the
// last lets go. As it opens, the page is told ("page-held"): a gesture pressed before ends there, as each one's own
// cancel ends it, with nothing saved.
//
// Two works can hold it at once: a download pressed while a render still makes its checks, before that one holds the
// page. Each keeps its own words, and the window shows those of the one that took hold last, so they are always of a
// work going on.

const $ = (id) => document.getElementById(id);
const dialog = $("progress-dialog");
const barEl = $("progress-bar");
const works = []; // the works holding the page, in the order they took hold: {title, text, progress}
let since = 0; // when the window opened
let ticking = null;

function tick() {
  const s = Math.floor((performance.now() - since) / 1000);
  $("progress-elapsed").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} so far`;
}

function draw() {
  const { title, text, progress } = works.at(-1);
  $("progress-title").textContent = title;
  $("progress-step").textContent = text;
  if (progress) Object.assign(barEl, { max: progress.total, value: progress.done });
  else barEl.removeAttribute("value"); // how far it is is not known: the bar shows it going on
}

// Whether a work holds the page now.
export const pageHeld = () => works.length > 0;

// Hold the page for a work, `title` saying what is being made. What it answers is that work's hold: ``show`` changes its
// words (`text`: its step; `progress`: {done, total} of that step, when known), and ``release`` ends it.
export function hold(title) {
  const work = { title, text: "", progress: null };
  works.push(work);
  draw();
  if (works.length === 1) {
    since = performance.now();
    tick();
    ticking = setInterval(tick, 1000);
    document.dispatchEvent(new CustomEvent("page-held"));
    dialog.showModal();
  }
  return {
    show(title, text, progress = null) {
      Object.assign(work, { title, text, progress });
      draw();
    },
    release() {
      works.splice(works.indexOf(work), 1);
      if (works.length) return draw();
      clearInterval(ticking);
      ticking = null;
      dialog.close();
    },
  };
}

// Esc closes nothing: the dialog is ``closedby="none"`` (index.html). A page may refuse Esc only once at a time (a browser
// closes the dialog when it is pressed again), so this alone is for a browser that does not know that attribute.
dialog.addEventListener("cancel", (e) => e.preventDefault());
