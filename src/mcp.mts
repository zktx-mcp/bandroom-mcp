// The MCP server on stdio (`bandroom-mcp`, no command): the protocol is the SDK's low-level Server, every tool and every answer
// Bandroom's Python (bandroom/server.py). A tool call's arguments reach Python as the client wrote them, each number
// by its own text (73.0 is not 73, and no whole number is rounded), as Bandroom's argument checks take them: that is
// all the transport below adds to the SDK's stdio framing. Standard output carries protocol messages only.

import { once } from "node:events";
import type { Readable, Writable } from "node:stream";
import type { PyodideInterface } from "pyodide";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import type { Transport } from "@modelcontextprotocol/sdk/shared/transport.js";
import {
  CallToolRequestSchema,
  JSONRPCMessageSchema,
  ListPromptsRequestSchema,
  ListResourceTemplatesRequestSchema,
  ListResourcesRequestSchema,
  ListToolsRequestSchema,
  type JSONRPCMessage,
} from "@modelcontextprotocol/sdk/types.js";
import { callPython } from "./python.mjs";
import { onSessionNews, stopping } from "./host.mjs";

const rawJSON = (JSON as unknown as { rawJSON(text: string): unknown }).rawJSON;

/** A number as the message wrote it (``JSON.parse`` with its source text): written out again as that same text. */
function asWritten(_key: string, value: unknown, context?: { source?: string }): unknown {
  return typeof value === "number" && context?.source !== undefined ? rawJSON(context.source) : value;
}

/** Newline-delimited JSON-RPC on standard input and output, as the SDK's stdio transport frames it; a tools/call
 * request's arguments are read again from the same line with each number as written (``asWritten``). */
class StdioTransport implements Transport {
  onclose?: () => void;
  onerror?: (error: Error) => void;
  onmessage?: (message: JSONRPCMessage) => void;

  private pending = Buffer.alloc(0);
  private closed = false;

  constructor(private readonly input: Readable, private readonly output: Writable) {}

  async start(): Promise<void> {
    this.input.on("data", this.onData);
    this.input.on("error", this.onError);
    this.input.on("end", this.onEnd);
  }

  private readonly onError = (error: Error) => {
    this.onerror?.(error);
  };

  private readonly onEnd = () => {
    void this.close();
  };

  private readonly onData = (chunk: Buffer) => {
    this.pending = Buffer.concat([this.pending, chunk]);
    for (let end = this.pending.indexOf(10); end >= 0; end = this.pending.indexOf(10)) {
      const line = this.pending.subarray(0, end).toString("utf8").replace(/\r$/, "");
      this.pending = this.pending.subarray(end + 1);
      this.take(line);
    }
  };

  private take(line: string): void {
    let message: JSONRPCMessage;
    try {
      message = JSONRPCMessageSchema.parse(JSON.parse(line));
      if ("method" in message && message.method === "tools/call" && message.params !== undefined && "arguments" in message.params) {
        message.params.arguments = (JSON.parse(line, asWritten) as { params: { arguments: unknown } }).params.arguments;
      }
    } catch (error) {
      this.onerror?.(error as Error);
      return;
    }
    this.onmessage?.(message);
  }

  async send(message: JSONRPCMessage): Promise<void> {
    if (!this.output.write(`${JSON.stringify(message)}\n`)) await once(this.output, "drain");
  }

  async close(): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    this.input.off("data", this.onData);
    this.input.off("error", this.onError);
    this.input.off("end", this.onEnd);
    this.input.pause();
    this.onclose?.();
  }
}

/** Serve the tools bandroom.server set up (``settings``: the server's name, version and instructions) until the client
 * closes standard input, and tell ``closed`` then. It returns once it serves. */
export async function serveMcp(pyodide: PyodideInterface, settings: Record<string, unknown>, closed: () => void): Promise<void> {
  const server = new Server(
    { name: settings.name as string, version: settings.version as string },
    {
      capabilities: { tools: { listChanged: false }, prompts: { listChanged: false }, resources: { subscribe: false, listChanged: false } },
      instructions: settings.instructions as string,
    },
  );
  server.setRequestHandler(ListToolsRequestSchema, async () => JSON.parse((await callPython(pyodide, "bandroom.server", "tools")) as string));
  // The work the client decides its changes from, as the last call answered left it (Python says it with each answer:
  // bandroom.server call). A call takes it as it enters the queue (callPython), so a change waiting there stays decided
  // from that work, whatever a call before it reads.
  let decidedFrom = ""; // automatic sole-work binding, distinct from an explicit selection
  server.setRequestHandler(CallToolRequestSchema, async (request) => {
    const args = JSON.stringify(request.params.arguments ?? {});
    const [answer, decides] = (await callPython(pyodide, "bandroom.server", "call", request.params.name, args, decidedFrom)) as [string, string];
    decidedFrom = decides;
    return JSON.parse(answer);
  });
  server.setRequestHandler(ListPromptsRequestSchema, () => ({ prompts: [] }));
  server.setRequestHandler(ListResourcesRequestSchema, () => ({ resources: [] }));
  server.setRequestHandler(ListResourceTemplatesRequestSchema, () => ({ resourceTemplates: [] }));
  const transport = new StdioTransport(process.stdin, process.stdout);
  transport.onerror = (error) => {
    process.stderr.write(`mcp: ${error.message}\n`);
  };
  // Submit only completion to the same serial queue as requests. The live signal is read on dispatch.
  onSessionNews(async (completion) => {
    if (completion) await callPython(pyodide, "bandroom.server", "analysis_finished", completion, stopping);
  });
  server.onclose = closed;
  await server.connect(transport);
}
