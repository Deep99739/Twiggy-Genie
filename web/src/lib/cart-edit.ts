// The cart panel's edits: each asks the server to change one line and shows its answer.

import { useState } from "react";
import { api, errorMessage } from "./api";
import type { CartLine } from "./types";
import type { CartView } from "./use-live";

export const MAX_QTY_PER_LINE = 20;

/** PATCH one line's quantity (0 removes it); the server's cart after the change. */
export async function setLineQuantity(lineId: string, quantity: number): Promise<CartView> {
  const r = await api<{ cart: CartView }>(`/api/v1/cart/items/${encodeURIComponent(lineId)}`, {
    method: "PATCH",
    body: { quantity },
  });
  return r.cart;
}

/** Quantity changes from the cart panel. Each line stays busy until its own answer. */
export function useCartEdits(onCart: (cart: CartView) => void) {
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  const [error, setError] = useState<string | null>(null);

  async function setQuantity(line: CartLine, quantity: number) {
    setPending((all) => new Set(all).add(line.line_id));
    setError(null);
    try {
      onCart(await setLineQuantity(line.line_id, quantity));
    } catch (e) {
      setError(errorMessage(e, "Couldn't change the cart. Try again."));
    } finally {
      setPending((all) => {
        const rest = new Set(all);
        rest.delete(line.line_id);
        return rest;
      });
    }
  }

  return { pending, error, setQuantity };
}
