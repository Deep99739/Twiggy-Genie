// How dishes look and read: their photo, their size, and in words how hot they are and
// whether they fit a diet. The server decides what may be ordered; this only describes.

import { ALLERGENS } from "./profile";
import type { Allergen, Diet } from "./types";

const PLATES = import.meta.glob<string>("../assets/dishes/**/*.webp", { eager: true, query: "?url", import: "default" });
const PHOTOS = import.meta.glob<string>("../assets/photos/**/*.webp", { eager: true, query: "?url", import: "default" });

/** The dishes cut out on their plates, for the home, sign-in and setup pages. */
const PLATE_OF = new Map<string, string>([
  ["Mysore Masala Dosa", "dosa"],
  ["Masala Dosa", "mdosa"],
  ["Idli Sambar", "idli"],
  ["Medu Vada", "vada"],
  ["Pav Bhaji", "pavbhaji"],
  ["Vada Pav", "vadapav"],
  ["Pani Puri", "panipuri"],
  ["Veg Hakka Noodles", "noodles"],
  ["Paneer Butter Masala", "pbm"],
  ["Butter Chicken", "butterchicken"],
  ["Dal Makhani", "dalmakhani"],
  ["Aloo Paratha", "paratha"],
  ["Chocolate Brownie", "brownie"],
  ["Gulab Jamun", "gulab"],
  ["Hyderabadi Chicken Biryani", "biryani"],
]);
const EMPTY_PLATE = "emptyplate";

/** Dishes every kitchen of that cuisine in the catalogue cooks, to picture it with. All
 * vegetarian, except at a seafood place. */
const HOUSE_DISHES = new Map<string, readonly string[]>([
  ["South Indian", ["Masala Dosa", "Idli Sambar", "Medu Vada", "Mysore Masala Dosa", "Rava Upma"]],
  ["North Indian", ["Paneer Butter Masala", "Chole Bhature", "Dal Makhani", "Kadai Paneer", "Aloo Paratha"]],
  ["Street Food", ["Pav Bhaji", "Pani Puri", "Vada Pav", "Bhel Puri", "Dabeli"]],
  ["Chinese", ["Veg Hakka Noodles", "Chilli Paneer", "Veg Manchurian", "Schezwan Fried Rice"]],
  ["Desserts", ["Gulab Jamun", "Rasmalai", "Fruit Custard"]],
  ["Biryani", ["Veg Dum Biryani", "Paneer Biryani"]],
  ["Healthy", ["Quinoa Salad", "Paneer Tikka Salad", "Sprouts Chaat"]],
  ["Seafood", ["Prawn Curry", "Fish Fry", "Crab Masala"]],
]);

/** "Butter Chicken (Large)" is Butter Chicken, size Large. "Veg Thali (Coastal)" is a dish of
 * its own: only the four sizes the catalogue uses are taken off. */
export function splitDishName(name: string): { base: string; size: string | null } {
  const match = /^(.*?) \((Regular|Large|Special|Combo)\)$/.exec(name);
  return match ? { base: match[1] ?? name, size: match[2] ?? null } : { base: name, size: null };
}

export type PhotoSize = "small" | "large";

/** The URL of a true photo of this dish: "small" (240px) for rows, "large" (960px) for cards.
 * null when there is none. */
export function dishPhoto(name: string | null, size: PhotoSize = "small"): string | null {
  if (!name) return null;
  const slug = splitDishName(name)
    .base.toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
  return PHOTOS[`../assets/photos/${size === "small" ? "small/" : ""}${slug}.webp`] ?? null;
}

/** The first of these dishes there is a photo of; null when there is none. Takes anything, as
 * suggestions arrive loosely typed. */
export function pictured(names: readonly unknown[]): string | null {
  return names.find((n): n is string => typeof n === "string" && dishPhoto(n) !== null) ?? null;
}

/** The dish to picture a restaurant with: one the search found there, else one of its
 * cuisine's own. Goes by the restaurant's number, so a place always looks the same. One
 * city's places of one cuisine are mostly numbered 24 apart, so that is the step between
 * dishes: a smaller one can give the whole list the same photo. */
