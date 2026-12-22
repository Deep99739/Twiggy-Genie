import { describe, expect, it } from "vitest";
import { containsText, dishDetail, dishPhoto, fitProblem, hasPhoto, pictured, plateFor, splitDishName } from "./dishes";

describe("splitDishName", () => {
  it("separates the size a menu writes in brackets", () => {
    expect(splitDishName("Butter Chicken (Large)")).toEqual({ base: "Butter Chicken", size: "Large" });
    expect(splitDishName("Idli Sambar")).toEqual({ base: "Idli Sambar", size: null });
  });
});

describe("dishPhoto", () => {
  it("shows a photo only for the dish it is a photo of", () => {
    expect(hasPhoto("Mysore Masala Dosa")).toBe(true);
    expect(hasPhoto("Mysore Masala Dosa (Regular)")).toBe(true);
    expect(hasPhoto("Paneer Biryani")).toBe(false);
    expect(dishPhoto("Mysore Masala Dosa")).not.toBe(dishPhoto("Masala Dosa"));
  });

  it("serves anything else on an empty plate, whatever it is called", () => {
    const empty = dishPhoto(null);
    expect(empty).toContain("emptyplate");
    for (const name of ["Prawn Curry", "", "constructor", "__proto__"]) expect(dishPhoto(name)).toBe(empty);
  });

  it("has a small version of every plate for rows", () => {
    expect(dishPhoto("Idli Sambar", "small")).toContain("small");
    expect(dishPhoto("Idli Sambar", "large")).not.toContain("small");
  });
});

describe("plateFor", () => {
  it("takes the first dish with a photo, then a dish every such kitchen cooks", () => {
    expect(plateFor("North Indian", ["Jeera Rice", "Aloo Paratha"])).toBe("Aloo Paratha");
    expect(plateFor("South Indian", ["Lemon Rice"])).toBe("Idli Sambar");
  });

  it("never puts chicken on a plate the search did not return", () => {
    expect(plateFor("Biryani", ["Veg Dum Biryani"])).toBeNull();
    expect(plateFor("Seafood", [])).toBeNull();
  });
});

describe("dishDetail", () => {
  it("says the size, the heat and the time in words", () => {
    expect(dishDetail({ name: "Dal Makhani (Regular)", spice_level: 0, eta_minutes: 31 })).toBe("Regular, not spicy, 31 min");
    expect(dishDetail({ name: "Idli Sambar", spice_level: 4, eta_minutes: 20 })).toBe("Very spicy, 20 min");
  });

  it("says when the time is only the cooking", () => {
    expect(dishDetail({ name: "Idli Sambar", spice_level: 0, eta_minutes: 10 }, "cooking")).toBe("Not spicy, 10 min to cook");
  });
});

describe("fitProblem", () => {
  const dosa = { veg_type: "veg", jain_friendly: false, allergens: [] };
  const brownie = { veg_type: "egg", jain_friendly: false, allergens: ["egg", "gluten", "dairy"] };
  const chicken = { veg_type: "nonveg", jain_friendly: false, allergens: ["dairy"] };
  const none = new Set<never>();

  it("follows the diet", () => {
    expect(fitProblem(dosa, "veg", none)).toBeNull();
    expect(fitProblem(dosa, "jain", none)).toBe("Not Jain friendly");
    expect(fitProblem(brownie, "veg", none)).toBe("Has egg");
    expect(fitProblem(brownie, "eggetarian", none)).toBeNull();
    expect(fitProblem(chicken, "eggetarian", none)).toBe("Not vegetarian");
    expect(fitProblem(chicken, "nonveg", none)).toBeNull();
  });

  it("names an allergen first, whatever the diet", () => {
    expect(fitProblem(chicken, "nonveg", new Set(["dairy"]))).toBe("Has dairy");
    expect(fitProblem({ ...dosa, allergens: ["tree_nut"] }, "nonveg", new Set(["tree_nut"]))).toBe("Has tree nuts");
  });

  it("only checks allergies before a diet is chosen", () => {
    expect(fitProblem(chicken, null, none)).toBeNull();
    expect(fitProblem(chicken, null, new Set(["dairy"]))).toBe("Has dairy");
  });
});

describe("containsText", () => {
  it("lists the allergens in words", () => {
    expect(containsText([])).toBe("");
    expect(containsText(["tree_nut", "dairy"])).toBe(". Contains tree nut, dairy");
  });
});

describe("pictured", () => {
  it("skips dishes with no photo and values that are not names", () => {
    expect(pictured([undefined, 7, "Prawn Curry", "Idli Sambar (Large)", "Dal Makhani"])).toBe("Idli Sambar (Large)");
    expect(pictured([])).toBeNull();
  });
});
