import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { hasPhoto, splitDishName } from "./dishes";
import { SAMPLE_DISHES, SHOWCASE, showcaseProblem } from "./showcase";

const data = (file: string) =>
  JSON.parse(readFileSync(new URL(`../../../twiggy_genie_v1_Dataset/${file}`, import.meta.url), "utf8"));

interface Row {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  allergens: string[];
  price: number;
  prep_minutes: number;
}
const dishes: Row[] = data("dishes.json");
const restaurants: { id: string; name: string; city: string }[] = data("restaurants.json");

/** The row, its restaurant and its city, with the size left off the name. */
function row(id: string) {
  const dish = dishes.find((d) => d.id === id);
  if (!dish) throw new Error(`no dish ${id}`);
  const place = restaurants.find((r) => r.id === dish.restaurant_id);
  return { ...dish, name: splitDishName(dish.name).base, allergens: [...dish.allergens].sort(), place };
}

describe("the dishes the home page shows", () => {
  it("are real rows of the catalogue, at their real prices, one per city", () => {
    for (const s of SHOWCASE) {
      const r = row(s.dish_id);
      expect({
        name: r.name,
        restaurant: r.place?.name,
        city: r.place?.city,
        price: r.price,
        minutes: r.prep_minutes,
        veg: r.veg_type === "veg",
        allergens: r.allergens,
      }).toEqual({
        name: s.name,
        restaurant: s.restaurant,
        city: s.city,
        price: s.price,
        minutes: s.minutes,
        veg: s.veg,
        allergens: [...s.allergens].sort(),
      });
      expect(hasPhoto(s.name)).toBe(true);
    }
    expect(new Set(SHOWCASE.map((s) => s.city)).size).toBe(6);
  });
});

describe("showcaseProblem", () => {
  const find = (name: string) => SHOWCASE.find((s) => s.name === name) as (typeof SHOWCASE)[number];
  it("checks a plate against the chosen rules", () => {
    expect(showcaseProblem(find("Hyderabadi Chicken Biryani"), new Set(["veg"]))).toBe("Not vegetarian");
    expect(showcaseProblem(find("Gulab Jamun"), new Set(["dairy"]))).toBe("Has dairy");
    expect(showcaseProblem(find("Aloo Paratha"), new Set(["gluten"]))).toBe("Has gluten");
    expect(showcaseProblem(find("Mysore Masala Dosa"), new Set(["veg", "dairy", "gluten"]))).toBeNull();
  });
});

describe("the setup page's sample dishes", () => {
  it("carry the catalogue's own tags", () => {
    for (const s of SAMPLE_DISHES) {
      const r = row(s.dish_id);
      expect({ name: r.name, veg_type: r.veg_type, jain_friendly: r.jain_friendly, allergens: r.allergens }).toEqual({
        name: splitDishName(s.name).base,
        veg_type: s.veg_type,
        jain_friendly: s.jain_friendly,
        allergens: [...s.allergens].sort(),
      });
    }
  });
});
