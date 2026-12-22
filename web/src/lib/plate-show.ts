// The home page's opening: a request is typed while its plate gathers out of dots, both
// hold, then the words are taken back as the plate comes apart. One clock drives both, so
// they can never drift. This file is only the timing and the geometry.

export const TYPE_MS = 60; // a letter
export const ERASE_MS = 20;
export const HOLD_MS = 2600;
/** The start of the hold, when the dots turn into the photo. */
export const SHARPEN_MS = 380;
const BLUR_MS = 160; // and back into dots
export const REST_MS = 250;
/** How much of the gathering a picked plate still shows. */
const PICK_MS = 600;

export interface ShowFrame {
  phase: "type" | "hold" | "erase" | "rest" | "over";
  /** Letters of the request on show. */
  letters: number;
  /** 0: the dots are scattered. 1: they are the plate. */
  gather: number;
  /** How much of the photo shows over the dots. */
  photo: number;
}

/** When the plate is whole. */
export function holdStart(letters: number): number {
  return letters * TYPE_MS;
}

export function pickStart(letters: number): number {
  return Math.max(0, holdStart(letters) - PICK_MS);
}

/** One dish's turn, `ms` after it began, for a request of this many letters. */
export function showFrame(ms: number, letters: number): ShowFrame {
  const typing = holdStart(letters);
  if (ms < typing) return { phase: "type", letters: Math.floor(ms / TYPE_MS), gather: ms / typing, photo: 0 };
  const held = ms - typing;
  if (held < HOLD_MS) return { phase: "hold", letters, gather: 1, photo: Math.min(1, held / SHARPEN_MS) };
  const erasing = held - HOLD_MS;
  const erase = letters * ERASE_MS;
  if (erasing < erase) {
    return {
      phase: "erase",
      letters: letters - Math.floor(erasing / ERASE_MS),
      gather: 1 - erasing / erase,
      photo: Math.max(0, 1 - erasing / BLUR_MS),
    };
  }
  return { phase: erasing - erase < REST_MS ? "rest" : "over", letters: 0, gather: 0, photo: 0 };
}

export interface Dot {
  /** Its place in the picture, from the middle: -0.5 to 0.5 each way. */
  x: number;
  y: number;
  /** 0 to 1: how late it sets off. */
  wait: number;
  /** The angle it swings in through, and how many times further out it starts. */
  turn: number;
  far: number;
}

const LATE = 0.45; // the last dot sets off this far into the gathering

/** Where a dot is, and how big (0 to 1), with the plate this far gathered. */
export function dotPlace(dot: Dot, gather: number): { x: number; y: number; size: number } {
  const t = Math.min(1, Math.max(0, (gather - dot.wait * LATE) / (1 - LATE)));
  const left = (1 - t) ** 3;
  const out = 1 + (dot.far - 1) * left;
  const angle = dot.turn * left;
  const cos = Math.cos(angle) * out;
  const sin = Math.sin(angle) * out;
  return { x: dot.x * cos - dot.y * sin, y: dot.x * sin + dot.y * cos, size: Math.min(1, t * 1.6) };
}
