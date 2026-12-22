// The timing of the typed requests in the home page's opening: one is taken back and the
// next one typed. The dish changes at the start of a turn, as the old words go (home.css).

export const TYPE_MS = 55; // a letter
export const ERASE_MS = 24;
/** Between the last letter going and the first one coming. */
export const GAP_MS = 160;
export const HOLD_MS = 3400;

export interface AskingFrame {
  /** Whose words are on show, and how many letters of them. */
  words: "last" | "next";
  letters: number;
  over: boolean;
}

/** `ms` into a dish's turn, for the last request and the next one of these many letters. */
export function askingFrame(ms: number, before: number, letters: number): AskingFrame {
  const erase = before * ERASE_MS;
  const typing = ms - erase - GAP_MS;
  if (ms < erase) return { words: "last", letters: before - Math.floor(ms / ERASE_MS), over: false };
  return {
    words: "next",
    letters: Math.min(letters, Math.max(0, Math.floor(typing / TYPE_MS))),
    over: typing >= letters * TYPE_MS + HOLD_MS,
  };
}
