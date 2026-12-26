// The studio's web server (`bandroom-mcp studio`): node:http on this computer's own address only. Each request is
// handed whole to Bandroom's Python (bandroom/studio/server.py handle), which checks its Host and Origin and gives the
// whole answer: its status, headers and body, sent here as it is.

import http from "node:http";
import type { PyodideInterface } from "pyodide";
import { callPython } from "./python.mjs";

const MODULE = "bandroom.studio.server";

function listen(server: http.Server, port: number, host: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const failed = (error: Error) => {
      server.off("listening", done);
      reject(error);
    };
    const done = () => {
      server.off("error", failed);
      resolve();
    };
    server.once("error", failed);
    server.once("listening", done);
    server.listen(port, host);
  });
}

/** Serve the studio bandroom.studio.server set up (``settings``: the address and the ports to try, in order) until
 * Ctrl+C; when no port can be listened on, the command fails as Python tells it. */
export async function serveStudio(pyodide: PyodideInterface, settings: Record<string, unknown>): Promise<void> {
  const address = settings.host as string;
  const ports = settings.ports as number[];
  const answer = (request: http.IncomingMessage, response: http.ServerResponse) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => chunks.push(chunk));
    request.on("end", async () => {
      let status: number;
      let headers: Record<string, string>;
      let body: Uint8Array;
      try {
        const received = new Uint8Array(Buffer.concat(chunks));
        const [code, told, bytes] = (await callPython(pyodide, MODULE, "handle", request.method ?? "", request.url ?? "", JSON.stringify(request.headers), received)) as [number, string, Uint8Array];
        status = code;
        headers = JSON.parse(told) as Record<string, string>;
        body = bytes;
      } catch (error) {
        process.stderr.write(`studio: ${request.method} ${request.url}: ${error instanceof Error ? error.stack ?? error.message : String(error)}\n`);
        status = 500;
        body = Buffer.from(JSON.stringify({ error: { code: "INTERNAL_ERROR", message: "The studio server could not complete the request", where: null, hint: "Reload the page; `bandroom-mcp doctor` checks the project." } }));
        headers = { "Content-Type": "application/json; charset=utf-8", "Content-Length": String(body.length), "Cache-Control": "no-store" };
      }
      response.writeHead(status, headers);
      response.end(body);
    });
  };
  let code = "EADDRINUSE";
  for (const port of ports) {
    const server = http.createServer(answer); // one server per port tried: one that failed to listen is not used again
    try {
      await listen(server, port, address);
    } catch (error) {
      code = (error as NodeJS.ErrnoException).code ?? code;
      continue;
    }
    await callPython(pyodide, MODULE, "opened", port);
    process.on("SIGINT", () => {
      server.close();
      process.exit(0);
    });
    return;
  }
  const tried = pyodide.toPy(ports);
  try {
    process.exitCode = (await callPython(pyodide, MODULE, "not_opened", tried, code)) as number;
  } finally {
    tried.destroy();
  }
}
