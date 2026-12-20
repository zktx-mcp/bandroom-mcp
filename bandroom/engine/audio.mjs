// The common audio output: the studio's own song processor (studio/static/engine/worklet.js, its SongProcessor), run
// here on the engine file held.mjs has loaded through the page's import map, and driven as the page drives it when Play
// starts the song at its beginning (playback.js): a prepare request through tick 0, the supply of the banks it names
// and the performance's schedule, then one process() call per render quantum. It is not another renderer: the
// processor, its engine instance and its dispatcher are the studio's, unchanged, and nothing is muted or previewed.
//
// Input (held.mjs audio): the job {"rate", "schedule", "banks": [{"id", "role", "sha256", "size"}], "performance",
// "start", "end"}, "start" and "end" in seconds on the song's time map, and each bank's bytes. The processor renders
// from frame 0 in whole quanta until it has rendered through the end or the song has ended; the processor's dispatcher
// turns the two times into frames (ScheduleCursor.frameOf), and the output stops where the song's last group is
// delivered, as the studio's does. A sample that is not a finite number fails the run.
// Output on stdout: one line of JSON {"start": first frame, "frames": frame count}, then the frames' samples,
// interleaved left and right, as 32-bit floats in this machine's byte order.

const QUANTUM = 128; // the frames of one render quantum (Web Audio 1.0)

export async function commonAudio(job, banks) {
  let answers = []; // what the processor has said since they were last read
  const processors = new Map();
  // What an audio worklet scope gives a processor module: the rate, the clock, registration and a port.
  globalThis.sampleRate = job.rate;
  globalThis.currentTime = 0;
  globalThis.registerProcessor = (name, type) => processors.set(name, type);
  globalThis.AudioWorkletProcessor = class {
    constructor() {
      this.port = { onmessage: null, postMessage: (data) => answers.push(data) };
    }
  };
  const { SONG_PROCESSOR_NAME } = await import(new URL("../studio/static/engine/worklet.js", import.meta.url).href);
  const processor = new (processors.get(SONG_PROCESSOR_NAME))();
  while (!processor.port.onmessage) await new Promise((resolve) => setTimeout(resolve, 0));
  const send = (data) => processor.port.onmessage({ data });
  // What the processor said since the last read, and only that: a failure is thrown.
  const heard = () => {
    const now = answers;
    answers = [];
    const failed = now.find((a) => a.type === "failed");
    if (failed) throw new Error(failed.error.message);
    return now;
  };

  send({ type: "prepare", generation: 1, performance: job.performance, banks: job.banks.map(({ id, role, sha256 }) => ({ id, role, sha256 })),
         target: { tick: 0, seconds: 0 } });
  const need = heard().find((a) => a.type === "need");
  if (need) {
    const add = Object.fromEntries(need.banks.map((id) => [id, banks.find((bank) => bank.id === id).bytes]));
    send({ type: "supply", generation: 1, add, ...(need.schedule ? { schedule: job.schedule } : {}) });
    heard();
  }

  // One render quantum's output, cleared before each (the engine adds to it), as the browser hands it to the processor.
  const left = new Float32Array(QUANTUM);
  const right = new Float32Array(QUANTUM);
  let start, end, samples;
  let frames = 0; // the frames from start kept so far
  for (let frame = 0; ; frame += QUANTUM) {
    left.fill(0);
    right.fill(0);
    processor.process([], [[left, right]]);
    globalThis.currentTime += QUANTUM / job.rate;
    const said = heard();
    if (start === undefined) {
      const cursor = processor.live?.cursor;
      if (!cursor) throw new Error("The song processor did not start the song");
      start = cursor.frameOf(job.start);
      end = cursor.frameOf(job.end);
      samples = new Float32Array(Math.max(0, end - start) * 2);
    }
    const ended = said.find((a) => a.type === "ended");
    // only the frames of this quantum from the start to the end, and none after the song's last group
    const stop = Math.min(frame + QUANTUM, end, ended ? ended.frame : Infinity);
    for (let at = Math.max(frame, start); at < stop; at++) {
      const l = left[at - frame];
      const r = right[at - frame];
      if (!Number.isFinite(l) || !Number.isFinite(r)) throw new Error(`The song processor's output is not a number at frame ${at}`);
      samples[2 * frames] = l;
      samples[2 * frames + 1] = r;
      frames += 1;
    }
    if (ended || frame + QUANTUM >= end) break;
  }

  process.stdout.write(JSON.stringify({ start, frames }) + "\n");
  process.stdout.write(Buffer.from(samples.buffer, 0, frames * 2 * 4));
}
