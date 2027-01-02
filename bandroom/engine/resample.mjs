// Scratch WAV conversion for HTDemucs. The model requires a fixed rate. AudioFiles handles the sample
// formats but Core's filtered oscillator is internal to its synth voices. Run this audio work in a child
// so it blocks neither the serial Python interpreter nor MCP. Python supplies the rates and frame counts.
import { readFileSync, writeFileSync } from "node:fs";
import { core } from "./core.mjs";

const [rate, channels, frames, target, count] = process.argv.slice(2).map(Number);
const wav = core.AudioFiles.readWAV(readFileSync("input.wav"));
if (wav.sampleRate !== rate || wav.audioData.length !== channels || wav.audioData[0].length !== frames)
  throw new Error("Unexpected source WAV layout");

// Center a Blackman-windowed sinc on each output time. Leave a transition band below the lower
// Nyquist frequency, stretching the kernel when downsampling. Each fractional position repeats
// exactly (147 positions from 48 to 44.1 kHz). Normalize the filter for unity DC gain, never the audio.
const ratio = Math.min(1, target / rate);
const radius = Math.ceil(64 / ratio);
const phases = new Map();
function kernel(remainder) {
  const taps = new Float64Array(2 * radius);
  let sum = 0;
  for (let j = 0; j < taps.length; j++) {
    const x = (j + 1 - radius - remainder / target) * Math.PI;
    const angle = x * 0.96 * ratio;
    const window = 0.42 + 0.5 * Math.cos(x / radius) + 0.08 * Math.cos(2 * x / radius);
    taps[j] = window * (angle === 0 ? 1 : Math.sin(angle) / angle);
    sum += taps[j];
  }
  for (let j = 0; j < taps.length; j++) taps[j] /= sum;
  phases.set(remainder, taps);
  return taps;
}

const output = wav.audioData.map(input => {
  const samples = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    const remainder = i * rate % target;
    const first = (i * rate - remainder) / target + 1 - radius;
    const taps = phases.get(remainder) ?? kernel(remainder);
    const end = Math.min(taps.length, frames - first);
    let sample = 0;
    for (let j = Math.max(0, -first); j < end; j++) sample += taps[j] * input[first + j];
    samples[i] = sample;
  }
  return samples;
});
const bytes = core.AudioFiles.writeWAV(output, target, { format: "f32le", normalizeAudio: false });
writeFileSync("source.wav", new Uint8Array(bytes), { flag: "wx" });
