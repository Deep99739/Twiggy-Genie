import { describe, expect, it } from "vitest";
import { readSse, readSseMessages } from "./sse";

/** A streamed Response that delivers `chunks` as separate network reads. */
function streamed(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { headers: { "content-type": "text/event-stream" } });
}

async function collect(response: Response): Promise<unknown[]> {
  const events: unknown[] = [];
  for await (const event of readSse(response)) events.push(event);
  return events;
}

describe("readSse", () => {
  it("parses an event split across two chunks", async () => {
    const events = await collect(streamed(['data: {"type":"te', 'xt","delta":"Hi"}\n\n']));
    expect(events).toEqual([{ type: "text", delta: "Hi" }]);
  });

  it("parses two events in one chunk", async () => {
    const events = await collect(streamed(['data: {"type":"text","delta":"a"}\n\ndata: {"type":"done"}\n\n']));
    expect(events).toEqual([{ type: "text", delta: "a" }, { type: "done" }]);
  });

  it("splits the blank line itself across chunks and skips keep-alive comments", async () => {
    const events = await collect(
      streamed([': ping\n\ndata: {"type":"text","delta":"₹343"}\n', '\ndata: {"type":"done"}\r\n\r\n']),
    );
    expect(events).toEqual([{ type: "text", delta: "₹343" }, { type: "done" }]);
  });

  it("keeps a multi-byte character split between chunks", async () => {
    const bytes = new TextEncoder().encode('data: {"type":"text","delta":"₹"}\n\n');
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, 31));
        controller.enqueue(bytes.slice(31));
        controller.close();
      },
    });
    expect(await collect(new Response(body))).toEqual([{ type: "text", delta: "₹" }]);
  });

  it("reads a last event that has no trailing blank line", async () => {
    expect(await collect(streamed(['data: {"type":"done"}']))).toEqual([{ type: "done" }]);
  });
});

describe("readSseMessages", () => {
  it("reads event names, defaulting to message", async () => {
    const messages = [];
    const response = streamed(['event: cart\ndata: {"version":1}\n\n: ping\n\ndata: {"a":1}\n\n']);
    for await (const m of readSseMessages(response)) messages.push(m);
    expect(messages).toEqual([
      { event: "cart", data: '{"version":1}' },
      { event: "message", data: '{"a":1}' },
    ]);
  });

  it("cancels the body when the consumer stops early", async () => {
    let cancelled = false;
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('data: {"type":"done"}\n\n'));
      },
      cancel() {
        cancelled = true;
      },
    });
    for await (const event of readSse(new Response(body))) {
      expect(event).toEqual({ type: "done" });
      break;
    }
    expect(cancelled).toBe(true);
  });
});
