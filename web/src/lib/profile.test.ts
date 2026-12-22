import { describe, expect, it } from "vitest";
import { rulesText } from "./profile";

describe("rulesText", () => {
  it("says the diet and what to leave out", () => {
    expect(rulesText({ diet: "veg", allergens: [] })).toBe("Vegetarian");
    expect(rulesText({ diet: "veg", allergens: ["peanut"] })).toBe("Vegetarian, no peanuts");
    expect(rulesText({ diet: "nonveg", allergens: ["peanut", "dairy"] })).toBe("Non-vegetarian, no dairy or peanuts");
    expect(rulesText({ diet: null, allergens: ["egg", "soy", "dairy"] })).toBe("No dairy, soy or egg");
  });

  it("counts the rest of a long list, and says when there are no rules yet", () => {
    expect(rulesText({ diet: "jain", allergens: ["egg", "soy", "dairy", "gluten"] })).toBe("Jain, no dairy, gluten and 2 more");
    expect(rulesText({ diet: null, allergens: [] })).toBe("Set your food rules");
  });
});
