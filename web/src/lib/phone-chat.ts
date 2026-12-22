// The chat on the home page's phone, from the first message to the order: what is said, in
// what order, and how long each part is left on its own.

export type ChatPart =
  | { kind: "me" | "genie"; text: string }
  | { kind: "thinking" | "dish" | "bill" | "placed" };

/** Each step adds one part. `thinking` is taken away again by the step after it. */
export const PHONE_CHAT: readonly { part: ChatPart; ms: number }[] = [
  { part: { kind: "me", text: "Something creamy for dinner" }, ms: 700 },
  { part: { kind: "thinking" }, ms: 900 },
  { part: { kind: "genie", text: "Sounds good. Veg or chicken?" }, ms: 1300 },
  { part: { kind: "me", text: "Chicken, under ₹300" }, ms: 700 },
  { part: { kind: "thinking" }, ms: 1100 },
  { part: { kind: "dish" }, ms: 2200 },
  { part: { kind: "me", text: "Yes, that one" }, ms: 700 },
  { part: { kind: "thinking" }, ms: 900 },
  { part: { kind: "bill" }, ms: 2400 },
  { part: { kind: "placed" }, ms: 0 },
];

export const LAST_STEP = PHONE_CHAT.length;

/** The parts on show after this many steps, each with its place in the chat. */
export function partsAt(step: number): { part: ChatPart; at: number }[] {
  return PHONE_CHAT.slice(0, step)
    .map(({ part }, at) => ({ part, at }))
    .filter(({ part, at }) => part.kind !== "thinking" || at === step - 1);
}
