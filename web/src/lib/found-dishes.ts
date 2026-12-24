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

const PRICE = /(?:₹|\bRs\.?)\s?([\d,]+)/i;
const SAYS_NO = /\b(?:no|not|nahi|nahin|nhi)\b|n['\u2019]t\b/i;

/** The dishes Genie names in its reply, in its order. A dish several places have is the one from
 * the place named nearest to it. */
function namedIn(dishes: readonly Dish[], said: string): Dish[] {
  const text = said.toLowerCase();
  const base = (d: Dish) => splitDishName(d.name).base.toLowerCase();
  const places = mentions(text, dishes.map((d) => (d.restaurant_name ?? "").toLowerCase()));
  const named = mentions(text, dishes.map(base));
  return named.flatMap(({ name, at }) => {
    const near = new Map<string, number>();
    for (const place of places) {
      near.set(place.name, Math.min(near.get(place.name) ?? Infinity, Math.abs(place.at - at)));
    }
    const distance = (d: Dish) => near.get((d.restaurant_name ?? "").toLowerCase()) ?? Infinity;
    const sized = (d: Dish) => (text.startsWith(d.name.toLowerCase(), at) ? d.name.length : 0);
    // The price said with it tells one size from another: the card must show that one.
    const next = named.find((other) => other.at > at)?.at ?? text.length;
    const price = Number(PRICE.exec(text.slice(at, next))?.[1]?.replaceAll(",", ""));
    const priced = (d: Dish) => (d.price === price ? 1 : 0);
    const [best] = dishes
      .filter((d) => base(d) === name)
      .sort(
        (a, b) =>
          (distance(a) === distance(b) ? 0 : distance(a) - distance(b)) || priced(b) - priced(a) || sized(b) - sized(a),
      );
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
  const named = namedIn(fitting, said);
  // "They have no cold drinks": the rest of their menu is no answer to that.
  if (name === "get_menu" && named.length === 0 && SAYS_NO.test(said)) return [];
  return [...named, ...fitting].filter((d) => {
    const key = `${d.restaurant_id}/${splitDishName(d.name).base}`;
    return !seen.has(key) && seen.add(key);
  });
}

/** The dishes a reply names from what was found earlier in the chat (`earlier`, newest first),
 * when Genie answered from memory: "yes, Dosa Junction 7 has gulab jamun for ₹148". Only from a
 * place it names too: several may have that dish, and one of them is no more meant than another. */
export function recalledDishes(earlier: readonly Part[], said: string): Dish[] {
  const text = said.toLowerCase();
  const known = new Map<string, Dish>();
  for (const part of earlier) {
    if (part.type !== "tool_end" || !part.ok || !FINDS.has(part.name)) continue;
    for (const d of everyDish(part.name, part.result)) {
      const place = d.restaurant_name?.toLowerCase();
      if (d.compatible && place && text.includes(place) && !known.has(d.id)) known.set(d.id, d);
    }
  }
  const seen = new Set<string>();
  return namedIn([...known.values()], said).filter((d) => !seen.has(d.id) && seen.add(d.id));
}

/** The tool call whose finds a turn shows: the last one with a dish that the reply names, as
 * Genie often looks more than once before it answers; else the last one. None when the turn goes on to an order: the choice is made. */
export function lastFind(parts: readonly Part[], said = ""): string | null {
  if (parts.some((p) => p.type === "preview" || p.type === "order")) return null;
  const finds = parts.filter((p) => p.type === "tool_end").filter((p) => p.ok && FINDS.has(p.name));
  const named = finds.findLast((p) => {
    const fitting = everyDish(p.name, p.result).filter((d) => d.compatible);
    return namedIn(fitting, said).length > 0;
  });
  return (named ?? finds.at(-1))?.id ?? null;
}
