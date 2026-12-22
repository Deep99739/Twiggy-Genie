// The timing of the home page's opening: one request is taken back and the next one typed,
// while the dish for the first softens into the dish for the second. One clock drives both.

export const TYPE_MS = 55; // a letter
export const ERASE_MS = 24;
/** Between the last letter going and the first one coming. */
export const GAP_MS = 160;
export const SWAP_MS = 1000;
export const HOLD_MS = 3400;

export interface AskingFrame {
  /** Whose words are on show, and how many letters of them. */
  words: "last" | "next";
  letters: number;
  /** 0: the last dish. 1: the next one. */
  swap: number;
  over: boolean;
}

/** Slow to leave and slow to arrive. */
function ease(t: number): number {
  return t * t * (3 - 2 * t);
}

/** `ms` into a dish's turn, for the last request and the next one of these many letters. */
export function askingFrame(ms: number, before: number, letters: number): AskingFrame {
  const erase = before * ERASE_MS;
  const typing = ms - erase - GAP_MS;
  const swap = ease(Math.min(1, Math.max(0, (ms - erase / 2) / SWAP_MS)));
  if (ms < erase) return { words: "last", letters: before - Math.floor(ms / ERASE_MS), swap, over: false };
  return {
    words: "next",
    letters: Math.min(letters, Math.max(0, Math.floor(typing / TYPE_MS))),
    swap,
    over: typing >= letters * TYPE_MS + HOLD_MS,
  };
}
