import { describe, expect, it } from "vitest";
import { type OpeningChip, openingChips, suggestionChips, usualChip } from "./opening-chips";
import type { Usual } from "./types";

const USUAL: Usual = {
  order_id: "ord_1",
  restaurant_id: "R001",
  restaurant_name: "Chaat Hub 1",
  lines: [{ dish_id: "D0001", name: "Mysore Masala Dosa", quantity: 1 }],
  times_ordered: 2,
  last_ordered_at: "2026-12-21T10:00:00+00:00",
  total_now: 1343,
};

describe("usualChip", () => {
  it("names the restaurant and today's total, and sends just 'my usual'", () => {
    expect(usualChip(USUAL)).toEqual({
      key: "usual",
      label: "Your usual from Chaat Hub 1, ₹1,343",
      message: "my usual",
      dish: "Mysore Masala Dosa",
    });
  });

  it("is absent without a usual", () => {
    expect(usualChip(null)).toBeNull();
    expect(usualChip(undefined)).toBeNull();
  });
});

describe("openingChips", () => {
  const other: OpeningChip = { key: "s1", label: "Something warm", message: "something warm", dish: null };

  it("puts the usual first", () => {
    expect(openingChips(USUAL, [other]).map((c) => c.key)).toEqual(["usual", "s1"]);
  });

  it("is just the others without a usual, and empty with neither", () => {
    expect(openingChips(null, [other])).toEqual([other]);
    expect(openingChips(null)).toEqual([]);
  });
});

describe("suggestionChips", () => {
  const suggestion = (headline: string) => ({ headline, reason: "r", dishes: [] });

  it("shows each headline and sends 'Show me <headline>'", () => {
    expect(suggestionChips([suggestion("Quick lunch")])).toEqual([
      { key: "suggestion-0", label: "Quick lunch", message: "Show me Quick lunch", dish: null },
    ]);
  });

  it("pictures the first dish there is a photo of, ignoring anything malformed", () => {
    const dishes = [null, 7, {}, { name: 3 }, { name: "Lemon Rice" }, { name: "Idli Sambar (Special)" }];
    expect(suggestionChips([{ headline: "Quick lunch", reason: "r", dishes }])[0]?.dish).toBe("Idli Sambar (Special)");
  });

  it("keeps at most three, after the usual", () => {
    const four = ["A", "B", "C", "D"].map(suggestion);
    expect(suggestionChips(four).map((c) => c.label)).toEqual(["A", "B", "C"]);
    expect(openingChips(USUAL, suggestionChips(four)).map((c) => c.label)).toEqual([
      "Your usual from Chaat Hub 1, ₹1,343",
      "A",
      "B",
      "C",
    ]);
  });

  it("skips headlines that are not strings instead of failing", () => {
    const odd = [{ headline: 5 }, { headline: null }, {}, suggestion("Quick lunch")] as never[];
    expect(suggestionChips(odd).map((c) => c.label)).toEqual(["Quick lunch"]);
  });

  it("skips blank headlines", () => {
    expect(suggestionChips([suggestion("  "), suggestion("Dinner favourites")]).map((c) => c.message)).toEqual([
      "Show me Dinner favourites",
    ]);
  });
});
