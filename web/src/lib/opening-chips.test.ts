import { describe, expect, it } from "vitest";
import { type OpeningChip, openingChips, usualChip } from "./opening-chips";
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
  it("names the restaurant and today's total, and sends 'my usual from …'", () => {
    expect(usualChip(USUAL)).toEqual({
      key: "usual",
      label: "Your usual from Chaat Hub 1 · ₹1,343",
      message: "my usual from Chaat Hub 1",
    });
  });

  it("is absent without a usual", () => {
    expect(usualChip(null)).toBeNull();
    expect(usualChip(undefined)).toBeNull();
  });
});

describe("openingChips", () => {
  const other: OpeningChip = { key: "s1", label: "Something warm", message: "something warm" };

  it("puts the usual first", () => {
    expect(openingChips(USUAL, [other]).map((c) => c.key)).toEqual(["usual", "s1"]);
  });

  it("is just the others without a usual, and empty with neither", () => {
    expect(openingChips(null, [other])).toEqual([other]);
    expect(openingChips(null)).toEqual([]);
  });
});
