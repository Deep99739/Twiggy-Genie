// The dishes a tool result found, for the shelf of cards under Genie's steps. Server data
// only: what is shown, and whether it fits the user's rules, is what the server said.

import { splitDishName } from "./dishes";
import type { Dish, Envelope, Part, RestaurantHit } from "./genie-types";

const FINDS = new Set(["search_restaurants", "get_menu", "get_suggestions"]);

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as unknown[]).filter((v): v is T => typeof v === "object" && v !== null) : [];
}

function everyDish(name: string, result: Envelope): Dish[] {
  switch (name) {
    case "search_restaurants":
      // A match in another city would take hours: the local dishes are the useful answer.
      if (result.scope === "other_cities") return list<Dish>(result.similar_in_city);
      return list<RestaurantHit>(result.restaurants)
        .filter((r) => r.is_open)
        .flatMap((r) => list<Dish>(r.matching_dishes).map((d) => ({ ...d, restaurant_name: r.name })));
    case "get_menu":
      return list<Dish>(result.dishes);
    case "get_suggestions":
      return list<{ dishes?: unknown }>(result.suggestions).flatMap((s) => list<Dish>(s.dishes));
    default:
      return [];
  }
}

/** The dishes to show: each once per restaurant (its first size), and only ones the server
 * says fit the user's rules. */
export function foundDishes(name: string, result: Envelope): Dish[] {
  if (!result.ok) return [];
  const seen = new Set<string>();
  return everyDish(name, result).filter((d) => {
    if (!d.compatible) return false;
    const key = `${d.restaurant_id}/${splitDishName(d.name).base}`;
    return !seen.has(key) && seen.add(key);
  });
}

/** The tool call whose finds a turn shows: the last one, as Genie often looks more than
 * once before it answers. None when the turn goes on to an order: the choice is made. */
export function lastFind(parts: readonly Part[]): string | null {
  if (parts.some((p) => p.type === "preview" || p.type === "order")) return null;
  const found = parts.findLast((p) => p.type === "tool_end" && p.ok && FINDS.has(p.name));
  return found?.type === "tool_end" ? found.id : null;
}
