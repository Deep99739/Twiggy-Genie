import { describe, expect, it } from "vitest";
import { ERASE_MS, GAP_MS, HOLD_MS, SWAP_MS, TYPE_MS, askingFrame } from "./asking-show";

const BEFORE = 20;
const LETTERS = 26;
const erased = BEFORE * ERASE_MS;
const typed = erased + GAP_MS + LETTERS * TYPE_MS;

describe("askingFrame", () => {
  it("takes the last request back, then types the next one", () => {
    expect(askingFrame(0, BEFORE, LETTERS)).toMatchObject({ words: "last", letters: BEFORE, swap: 0, over: false });
    expect(askingFrame(erased / 2, BEFORE, LETTERS)).toMatchObject({ words: "last", letters: BEFORE / 2 });
    expect(askingFrame(erased + 1, BEFORE, LETTERS)).toMatchObject({ words: "next", letters: 0 });
    expect(askingFrame(typed + 1, BEFORE, LETTERS)).toMatchObject({ words: "next", letters: LETTERS, over: false });
  });

  it("changes the dish while the words change, with neither ever fully gone", () => {
    const swapAt = (ms: number) => askingFrame(ms, BEFORE, LETTERS).swap;
    // Half way when the first new letters come.
    const middle = erased / 2 + SWAP_MS / 2;
    expect(swapAt(middle)).toBeCloseTo(0.5);
    expect(Math.abs(middle - (erased + GAP_MS))).toBeLessThan(250);
    expect(swapAt(typed)).toBe(1);
    let last = 0;
    for (let ms = 0; ms < typed; ms += 16) {
      expect(swapAt(ms)).toBeGreaterThanOrEqual(last);
      expect(swapAt(ms) - last).toBeLessThan(0.06); // no jump between two frames
      last = swapAt(ms);
    }
  });

  it("holds the finished request before moving on", () => {
    expect(askingFrame(typed + HOLD_MS - 1, BEFORE, LETTERS).over).toBe(false);
    expect(askingFrame(typed + HOLD_MS, BEFORE, LETTERS).over).toBe(true);
  });

  it("starts the first dish at once, with nothing to take back", () => {
    expect(askingFrame(1, 0, LETTERS)).toMatchObject({ words: "next", letters: 0 });
    expect(askingFrame(SWAP_MS, 0, LETTERS).swap).toBe(1);
  });
});
