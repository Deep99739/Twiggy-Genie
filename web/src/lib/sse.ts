// Server-sent events from a fetch Response (POST /api/chat answers text/event-stream; the
// browser's EventSource can only GET). Events are `data: <json>` lines ended by a blank
// line; `:` lines are keep-alive comments.

import type { GenieEvent } from "./genie-types";

const BLANK_LINE = /\r?\n\r?\n/;

function parseBlock(block: string): GenieEvent | null {
  const data = block
    .split(/\r?\n/)
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(line.startsWith("data: ") ? 6 : 5))
    .join("\n");
  if (!data) return null;
  return JSON.parse(data) as GenieEvent;
}

/** Each event in the response body, in order, however the network splits it. */
export async function* readSse(response: Response): AsyncGenerator<GenieEvent> {
  if (!response.body) return;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let match: RegExpExecArray | null;
      while ((match = BLANK_LINE.exec(buffer)) !== null) {
        const block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        const event = parseBlock(block);
        if (event) yield event;
      }
    }
    const last = parseBlock(buffer);
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}
