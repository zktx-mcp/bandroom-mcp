// The network of the processes test/engine.test.mjs starts, loaded into them before they run (NODE_OPTIONS --import): no
// request leaves this computer. Every address asked for is written down (`asked` in BANDROOM_TEST_NETWORK), and answered as
// `answer.json` there says as it is asked: with the bytes of `file`, or not at all when it names none; half of them first
// and the rest only once there is a file `go` (`hold`); and cut off after the half (`cut`).
import fs from "node:fs";
import path from "node:path";
import { setTimeout as pause } from "node:timers/promises";

const folder = process.env.BANDROOM_TEST_NETWORK;

globalThis.fetch = async (url, { signal } = {}) => {
  fs.appendFileSync(path.join(folder, "asked"), `${url}\n`);
  const { file, hold, cut } = JSON.parse(fs.readFileSync(path.join(folder, "answer.json"), "utf8"));
  if (file === null) throw new TypeError("fetch failed", { cause: new Error("no route to host") });
  const bytes = new Uint8Array(fs.readFileSync(file));
  const half = bytes.length >> 1;
  return new Response(new ReadableStream({
    async start(body) {
      signal?.addEventListener("abort", () => body.error(signal.reason), { once: true });
      body.enqueue(bytes.slice(0, half));
      while (hold && !fs.existsSync(path.join(folder, "go"))) {
        if (signal?.aborted) return;
        await pause(20);
      }
      if (signal?.aborted) return;
      if (cut) {
        body.error(new TypeError("terminated"));
        return;
      }
      body.enqueue(bytes.slice(half));
      body.close();
    },
  }));
};
