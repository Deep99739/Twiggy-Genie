import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  containsText,
  coverDish,
  cuisineDish,
  dishDetail,
  dishPhoto,
  fitProblem,
  groupDishes,
  hasPlate,
  pictured,
  platePhoto,
  sharedAllergens,
  splitDishName,
} from "./dishes";
import { PHOTO_CREDITS, licenceUrl } from "./photo-credits";

const DATA = new URL("../../../twiggy_genie_v1_Dataset/", import.meta.url);
const catalogue = JSON.parse(readFileSync(new URL("dishes.json", DATA), "utf8")) as {
  restaurant_id: string;
  name: string;
  veg_type: string;
}[];
const restaurants = JSON.parse(readFileSync(new URL("restaurants.json", DATA), "utf8")) as {
  id: string;
  city: string;
  cuisine: string;
}[];
const dishNames = [...new Set(catalogue.map((d) => splitDishName(d.name).base))];

describe("splitDishName", () => {
  it("separates the size a menu writes in brackets", () => {
    expect(splitDishName("Butter Chicken (Large)")).toEqual({ base: "Butter Chicken", size: "Large" });
    expect(splitDishName("Idli Sambar")).toEqual({ base: "Idli Sambar", size: null });
  });

  it("keeps brackets that belong to the dish", () => {
    expect(splitDishName("Veg Thali (Coastal)")).toEqual({ base: "Veg Thali (Coastal)", size: null });
    expect(splitDishName("Veg Thali (Coastal) (Combo)")).toEqual({ base: "Veg Thali (Coastal)", size: "Combo" });
  });
});

describe("dishPhoto", () => {
  it("has a photo of every dish in the catalogue, in both sizes, with its credit", () => {
    expect(dishNames.filter((n) => dishPhoto(n) === null || dishPhoto(n, "large") === null)).toEqual([]);
    expect(PHOTO_CREDITS.map((c) => c.dish).sort()).toEqual([...dishNames].sort());
    for (const c of PHOTO_CREDITS) {
      expect(c.author, c.dish).not.toBe("");
      expect(c.source, c.dish).toMatch(/^https:\/\//);
      expect(c.licence, c.dish).toMatch(/^CC(0| BY(-SA)? \d\.\d)$/); // reuse and changes allowed
    }
    expect(licenceUrl("CC BY-SA 4.0")).toBe("https://creativecommons.org/licenses/by-sa/4.0/");
    expect(licenceUrl("CC BY 2.0")).toBe("https://creativecommons.org/licenses/by/2.0/");
    expect(licenceUrl("CC0")).toBe("https://creativecommons.org/publicdomain/zero/1.0/");
  });

  it("is one photo per dish, whatever its size", () => {
    expect(dishPhoto("Mysore Masala Dosa (Regular)")).toBe(dishPhoto("Mysore Masala Dosa"));
    expect(dishPhoto("Mysore Masala Dosa")).not.toBe(dishPhoto("Masala Dosa"));
    const files = readdirSync(new URL("../assets/photos/", import.meta.url)).filter((f) => f.endsWith(".webp"));
    expect(files).toHaveLength(dishNames.length);
  });

  it("is null for anything it has no photo of", () => {
    for (const name of [null, "", "Pizza", "constructor", "__proto__", "../secret"]) expect(dishPhoto(name)).toBeNull();
    expect(pictured(["Pizza", 3, null, "Dal Makhani (Large)"])).toBe("Dal Makhani (Large)");
  });
});

describe("platePhoto", () => {
  it("serves an unknown dish on an empty plate", () => {
    const empty = platePhoto(null);
    expect(empty).toContain("emptyplate");
    for (const name of ["Prawn Curry", "", "constructor", "__proto__"]) expect(platePhoto(name)).toBe(empty);
    expect(hasPlate("Idli Sambar (Large)")).toBe(true);
    expect(hasPlate("Prawn Curry")).toBe(false);
  });
});

describe("coverDish", () => {
  it("takes a dish the search found there first", () => {
    expect(coverDish("North Indian", "R049", ["Jeera Rice", "Aloo Paratha"])).toBe("Jeera Rice");
  });

  it("is the same every time for one place, and varies between places", () => {
    expect(coverDish("South Indian", "R001")).toBe(coverDish("South Indian", "R001"));
    expect(new Set(["R001", "R025", "R049"].map((id) => coverDish("South Indian", id))).size).toBe(3);
  });

  it("does not repeat one photo down a city's list", () => {
    const covers = new Map<string, (string | null)[]>();
    for (const r of restaurants) covers.set(`${r.city}, ${r.cuisine}`, [...(covers.get(`${r.city}, ${r.cuisine}`) ?? []), coverDish(r.cuisine, r.id)]);
    for (const [place, dishes] of covers) {
      if (dishes.length > 1) expect(new Set(dishes).size, place).toBeGreaterThan(1);
      for (const dish of dishes) expect(dishes.filter((d) => d === dish).length, `${dish} in ${place}`).toBeLessThanOrEqual(3);
    }
  });

  it("only pictures a place with a dish it cooks, and keeps meat for seafood places", () => {
    const menus = new Map<string, Set<string>>();
    for (const d of catalogue) menus.set(d.restaurant_id, (menus.get(d.restaurant_id) ?? new Set()).add(splitDishName(d.name).base));
    for (const r of restaurants) {
      const cover = coverDish(r.cuisine, r.id) ?? "none";
      expect(menus.get(r.id), `${r.id} ${cover}`).toContain(cover);
      expect(menus.get(r.id)).toContain(cuisineDish(r.cuisine));
      if (r.cuisine !== "Seafood") expect(catalogue.find((d) => d.name.startsWith(cover))?.veg_type).toBe("veg");
    }
  });

  it("has nothing for a cuisine it does not know", () => {
    expect(coverDish("Martian", "R001")).toBeNull();
  });
});

describe("groupDishes", () => {
  const menu = [{ name: "Rasmalai (Large)" }, { name: "Gulab Jamun" }, { name: "Rasmalai" }];

  it("puts one dish's sizes together, in the menu's order", () => {
    expect(groupDishes(menu)).toEqual([
      { name: "Rasmalai", dishes: [menu[0], menu[2]] },
      { name: "Gulab Jamun", dishes: [menu[1]] },
    ]);
  });
});

describe("sharedAllergens", () => {
  it("speaks for a group only when every dish in it agrees", () => {
    expect(sharedAllergens([{ allergens: ["dairy", "gluten"] }, { allergens: ["gluten", "dairy"] }])).toEqual(["dairy", "gluten"]);
    expect(sharedAllergens([{ allergens: [] }, { allergens: [] }])).toEqual([]);
    expect(sharedAllergens([{ allergens: ["dairy"] }, { allergens: [] }])).toBeNull();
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
    expect(containsText(["tree_nut", "dairy"])).toBe("Contains tree nut, dairy");
  });
});
