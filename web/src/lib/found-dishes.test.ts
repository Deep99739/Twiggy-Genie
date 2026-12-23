import { describe, expect, it } from "vitest";
import { foundDishes, lastFind, recalledDishes } from "./found-dishes";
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

describe("the dishes Genie names come first", () => {
  const place = (id: string, name: string, ...dishes: Dish[]) => ({
    id,
    name,
    is_open: true,
    matching_dishes: dishes.map((d) => ({ ...d, restaurant_id: id })),
  });
  const result: Envelope = {
    ok: true,
    restaurants: [
      place("R001", "Chaat Hub 1", dish("D1", "Idli Sambar (Combo)"), dish("D2", "Masala Dosa")),
      place("R109", "Urban Junction 109", dish("D3", "Dabeli"), dish("D4", "Pav Bhaji (Special)"), dish("D5", "Chicken Kathi Roll")),
      place("R061", "Royal Darbar 61", dish("D6", "Pav Bhaji (Special)"), dish("D7", "Pav Bhaji (Large)"), dish("D8", "Chicken Kathi Roll")),
      place("R031", "Dosa Co 31", dish("D9", "Mysore Masala Dosa")),
    ],
  };
  const shown = (said: string) => ids(foundDishes("search_restaurants", result, said));

  it("each from the restaurant it was named with, and in the size named", () => {
    const said =
      "Chatpata dinner ke liye ye options acche hain: Royal Darbar 61 se Pav Bhaji (Large) (very spicy) ya Urban Junction 109 se Chicken Kathi Roll (medium spicy).";
    expect(shown(said).slice(0, 2)).toEqual(["D7", "D5"]);
    // The rest follow as the server ranked them, none of them twice.
    expect(shown(said)).toEqual(["D7", "D5", "D1", "D2", "D3", "D4", "D8", "D9"]);
  });

  it("whichever way round they are written", () => {
    expect(shown("How about the Chicken Kathi Roll from Royal Darbar 61, or a Dabeli from Urban Junction 109?").slice(0, 2)).toEqual(["D8", "D3"]);
    expect(shown("The chicken kathi roll sounds right.")[0]).toBe("D5"); // no place named: the first that has it
  });

  it("not a dish whose name is only part of another's", () => {
    expect(shown("Try the Mysore Masala Dosa.")[0]).toBe("D9");
    expect(shown("Nothing I found is named here.")).toEqual(shown(""));
  });
});

describe("cards that say what the reply says", () => {
  const found = (id: string, dishes: Dish[]): Extract<Part, { type: "tool_end" }> => ({
    type: "tool_end",
    id,
    name: "search_restaurants",
    ok: true,
    ms: 1,
    result: { ok: true, restaurants: [{ id: "R001", name: "Urban Junction 109", is_open: true, matching_dishes: dishes }] },
  });
  const regular = dish("D1", "Chicken Kathi Roll", { price: 115 });
  const small = dish("D2", "Chicken Kathi Roll (Regular)", { price: 92 });

  it("shows the size that goes with the price said", () => {
    const said = "Chicken Kathi Roll (Urban Junction 109) - ₹92 (very spicy). Kaunsa?";
    expect(ids(foundDishes("search_restaurants", found("a", [regular, small]).result, said))).toEqual(["D2"]);
    expect(ids(foundDishes("search_restaurants", found("a", [regular, small]).result, said.replace("92", "115")))).toEqual(["D1"]);
  });

  it("shows the search that found what is named, not a later one that found nothing", () => {
    const parts = [found("first", [small]), found("second", [])];
    expect(lastFind(parts, "No pizza. Try the Chicken Kathi Roll (₹92)?")).toBe("first");
    expect(lastFind(parts, "No pizza today.")).toBe("second");
  });

  it("does not answer a no with the rest of the menu", () => {
    const menu: Envelope = { ok: true, dishes: [dish("D7", "Dabeli")] };
    expect(foundDishes("get_menu", menu, "Is restaurant pe koi drink nahi hai.")).toEqual([]);
    expect(ids(foundDishes("get_menu", menu, "No drinks, but there is Dabeli."))).toEqual(["D7"]);
    expect(ids(foundDishes("get_menu", menu, "Here is their menu."))).toEqual(["D7"]);
  });

  it("recalls only the dishes named, from earlier in the chat", () => {
    const earlier = [found("a", [regular, small, dish("D3", "Dabeli")])];
    expect(ids(recalledDishes(earlier, "Yes, Urban Junction 109 has the Chicken Kathi Roll for ₹92."))).toEqual(["D2"]);
    expect(recalledDishes(earlier, "Your total is ₹184.")).toEqual([]);
    expect(recalledDishes(earlier, "Your cart has 4 Chicken Kathi Rolls.")).toEqual([]); // from where?
  });
});
