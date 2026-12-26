// "Review order" on the cart: price it on the server (POST /orders/preview) and show the
// same confirm card the chat uses. A review is only good for the cart it priced.

import { useCallback, useState } from "react";
import { ApiError, api } from "./api";
import type { PreviewData } from "./genie-types";
import type { CartView } from "./use-live";

const FAILED = "Couldn't review this order. Try again.";
/** Codes whose server message is already written for the person reading it. */
const PLAIN = new Set(["restaurant_closed", "allergen_conflict", "diet_conflict", "cart_limit_exceeded", "cart_empty", "out_of_delivery_area"]);

export function reviewFailure(error: unknown): string {
  if (!(error instanceof ApiError)) return FAILED;
  if (error.code === "over_spend_limit") {
    return "This total is above your agent spend limit. You can change the limit in Settings.";
  }
  const readable = error.status === 0 || error.status === 429 || error.status >= 500 || PLAIN.has(error.code);
  return readable ? error.message : FAILED;
}

/** The cart a review, or the reason there is none, belongs to. */
interface Reviewed {
  cartId: string | null;
  version: number;
}

type Review = Reviewed & ({ preview: PreviewData } | { error: string });

export function isAbout(reviewed: Reviewed | null, cart: Pick<CartView, "cart_id" | "version"> | null): boolean {
  return reviewed !== null && cart !== null && reviewed.cartId === cart.cart_id && reviewed.version === cart.version;
}

export interface CartReview {
  /** The priced cart, while it is still the cart on screen. */
  preview: PreviewData | null;
  busy: boolean;
  /** Why this cart could not be reviewed; gone once the cart changes. */
  error: string | null;
  start(): Promise<void>;
  close(): void;
}

export function useCartReview(cart: CartView | null): CartReview {
  const [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false);

  const start = useCallback(async () => {
    if (!cart) return;
    const reviewed = { cartId: cart.cart_id, version: cart.version };
    setBusy(true);
    // A shown preview stays until its replacement arrives; an old error goes now.
    setReview((shown) => (shown && "error" in shown ? null : shown));
    try {
      const preview = await api<PreviewData>("/api/v1/orders/preview", { method: "POST", body: {} });
      setReview({ ...reviewed, preview });
    } catch (e) {
      setReview({ ...reviewed, error: reviewFailure(e) });
    } finally {
      setBusy(false);
    }
  }, [cart]);

  const current = isAbout(review, cart) ? review : null;
  return {
    preview: current && "preview" in current ? current.preview : null,
    busy,
    error: current && "error" in current ? current.error : null,
    start,
    close: () => setReview(null),
  };
}
