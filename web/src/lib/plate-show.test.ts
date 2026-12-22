import { describe, expect, it } from "vitest";
import { ERASE_MS, HOLD_MS, REST_MS, SHARPEN_MS, TYPE_MS, dotPlace, holdStart, pickStart, showFrame } from "./plate-show";

const LETTERS = 20;
const typed = LETTERS * TYPE_MS;

describe("showFrame", () => {
  it("types the request while the plate gathers, and ends both together", () => {
    expect(showFrame(0, LETTERS)).toMatchObject({ phase: "type", letters: 0, gather: 0, photo: 0 });
    const half = showFrame(typed / 2, LETTERS);
    expect(half).toMatchObject({ phase: "type", letters: LETTERS / 2, photo: 0 });
    expect(half.gather).toBeCloseTo(0.5);
    expect(showFrame(typed, LETTERS)).toMatchObject({ phase: "hold", letters: LETTERS, gather: 1 });
  });

  it("sharpens into the photo and holds it", () => {
    expect(showFrame(typed + SHARPEN_MS, LETTERS).photo).toBe(1);
    expect(showFrame(typed + HOLD_MS - 1, LETTERS)).toMatchObject({ phase: "hold", letters: LETTERS, gather: 1, photo: 1 });
  });

  it("takes the words back as the plate comes apart, then rests and ends", () => {
    const erase = LETTERS * ERASE_MS;
    const middle = showFrame(typed + HOLD_MS + erase / 2, LETTERS);
    expect(middle).toMatchObject({ phase: "erase", letters: LETTERS / 2, photo: 0 });
    expect(middle.gather).toBeCloseTo(0.5);
    expect(showFrame(typed + HOLD_MS + erase + 1, LETTERS)).toMatchObject({ phase: "rest", letters: 0, gather: 0 });
    expect(showFrame(typed + HOLD_MS + erase + REST_MS, LETTERS).phase).toBe("over");
  });

  it("starts a picked plate just before it is whole", () => {
    expect(showFrame(pickStart(LETTERS), LETTERS).phase).toBe("type");
    expect(holdStart(LETTERS) - pickStart(LETTERS)).toBeLessThanOrEqual(600);
    expect(pickStart(2)).toBe(0);
  });
});

describe("dotPlace", () => {
  const dot = { x: 0.3, y: -0.2, wait: 0.5, turn: 0.8, far: 1.4 };
  it("starts away from its place with no size, and ends exactly on it", () => {
    const start = dotPlace(dot, 0);
    expect(start.size).toBe(0);
    expect(Math.hypot(start.x, start.y)).toBeGreaterThan(Math.hypot(dot.x, dot.y));
    const end = dotPlace(dot, 1);
    expect(end.x).toBeCloseTo(dot.x);
    expect(end.y).toBeCloseTo(dot.y);
    expect(end.size).toBe(1);
  });
});
