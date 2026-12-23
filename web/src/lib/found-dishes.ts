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

/** Where each of `names` stands in `text`; a name inside a longer one ("Masala Dosa" in "Mysore
 * Masala Dosa") is not a mention of it. Both in lower case. */
function mentions(text: string, names: Iterable<string>): { name: string; at: number }[] {
  const taken: [number, number][] = [];
  const found: { name: string; at: number }[] = [];
  for (const name of [...new Set(names)].filter(Boolean).sort((a, b) => b.length - a.length)) {
    for (let at = text.indexOf(name); at >= 0; at = text.indexOf(name, at + name.length)) {
      const end = at + name.length;
      if (taken.some(([from, to]) => at < to && end > from)) continue;
      taken.push([at, end]);
      found.push({ name, at });
    }
  }
  return found.sort((a, b) => a.at - b.at);
}

/** The dishes Genie names in its reply, in its order. A dish several places have is the one from
 * the place named nearest to it. */
function namedIn(dishes: readonly Dish[], said: string): Dish[] {
  const text = said.toLowerCase();
  const base = (d: Dish) => splitDishName(d.name).base.toLowerCase();
  const places = mentions(text, dishes.map((d) => (d.restaurant_name ?? "").toLowerCase()));
  return mentions(text, dishes.map(base)).flatMap(({ name, at }) => {
    const near = new Map<string, number>();
    for (const place of places) {
      near.set(place.name, Math.min(near.get(place.name) ?? Infinity, Math.abs(place.at - at)));
    }
    const distance = (d: Dish) => near.get((d.restaurant_name ?? "").toLowerCase()) ?? Infinity;
    const sized = (d: Dish) => (text.startsWith(d.name.toLowerCase(), at) ? d.name.length : 0);
    const [best] = dishes
      .filter((d) => base(d) === name)
      .sort((a, b) => (distance(a) === distance(b) ? 0 : distance(a) - distance(b)) || sized(b) - sized(a));
    return best ? [best] : [];
  });
}

/** The dishes to show: each once per restaurant (its first size), and only ones the server
 * says fit the user's rules. Those that Genie's reply (`said`) names come first: the search
 * finds more than the shelf shows, and Genie may choose from further down. */
export function foundDishes(name: string, result: Envelope, said = ""): Dish[] {
  if (!result.ok) return [];
  const seen = new Set<string>();
  const fitting = everyDish(name, result).filter((d) => d.compatible);
  return [...namedIn(fitting, said), ...fitting].filter((d) => {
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