export function coverDish(cuisine: string, restaurantId: string, found: readonly string[] = []): string | null {
  const house = HOUSE_DISHES.get(cuisine) ?? [];
  const number = Number(/\d+/.exec(restaurantId)?.[0] ?? 0);
  return pictured(found) ?? house[Math.floor(number / 24) % house.length] ?? null;
}

/** The cuisine's best-known dish, for its button. */
export function cuisineDish(cuisine: string): string | null {
  return HOUSE_DISHES.get(cuisine)?.[0] ?? null;
}

/** The dish on its plate, or the empty plate. */
export function platePhoto(name: string | null, size: PhotoSize = "small"): string {
  const file = (name && PLATE_OF.get(splitDishName(name).base)) || EMPTY_PLATE;
  return PLATES[`../assets/dishes/${size === "small" ? "small/" : ""}${file}.webp`] ?? "";
}

/** Both sizes of the plate, for an <img> that also says how wide it is shown (`sizes`). */
export function platePhotoSet(name: string | null): string {
  return `${platePhoto(name, "small")} 240w, ${platePhoto(name, "large")} 900w`;
}

export function hasPlate(name: string): boolean {
  return PLATE_OF.has(splitDishName(name).base);
}

export interface DishGroup<D> {
  name: string;
  /** The sizes and recipes of this one dish, in the menu's order. */
  dishes: D[];
}

/** A menu lists one dish many times, in different sizes and strengths. Grouped, each dish is
 * shown once with its choices under it. */
export function groupDishes<D extends { name: string }>(dishes: readonly D[]): DishGroup<D>[] {
  const groups = new Map<string, D[]>();
  for (const dish of dishes) {
    const { base } = splitDishName(dish.name);
    const group = groups.get(base);
    if (group) group.push(dish);
    else groups.set(base, [dish]);
  }
  return [...groups].map(([name, all]) => ({ name, dishes: all }));
}

/** The allergens, when every one of these dishes has the same; null when they differ. */
export function sharedAllergens(dishes: readonly { allergens: readonly string[] }[]): readonly string[] | null {
  const key = (all: readonly string[]) => [...all].sort().join();
  const [first] = dishes;
  return first && dishes.every((d) => key(d.allergens) === key(first.allergens)) ? first.allergens : null;
}

const HEAT = ["not spicy", "mild", "medium spice", "spicy", "very spicy", "extremely spicy"];

/** "Regular, very spicy, 20 min". A group's guests are told the "cooking" time only: the
 * ride would say how far away the host is. */
export function dishDetail(
  dish: { name: string; spice_level: number; eta_minutes: number },
  time: "arrival" | "cooking" = "arrival",
): string {
  const minutes = `${dish.eta_minutes} min${time === "cooking" ? " to cook" : ""}`;
  const text = [splitDishName(dish.name).size, HEAT[dish.spice_level], minutes].filter(Boolean).join(", ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "Contains tree nut, dairy", or "" for a dish with no allergens listed. */
export function containsText(allergens: readonly string[]): string {
  return allergens.length > 0 ? `Contains ${allergens.join(", ").replaceAll("_", " ")}` : "";
}

export interface TaggedDish {
  veg_type: string;
  jain_friendly: boolean;
  allergens: readonly string[];
}

/** Why a dish does not fit these choices, in two or three words; null when it does. For the
 * setup page's preview, before there is a saved profile the server could answer for. */
export function fitProblem(dish: TaggedDish, diet: Diet | null, allergens: ReadonlySet<Allergen>): string | null {
  const hit = ALLERGENS.find((a) => allergens.has(a.value) && dish.allergens.includes(a.value));
  if (hit) return `Has ${hit.label.toLowerCase()}`;
  if (diet === null || diet === "nonveg") return null;
  if (dish.veg_type === "nonveg") return "Not vegetarian";
  if (dish.veg_type === "egg") return diet === "eggetarian" ? null : "Has egg";
  return diet === "jain" && !dish.jain_friendly ? "Not Jain friendly" : null;
}
