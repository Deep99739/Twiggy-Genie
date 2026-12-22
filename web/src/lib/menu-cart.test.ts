import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { conflictWith, dishCount } from "./menu-cart";

describe("conflictWith", () => {
  const conflict = (details: unknown) =>
    new ApiError(409, "cart_restaurant_conflict", "set replace_cart", { ok: false, error: { details } });

  it("names the restaurant whose cart would be lost", () => {
    expect(conflictWith(conflict({ current_restaurant: { id: "R001", name: "Chaat Hub 1" } }))).toBe("Chaat Hub 1");
  });

  it("still asks when the name is missing", () => {
    expect(conflictWith(conflict({ current_restaurant: { id: "R001", name: null } }))).toBe("another restaurant");
    expect(conflictWith(conflict(undefined))).toBe("another restaurant");
  });

  it("is null for any other failure", () => {
    expect(conflictWith(new ApiError(409, "allergen_conflict", "no"))).toBeNull();
    expect(conflictWith(new Error("x"))).toBeNull();
  });
});

describe("dishCount", () => {
  it("counts in words", () => {
    expect(dishCount(1)).toBe("1 dish");
    expect(dishCount(3)).toBe("3 dishes");
  });
});
