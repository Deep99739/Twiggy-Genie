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
  veg: boolean;
  allergens: readonly Allergen[];
}

export const SHOWCASE: readonly ShowcaseDish[] = [
  {
    dish_id: "D1897",
    name: "Hyderabadi Chicken Biryani",
    restaurant: "Tiffin Express 76",
    city: "Hyderabad",
    price: 228,
    veg: false,
    allergens: [],
  },
  {
    dish_id: "D2114",
    name: "Mysore Masala Dosa",
    restaurant: "Sweet Corner 85",
    city: "Bengaluru",
    price: 272,
    veg: true,
    allergens: [],
  },
  {
    dish_id: "D2227",
    name: "Idli Sambar",
    restaurant: "Tiffin Junction 90",
    city: "Chennai",
    price: 272,
    veg: true,
    allergens: [],
  },
  {
    dish_id: "D1832",
    name: "Medu Vada",
    restaurant: "Desi Kitchen 74",
    city: "Mumbai",
    price: 272,
    veg: true,
    allergens: [],
  },
  {
    dish_id: "D1152",
    name: "Gulab Jamun",
    restaurant: "Coastal Point 47",
    city: "Pune",
    price: 100,
    veg: true,
    allergens: ["dairy", "gluten"],
  },
  {
    dish_id: "D0211",
    name: "Aloo Paratha",
    restaurant: "Dragon Express 9",
    city: "Delhi",
    price: 272,
    veg: true,
    allergens: ["dairy", "gluten"],
  },
];

/** What people ask for in the home page's opening, and the dish that is drawn for it. */
export const ASKS: readonly { words: string; dish: string }[] = [
  { words: "Vada pav under ₹100", dish: "Vada Pav" },
  { words: "Hot medu vada for breakfast", dish: "Medu Vada" },
  { words: "Gulab jamun under ₹150", dish: "Gulab Jamun" },
  { words: "Masala dosa under ₹200", dish: "Masala Dosa" },
  { words: "Pani puri, very spicy", dish: "Pani Puri" },
  { words: "Chicken biryani under ₹250", dish: "Hyderabadi Chicken Biryani" },
];

/** The order made in the chat on the home page's phone, with the bill the server gives it. */
export const PHONE_ORDER = {
  dish_id: "D0416",
  name: "Butter Chicken",
  restaurant: "Masala Kitchen 17",
  city: "Pune",
  rating: 4.9,
  price: 286,
  delivery: 0,
  /** Until it arrives. */
  minutes: 27,
} as const;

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
