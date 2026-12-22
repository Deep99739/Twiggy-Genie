import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { hasPlate, splitDishName } from "./dishes";
import { ASKS, PHONE_ORDER, SAMPLE_DISHES, SHOWCASE, showcaseProblem } from "./showcase";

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
  spice_level: number;
  rating: number;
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
        veg: r.veg_type === "veg",
        allergens: r.allergens,
      }).toEqual({
        name: s.name,
        restaurant: s.restaurant,
        city: s.city,
        price: s.price,
        veg: s.veg,
        allergens: [...s.allergens].sort(),
      });
      expect(hasPlate(s.name)).toBe(true);
    }
    expect(new Set(SHOWCASE.map((s) => s.city)).size).toBe(6);
  });
});

describe("what the opening asks for", () => {
  it("can be ordered, and has a picture", () => {
    for (const { words, dish } of ASKS) {
      expect(hasPlate(dish)).toBe(true);
      const under = Number(/under ₹(\d+)$/.exec(words)?.[1] ?? Infinity);
      const hottest = words.includes("very spicy") ? 4 : 0;
      const found = dishes.filter((d) => splitDishName(d.name).base === dish && d.price < under && d.spice_level >= hottest);
      expect(found.length, words).toBeGreaterThan(0);
    }
  });
});

describe("the order on the phone", () => {
  it("is a real dish at its real price, and fits what was asked for", () => {
    const r = row(PHONE_ORDER.dish_id);
    expect(PHONE_ORDER).toMatchObject({ name: r.name, restaurant: r.place?.name, city: r.place?.city, price: r.price, rating: r.rating });
    expect(r.veg_type).toBe("nonveg");
    expect(r.price).toBeLessThan(300);
    expect(hasPlate(PHONE_ORDER.name)).toBe(true);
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
