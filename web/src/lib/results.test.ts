import { describe, expect, it } from "vitest";
import { isTrimmed } from "./results";

describe("isTrimmed", () => {
  it("knows a result cut to {ok, code} from a whole one", () => {
    expect(isTrimmed({ ok: true, code: null })).toBe(true);
    expect(isTrimmed({ ok: false, code: "allergen_conflict" })).toBe(true);
    expect(isTrimmed({ ok: true, restaurants: [] })).toBe(false);
    expect(isTrimmed({ ok: false, error: { code: "x", message: "y" } })).toBe(false);
    expect(isTrimmed(undefined)).toBe(false);
  });
});
