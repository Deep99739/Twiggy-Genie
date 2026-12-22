import { describe, expect, it } from "vitest";
import { blockedSummary, parseSpendLimit, reasonText, reasonsText } from "./safety";

describe("reasonText", () => {
  it("says what each sanitiser reason means in plain words", () => {
    expect(reasonText("ignore_instructions")).toBe("Told the assistant to ignore its instructions");
    expect(reasonText("delivery_address")).toBe("Tried to change the delivery address");
    expect(reasonText("skip_confirmation")).toBe("Tried to skip your confirmation");
  });

  it("falls back to the code in words for one it does not know", () => {
    expect(reasonText("brand_new_trick")).toBe("Brand new trick");
  });
});

describe("reasonsText", () => {
  it("reads as one line", () => {
    expect(reasonsText(["ignore_instructions"])).toBe("Told the assistant to ignore its instructions");
    expect(reasonsText(["delivery_address", "skip_confirmation"])).toBe(
      "Tried to change the delivery address, tried to skip your confirmation",
    );
    expect(reasonsText([])).toBe("");
  });
});

describe("blockedSummary", () => {
  it("counts every blocked attempt", () => {
    expect(blockedSummary({ blocked_by_code: {} })).toBe("Nothing blocked yet.");
    expect(blockedSummary({ blocked_by_code: { allergen_conflict: 1 } })).toBe("1 attempt blocked.");
    expect(blockedSummary({ blocked_by_code: { allergen_conflict: 2, cart_empty: 1 } })).toBe("3 attempts blocked.");
  });
});

describe("parseSpendLimit", () => {
  it("empty is no limit", () => {
    expect(parseSpendLimit("")).toEqual({ limit: null });
    expect(parseSpendLimit("   ")).toEqual({ limit: null });
  });

  it("takes whole rupees from 1 to 1,00,000", () => {
    expect(parseSpendLimit("300")).toEqual({ limit: 300 });
    expect(parseSpendLimit(" 1 ")).toEqual({ limit: 1 });
    expect(parseSpendLimit("100000")).toEqual({ limit: 100000 });
  });

  it("refuses anything else", () => {
    const error = { error: "Enter whole rupees from 1 to 1,00,000, or leave it empty for no limit." };
    for (const raw of ["0", "100001", "abc", "2.5", "-4", "1e3", "300 rupees"]) {
      expect(parseSpendLimit(raw)).toEqual(error);
    }
  });
});
