// One file from the network into one file here: the only place Bandroom connects to the internet from, for the default
// soundfont (bandroom/soundfont.py, through src/host.mts) and for optional components (src/engine.mts). Both hold what
// came to the size and SHA-256 they expect before it is used.

import { createHash } from "node:crypto";
import fs from "node:fs";

/** What the network did not give: no answer, an answer that is not the file, or one cut off. */
export class NetworkError extends Error {
  override name = "NetworkError";
}

export interface Received {
  size: number;
  sha256?: string;
  over?: boolean;
}

const IDLE_MS = 60_000; // a download that receives nothing for this long is given up

/** ``url`` received into the file ``file`` (staged, empty), up to ``limit`` bytes, written to the disk: its size and
 * SHA-256, or ``over`` when it sent more. What the file could not take fails as the file's error; anything else as what
 * the network did not give, ``stop`` included, which ends it wherever it is. */
export async function receive(url: string, file: string, limit: number, stop?: AbortSignal): Promise<Received> {
  const handle = await fs.promises.open(file, "r+"); // first: a file that cannot be opened leaves nothing waiting
  const controller = new AbortController();
  const quiet = () => controller.abort(new Error(`Nothing was received for ${IDLE_MS / 1000} seconds`));
  let idle = setTimeout(quiet, IDLE_MS);
  let failed = false;
  try {
    const signal = stop === undefined ? controller.signal : AbortSignal.any([controller.signal, stop]);
    const response = await fetch(url, { signal, redirect: "follow" });
    if (!response.ok || response.body === null) throw new NetworkError(`The server answered ${response.status} ${response.statusText}`);
    const digest = createHash("sha256");
    let size = 0;
    for await (const chunk of response.body as unknown as AsyncIterable<Uint8Array>) {
      clearTimeout(idle);
      idle = setTimeout(quiet, IDLE_MS);
      size += chunk.length;
      if (size > limit) {
        controller.abort();
        return { size, over: true };
      }
      digest.update(chunk);
      for (let at = 0; at < chunk.length;) at += (await handle.write(chunk, at, chunk.length - at)).bytesWritten;
    }
    await handle.sync();
    return { size, sha256: digest.digest("hex") };
  } catch (error) {
    failed = true;
    if (error instanceof NetworkError || typeof (error as { syscall?: unknown }).syscall === "string") throw error;
    const cause = (error as { cause?: { message?: unknown } }).cause;
    const why = typeof cause?.message === "string" ? `${(error as Error).message}: ${cause.message}` : (error as Error).message;
    throw new NetworkError(why);
  } finally {
    clearTimeout(idle);
    try {
      await handle.close();
    } catch (closing) {
      if (!failed) throw closing; // what the file could not take
      console.error(`Could not close ${file}:`, closing); // the first failure is still the one told
    }
  }
}
