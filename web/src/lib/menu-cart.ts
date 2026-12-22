// Adding dishes from a restaurant's menu. A cart holds one restaurant at a time, so adding
// from another one asks before the server empties it.

import { useState } from "react";
import { ApiError, api, errorMessage } from "./api";
import type { Dish } from "./genie-types";
import type { CartView } from "./use-live";

export function dishCount(count: number): string {
  return `${count} ${count === 1 ? "dish" : "dishes"}`;
}

/** The restaurant whose dishes are in the way, when that is why an add failed. */
export function conflictWith(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.code !== "cart_restaurant_conflict") return null;
  const details = (error.body as { error?: { details?: { current_restaurant?: { name?: unknown } } } } | null)?.error?.details;
  const name = details?.current_restaurant?.name;
  return typeof name === "string" && name ? name : "another restaurant";
}

export async function addDish(dishId: string, replaceCart: boolean): Promise<CartView> {
  const body = { dish_id: dishId, quantity: 1, replace_cart: replaceCart };
  return (await api<{ cart: CartView }>("/api/v1/cart/items", { method: "POST", body })).cart;
}

export function useMenuCart(onCart: (cart: CartView) => void) {
  const [adding, setAdding] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<{ dish: Dish; restaurant: string } | null>(null);

  async function add(dish: Dish, replaceCart = false) {
    if (adding !== null) return;
    setAdding(dish.id);
    setError(null);
    try {
      onCart(await addDish(dish.id, replaceCart));
      setConflict(null);
    } catch (e) {
      const restaurant = conflictWith(e);
      if (restaurant) setConflict({ dish, restaurant });
      else {
        setConflict(null);
        setError(errorMessage(e, "Couldn't add that. Try again."));
      }
    } finally {
      setAdding(null);
    }
  }

  return { adding, error, conflict, add, keepCart: () => setConflict(null) };
}
