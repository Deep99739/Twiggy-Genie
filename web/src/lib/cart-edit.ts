// The cart panel's edits: each asks the server to change one line and shows its answer.

import { useRef, useState } from "react";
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

/** Quantity changes from the cart panel. Three quick taps on "+" are three more: a tap while a
 * line's change is on its way is sent once that one is answered. `pending` holds how many were
 * asked for, for each such line. */
export function useCartEdits(onCart: (cart: CartView) => void) {
  const wanted = useRef(new Map<string, number>());
  const [pending, setPending] = useState<ReadonlyMap<string, number>>(() => new Map());
  const [error, setError] = useState<string | null>(null);

  async function setQuantity(line: CartLine, quantity: number) {
    const id = line.line_id;
    const sending = wanted.current.has(id);
    wanted.current.set(id, quantity);
    setPending(new Map(wanted.current));
    if (sending) return; // the call that is waiting sends it next
    setError(null);
    try {
      let sent: number | undefined;
      while (sent !== wanted.current.get(id)) {
        sent = wanted.current.get(id) ?? 0;
        onCart(await setLineQuantity(id, sent));
      }
    } catch (e) {
      setError(errorMessage(e, "Couldn't change the cart. Try again."));
    } finally {
      wanted.current.delete(id);
      setPending(new Map(wanted.current));
    }
  }

  return { pending, error, setQuantity };
}
