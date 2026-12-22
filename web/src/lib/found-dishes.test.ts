import { describe, expect, it } from "vitest";
import { foundDishes, lastFind } from "./found-dishes";
import type { Dish, Envelope, Part } from "./genie-types";

const dish = (id: string, name: string, more: Partial<Dish> = {}): Dish => ({
  id,
  restaurant_id: "R001",
  name,
  veg_type: "veg",
  spice_level: 1,
  allergens: [],
  price: 100,
  rating: 4.5,
  eta_minutes: 20,
  compatible: true,
  blocked_reasons: [],
  ...more,
});
const ids = (all: readonly Dish[]) => all.map((d) => d.id);

describe("foundDishes", () => {
  it("lists a search's dishes with where each comes from, open places only", () => {
    const result: Envelope = {
      ok: true,
      restaurants: [
        { id: "R001", name: "Chaat Hub 1", is_open: true, matching_dishes: [dish("D1", "Masala Dosa")] },
        { id: "R002", name: "Shut", is_open: false, matching_dishes: [dish("D2", "Idli Sambar")] },
      ],
    };
    const found = foundDishes("search_restaurants", result);
    expect(ids(found)).toEqual(["D1"]);
    expect(found[0]?.restaurant_name).toBe("Chaat Hub 1");
  });

  it("offers this city's dishes when the match is far away", () => {
    const result: Envelope = {
      ok: true,
      scope: "other_cities",
      restaurants: [{ id: "R9", name: "Far", is_open: true, matching_dishes: [dish("D9", "Crab Masala")] }],
      similar_in_city: [dish("D3", "Fish Fry")],
    };
    expect(ids(foundDishes("search_restaurants", result))).toEqual(["D3"]);
  });

  it("shows a dish once per restaurant, whatever its sizes, and never one that breaks a rule", () => {
    const result: Envelope = {
      ok: true,
      dishes: [
        dish("D1", "Kung Pao Chicken (Regular)"),
        dish("D2", "Kung Pao Chicken (Large)"),
        dish("D3", "Kung Pao Chicken", { restaurant_id: "R002" }),
        dish("D4", "Lemon Rice", { compatible: false }),
      ],
    };
    expect(ids(foundDishes("get_menu", result))).toEqual(["D1", "D3"]);
  });

  it("takes suggestions, and nothing from other tools, failures or odd shapes", () => {
    const ideas: Envelope = { ok: true, suggestions: [{ headline: "Hot soup", dishes: [dish("D1", "Tomato Soup")] }, null] };
    expect(ids(foundDishes("get_suggestions", ideas))).toEqual(["D1"]);
    expect(foundDishes("view_cart", ideas)).toEqual([]);
    expect(foundDishes("get_menu", { ok: false })).toEqual([]);
    expect(foundDishes("get_menu", { ok: true, dishes: "no" })).toEqual([]);
    expect(foundDishes("search_restaurants", { ok: true, restaurants: [null, {}] })).toEqual([]);
  });
});

describe("lastFind", () => {
  const end = (id: string, name: string): Part => ({ type: "tool_end", id, name, ok: true, ms: 1, result: { ok: true } });

  it("is the last search, menu or suggestions of the turn", () => {
    expect(lastFind([end("a", "search_restaurants"), end("b", "get_menu"), end("c", "add_to_cart")])).toBe("b");
    expect(lastFind([end("a", "add_to_cart")])).toBeNull();
  });

  it("is none once the turn shows an order to confirm: the choice is made", () => {
    const preview: Part = { type: "preview", stage: "confirm", preview: {} as never };
    expect(lastFind([end("a", "search_restaurants"), preview])).toBeNull();
  });
});
