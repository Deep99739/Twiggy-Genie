import type { Allergen, City, Diet } from "./types";

// The labels the UI shows and the values the API takes (twiggy/core/types.py).

export const CITIES: readonly City[] = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];

export const DIETS: readonly { value: Diet; label: string; hint: string }[] = [
  { value: "veg", label: "Vegetarian", hint: "No meat, fish or egg" },
  { value: "jain", label: "Jain", hint: "Vegetarian, no root vegetables" },
  { value: "eggetarian", label: "Eggetarian", hint: "Vegetarian, plus egg" },
  { value: "nonveg", label: "Non-vegetarian", hint: "Everything on the menu" },
];

// Shown in this order; the API stores and returns the tags sorted.
export const ALLERGENS: readonly { value: Allergen; label: string }[] = [
  { value: "dairy", label: "Dairy" },
  { value: "gluten", label: "Gluten" },
  { value: "soy", label: "Soy" },
  { value: "peanut", label: "Peanuts" },
  { value: "tree_nut", label: "Tree nuts" },
  { value: "egg", label: "Egg" },
  { value: "shellfish", label: "Shellfish" },
];

export const MAX_BUDGET_DIGITS = 8;

/** "" clears the budget (null); otherwise whole rupees, or an error message. */
export function parseBudget(raw: string): { budget: number | null } | { error: string } {
  const text = raw.trim();
  if (text === "") return { budget: null };
  if (!/^\d+$/.test(text) || text.length > MAX_BUDGET_DIGITS) {
    return { error: "Enter the budget as whole rupees, like 400, or leave it empty." };
  }
  return { budget: Number(text) };
}

export function formatRupees(amount: number): string {
  return `₹${amount.toLocaleString("en-IN")}`;
}
