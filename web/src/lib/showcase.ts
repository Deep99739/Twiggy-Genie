// Real dishes from the catalogue used as examples before there is a user: the home page's
// six (popular delivery dishes, one from each city we cover) and the setup page's samples.
// showcase.test.ts checks every value against the dataset.

import type { TaggedDish } from "./dishes";
import type { Allergen } from "./types";

export interface ShowcaseDish {
  /** The catalogue row; `name` leaves out its size. */
  dish_id: string;
  name: string;
  restaurant: string;
  city: string;
  price: number;
  /** Minutes to cook, without the ride. */
  minutes: number;
  veg: boolean;
  allergens: readonly Allergen[];
  /** What somebody might type to find it. */
  ask: string;
  /** What the request asked for and the dish meets, in the order card. */
  checks: readonly string[];
  /** The circle behind the plate. */
  disc: "tomato" | "gold" | "rose" | "pink";
}

export const SHOWCASE: readonly ShowcaseDish[] = [
  {
    dish_id: "D1897",
    name: "Hyderabadi Chicken Biryani",
    restaurant: "Tiffin Express 76",
    city: "Hyderabad",
    price: 228,
    minutes: 12,
    veg: false,
    allergens: [],
    ask: "Chicken biryani for dinner, under ₹250",
    checks: ["Under ₹250"],
    disc: "tomato",
  },
  {
    dish_id: "D2114",
    name: "Mysore Masala Dosa",
    restaurant: "Sweet Corner 85",
    city: "Bengaluru",
    price: 272,
    minutes: 12,
    veg: true,
    allergens: [],
    ask: "Something spicy and vegetarian under ₹300",
    checks: ["Vegetarian", "Under ₹300"],
    disc: "gold",
  },
  {
    dish_id: "D2227",
    name: "Idli Sambar",
    restaurant: "Tiffin Junction 90",
    city: "Chennai",
    price: 272,
    minutes: 10,
    veg: true,
    allergens: [],
    ask: "A light breakfast that isn't spicy",
    checks: ["Vegetarian", "Not spicy"],
    disc: "rose",
  },
  {
    dish_id: "D1832",
    name: "Medu Vada",
    restaurant: "Desi Kitchen 74",
    city: "Mumbai",
    price: 272,
    minutes: 12,
    veg: true,
    allergens: [],
    ask: "A crisp vegetarian snack",
    checks: ["Vegetarian", "Cooks in 12 minutes"],
    disc: "tomato",
  },
  {
    dish_id: "D1152",
    name: "Gulab Jamun",
    restaurant: "Coastal Point 47",
    city: "Pune",
    price: 100,
    minutes: 20,
    veg: true,
    allergens: ["dairy", "gluten"],
    ask: "Something sweet under ₹150",
    checks: ["Vegetarian", "Under ₹150"],
    disc: "pink",
  },
  {
    dish_id: "D0211",
    name: "Aloo Paratha",
    restaurant: "Dragon Express 9",
    city: "Delhi",
    price: 272,
    minutes: 20,
    veg: true,
    allergens: ["dairy", "gluten"],
    ask: "A filling vegetarian breakfast",
    checks: ["Vegetarian"],
    disc: "gold",
  },
];

/** What the order card says about a dish's allergens: who is asking is not known yet, so
 * it never says a dish is safe for them. */
export function allergenFact(allergens: readonly Allergen[]): string {
  const names = allergens.map((a) => a.replaceAll("_", " "));
  return names.length > 0 ? `Contains ${names.join(" and ")}` : "No listed allergens";
}

export type ShowcaseRule = "veg" | "dairy" | "gluten";

export const SHOWCASE_RULES: readonly { value: ShowcaseRule; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "dairy", label: "No dairy" },
  { value: "gluten", label: "No gluten" },
];

/** Why a home page plate breaks the chosen rules, or null when it can be ordered. */
export function showcaseProblem(dish: ShowcaseDish, rules: ReadonlySet<ShowcaseRule>): string | null {
  if (rules.has("veg") && !dish.veg) return "Not vegetarian";
  if (rules.has("dairy") && dish.allergens.includes("dairy")) return "Has dairy";
  if (rules.has("gluten") && dish.allergens.includes("gluten")) return "Has gluten";
  return null;
}

/** Bengaluru dishes the setup page checks against the choices being made. */
export const SAMPLE_DISHES: readonly (TaggedDish & { dish_id: string; name: string })[] = [
  { dish_id: "D0001", name: "Mysore Masala Dosa", veg_type: "veg", jain_friendly: false, allergens: [] },
  { dish_id: "D0602", name: "Paneer Butter Masala", veg_type: "veg", jain_friendly: true, allergens: ["dairy"] },
  { dish_id: "D0615", name: "Butter Chicken (Large)", veg_type: "nonveg", jain_friendly: false, allergens: ["dairy"] },
  { dish_id: "D0159", name: "Chocolate Brownie (Regular)", veg_type: "egg", jain_friendly: false, allergens: ["egg", "gluten", "dairy"] },
  { dish_id: "D0005", name: "Idli Sambar", veg_type: "veg", jain_friendly: true, allergens: [] },
  { dish_id: "D0451", name: "Veg Hakka Noodles", veg_type: "veg", jain_friendly: false, allergens: ["gluten", "soy"] },
];
