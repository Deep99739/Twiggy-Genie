import { describe, expect, it } from "vitest";
import { approvedText, isUnderway, orderTitle } from "./order-words";

describe("orderTitle", () => {
  const line = (name: string, quantity = 1) => ({ name, quantity });

  it("names up to two dishes, then counts the rest", () => {
    expect(orderTitle([line("Idli Sambar")])).toBe("Idli Sambar");
    expect(orderTitle([line("Idli Sambar", 2), line("Medu Vada")])).toBe("2 × Idli Sambar, Medu Vada");
    expect(orderTitle([line("A"), line("B"), line("C"), line("D")])).toBe("A, B and 2 more");
    expect(orderTitle([])).toBe("");
  });
});

describe("isUnderway", () => {
  it("is true until an order is delivered or cancelled", () => {
    expect((["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"] as const).every(isUnderway)).toBe(true);
    expect((["DELIVERED", "CANCELLED"] as const).some(isUnderway)).toBe(false);
  });
});

describe("approvedText", () => {
  it("says how your yes reached Twiggy, and never credits you with an assistant's word", () => {
    const all = (["web", "genie", "form", "site", "assistant"] as const).map(approvedText);
    expect(new Set(all).size).toBe(5);
    expect(all.every((t) => t !== null)).toBe(true);
    expect(approvedText("assistant")).toBe("Your assistant told us you said yes.");
  });

  it("says nothing when it was not kept", () => {
    expect(approvedText(null)).toBeNull();
    expect(approvedText(undefined)).toBeNull();
  });
});
