// How dishes look and read: their photo, their size, and in words how hot they are and
// whether they fit a diet. The server decides what may be ordered; this only describes.

import { ALLERGENS } from "./profile";
import type { Allergen, Diet } from "./types";

const PHOTOS = import.meta.glob<string>("../assets/dishes/**/*.webp", { eager: true, query: "?url", import: "default" });

/** The dishes there is a true photo of. Any other dish is served on an empty plate. */
const PHOTO_OF = new Map<string, string>([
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

/** A vegetarian dish every kitchen of that cuisine in the catalogue cooks. */
const HOUSE_DISH = new Map<string, string>([
  ["South Indian", "Idli Sambar"],
  ["North Indian", "Dal Makhani"],
  ["Street Food", "Pav Bhaji"],
  ["Chinese", "Veg Hakka Noodles"],
  ["Desserts", "Gulab Jamun"],
]);

/** "Butter Chicken (Large)" is Butter Chicken, size Large. */
export function splitDishName(name: string): { base: string; size: string | null } {
  const match = /^(.*?) \(([^()]*)\)$/.exec(name);
  return match ? { base: match[1] ?? name, size: match[2] ?? null } : { base: name, size: null };
}

export function hasPhoto(name: string): boolean {
  return PHOTO_OF.has(splitDishName(name).base);
}

/** The first of these dishes there is a photo of; null when there is none. Takes anything, as
 * suggestions arrive loosely typed. */
export function pictured(names: readonly unknown[]): string | null {
  return names.find((n): n is string => typeof n === "string" && hasPhoto(n)) ?? null;
}

/** The photo's URL: "small" (240px) for rows, "large" (900px) for a plate on its own. */
export function dishPhoto(name: string | null, size: "small" | "large" = "small"): string {
  const file = (name && PHOTO_OF.get(splitDishName(name).base)) || EMPTY_PLATE;
  return PHOTOS[`../assets/dishes/${size === "small" ? "small/" : ""}${file}.webp`] ?? "";
}

/** Both sizes of the photo, for an <img> that also says how wide it is shown (`sizes`). */
export function dishPhotoSet(name: string | null): string {
  return `${dishPhoto(name, "small")} 240w, ${dishPhoto(name, "large")} 900w`;
}

/** The dish to picture a restaurant with, or null for the empty plate. */
export function plateFor(cuisine: string, dishes: readonly string[]): string | null {
  return pictured(dishes) ?? HOUSE_DISH.get(cuisine) ?? null;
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

/** A dish's allergens, to follow its detail: ". Contains tree nut, dairy", or "". */
export function containsText(allergens: readonly string[]): string {
  return allergens.length > 0 ? `. Contains ${allergens.join(", ").replaceAll("_", " ")}` : "";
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
