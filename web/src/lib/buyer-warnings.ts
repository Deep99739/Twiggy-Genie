// What the server wants a buyer to read before ordering: a restaurant a long way off, an
// allergy the menus do not list, a group dish outside the host's own diet.

import type { Message } from "./types";

/** The one such message that is written for an assistant, not for the person reading. */
const FOR_ASSISTANTS = "untrusted_content";
const GROUP_ALLERGY =
  "Someone in the group has an allergy that menus don't list, so it can't be checked. Confirm with the restaurant before ordering.";

export function buyerWarnings(messages: unknown): string[] {
  if (!Array.isArray(messages)) return [];
  return (messages as (Partial<Message> | null)[])
    .filter((m) => m?.severity === "requires_buyer_review" && typeof m.content === "string")
    .map((m) => (m?.content?.includes(FOR_ASSISTANTS) ? GROUP_ALLERGY : (m?.content ?? "")));
}
