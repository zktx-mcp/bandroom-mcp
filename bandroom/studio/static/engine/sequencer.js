// How the studio's sequencers play a song, the same in the page (playback.js) and in the server's engine run
// (bandroom/engine/held.mjs): from its first event as written, not skipped ahead to the first note, and once.
export const SEQUENCER_START = Object.freeze({ skipToFirstNoteOn: false, loopCount: 0 });
