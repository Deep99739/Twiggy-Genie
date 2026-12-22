// The restaurant list (GET /restaurants) and one menu (GET /restaurants/{id}/menu). The
// server filters by the user's city, diet and allergies.

import { useCallback, useEffect, useState } from "react";
import { ApiError, api, errorMessage } from "./api";
import { buyerWarnings } from "./buyer-warnings";
import type { Dish, RestaurantHit } from "./genie-types";
import type { Message } from "./types";

const SEARCH_WAIT_MS = 250;
const MOST = 20; // the API's most per request, and every restaurant a city has

export interface SearchResult {
  restaurants: RestaurantHit[] | null;
  scope: "city" | "other_cities" | null;
  applied: { city: string } | null;
  messages: Pick<Message, "code" | "severity">[];
}

/** The restaurants that answer the search. When nothing matches, the server offers others
 * instead: the user's own city without the words, or a match in another city. Somebody
 * searching this list wants neither. */
export function matchesHere(found: SearchResult): RestaurantHit[] {
  const wordsDropped = found.messages.some((m) => m.code === "ignored_words" && m.severity === "requires_buyer_review");
  return wordsDropped || found.scope === "other_cities" ? [] : (found.restaurants ?? []);
}

/** The cuisines these restaurants cook, the most common first. */
export function cuisinesOf(restaurants: readonly { cuisine: string }[]): string[] {
  const counts = new Map<string, number>();
  for (const { cuisine } of restaurants) counts.set(cuisine, (counts.get(cuisine) ?? 0) + 1);
  return [...counts].sort(([a, m], [b, n]) => n - m || a.localeCompare(b)).map(([cuisine]) => cuisine);
}

export interface RestaurantSearch {
  /** null until the first answer. */
  restaurants: RestaurantHit[] | null;
  city: string | null;
  /** What the city's restaurants cook, from the last list that was not searched. */
  cuisines: string[];
  /** The words the shown list answers. */
  answered: string;
  error: string | null;
  retry(): void;
}

export function useRestaurants(query: string, openOnly: boolean): RestaurantSearch {
  const [shown, setShown] = useState<{ restaurants: RestaurantHit[]; query: string } | null>(null);
  const [city, setCity] = useState<string | null>(null);
  const [cuisines, setCuisines] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const words = query.trim();

  useEffect(() => {
    let current = true;
    const params = new URLSearchParams({ limit: String(MOST), include_closed: String(!openOnly) });
    if (words) params.set("query", words);
    const timer = setTimeout(
      async () => {
        try {
          const found = await api<SearchResult>(`/api/v1/restaurants?${params}`);
          if (!current) return;
          const here = matchesHere(found);
          setShown({ restaurants: here, query: words });
          if (!words) setCuisines(cuisinesOf(here));
          setCity((known) => found.applied?.city ?? known);
          setError(null);
        } catch (e) {
          if (current) setError(errorMessage(e, "Couldn't load restaurants."));
        }
      },
      words ? SEARCH_WAIT_MS : 0,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [words, openOnly, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { restaurants: shown?.restaurants ?? null, city, cuisines, answered: shown?.query ?? "", error, retry };
}

export interface RestaurantInfo {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  is_open: boolean;
  open_hours: string;
  distance_km: number;
}

export interface MenuPage {
  restaurant: RestaurantInfo;
  dishes: Dish[];
  /** The restaurant's own description, already cleaned by the server: plain text only. */
  about: string | null;
  /** What to know before ordering from here, in the server's words. */
  warnings: string[];
}

export function useMenu(restaurantId: string) {
  const [menu, setMenu] = useState<MenuPage | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const r = await api<Omit<MenuPage, "about" | "warnings"> & { messages?: Message[]; untrusted_content?: { about?: string } | null }>(
        `/api/v1/restaurants/${encodeURIComponent(restaurantId)}/menu`,
      );
      setMenu({
        restaurant: r.restaurant,
        dishes: r.dishes,
        about: r.untrusted_content?.about || null,
        warnings: buyerWarnings(r.messages),
      });
    } catch (e) {
      if (e instanceof ApiError && (e.code === "not_found" || e.code === "invalid_input")) setMissing(true);
      else setError(errorMessage(e, "Couldn't load this menu."));
    }
  }, [restaurantId]);

  useEffect(() => {
    void load();
  }, [load]);

  return { menu, missing, error, reload: load };
}

/** "10:00" as "10 am". */
function clock(hours: number, minutes: string): string {
  return `${hours % 12 || 12}${minutes === "00" ? "" : `:${minutes}`} ${hours % 24 < 12 ? "am" : "pm"}`;
}

/** Whether a restaurant is open, and the hour that matters next. */
export function hoursText({ is_open, open_hours }: Pick<RestaurantInfo, "is_open" | "open_hours">): string {
  const [, openHour, openMinute, closeHour, closeMinute] = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(open_hours) ?? [];
  if (is_open) return closeHour && closeMinute ? `Open until ${clock(Number(closeHour), closeMinute)}` : "Open now";
  return openHour && openMinute ? `Closed now, opens at ${clock(Number(openHour), openMinute)}` : "Closed now";
}
