// Tool results as the chat history carries them.

import type { Envelope } from "./genie-types";

/** A result GET /api/chat cut to `{ok, code}` (tool results older than five turns): no
 * cards, and no counts, can be read from it. */
export function isTrimmed(result: Envelope | undefined): boolean {
  if (typeof result !== "object" || result === null) return false;
  return Object.keys(result).every((key) => key === "ok" || key === "code") && "code" in result;
}
