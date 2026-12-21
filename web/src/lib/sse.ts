// Server-sent events from a fetch Response (POST /api/chat answers text/event-stream; the
// browser's EventSource can only GET, and cannot see a 401 or 429). Events are optional
// `event: <name>` and `data: <json>` lines ended by a blank line; `:` lines are
// keep-alive comments.

import type { GenieEvent } from "./genie-types";

const BLANK_LINE = /\r?\n\r?\n/;

export interface SseMessage {
  /** The `event:` name; "message" when the block has none. */
  event: string;
  data: string;
}

function parseBlock(block: string): SseMessage | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith("data:")) data.push(line.slice(line.startsWith("data: ") ? 6 : 5));
    else if (line.startsWith("event:")) event = line.slice(6).trim();
  }
  return data.length ? { event, data: data.join("\n") } : null;
}

/** Each event block in the response body, in order, however the network splits it. */
export async function* readSseMessages(response: Response): AsyncGenerator<SseMessage> {
  if (!response.body) return;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let match: RegExpExecArray | null;
      while ((match = BLANK_LINE.exec(buffer)) !== null) {
        const block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        const message = parseBlock(block);
        if (message) yield message;
      }
    }
    finished = true;
    const last = parseBlock(buffer);
    if (last) yield last;
  } finally {
    // Stopped early (the consumer broke out, or a read failed): cancel the body so the
    // connection is closed rather than left open behind a released lock.
    if (!finished) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

/** Each Genie event in the response body, in order. */
export async function* readSse(response: Response): AsyncGenerator<GenieEvent> {
  for await (const message of readSseMessages(response)) yield JSON.parse(message.data) as GenieEvent;
}
