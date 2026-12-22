import { describe, expect, it } from "vitest";
import { ERASE_MS, GAP_MS, HOLD_MS, TYPE_MS, askingFrame } from "./asking-show";

const BEFORE = 20;
const LETTERS = 26;
const erased = BEFORE * ERASE_MS;
const typed = erased + GAP_MS + LETTERS * TYPE_MS;

describe("askingFrame", () => {
  it("takes the last request back, then types the next one", () => {
    expect(askingFrame(0, BEFORE, LETTERS)).toMatchObject({ words: "last", letters: BEFORE, over: false });
    expect(askingFrame(erased / 2, BEFORE, LETTERS)).toMatchObject({ words: "last", letters: BEFORE / 2 });
    expect(askingFrame(erased + 1, BEFORE, LETTERS)).toMatchObject({ words: "next", letters: 0 });
    expect(askingFrame(typed + 1, BEFORE, LETTERS)).toMatchObject({ words: "next", letters: LETTERS, over: false });
  });

  it("holds the finished request before moving on", () => {
    expect(askingFrame(typed + HOLD_MS - 1, BEFORE, LETTERS).over).toBe(false);
    expect(askingFrame(typed + HOLD_MS, BEFORE, LETTERS).over).toBe(true);
  });

  it("starts the first dish at once, with nothing to take back", () => {
    expect(askingFrame(1, 0, LETTERS)).toMatchObject({ words: "next", letters: 0 });
  });
});
