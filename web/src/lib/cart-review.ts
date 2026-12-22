// "Review order" on the cart: price it on the server (POST /orders/preview) and show the
// same confirm card the chat uses. A review is only good for the cart it priced.

import { useCallback, useState } from "react";
import { ApiError, api } from "./api";
import type { PreviewData } from "./genie-types";
import type { CartView } from "./use-live";

const FAILED = "Couldn't review this order. Try again.";
/** Codes whose server message is already written for the person reading it. */
const PLAIN = new Set(["restaurant_closed", "allergen_conflict", "diet_conflict", "cart_limit_exceeded", "cart_empty"]);

export function reviewFailure(error: unknown): string {
  if (!(error instanceof ApiError)) return FAILED;
  if (error.code === "over_spend_limit") {
    return "This total is above your agent spend limit. You can change the limit in Settings.";
  }
  const readable = error.status === 0 || error.status === 429 || error.status >= 500 || PLAIN.has(error.code);
  return readable ? error.message : FAILED;
}

interface Review {
  cartId: string | null;
  version: number;
  preview: PreviewData;
}

export interface CartReview {
  /** The priced cart, while it is still the cart on screen. */
  preview: PreviewData | null;
  busy: boolean;
  error: string | null;
  start(): Promise<void>;
  close(): void;
}

export function useCartReview(cart: CartView | null): CartReview {
  const [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const start = useCallback(async () => {
    if (!cart) return;
    setBusy(true);
    setError(null);
    try {
      const preview = await api<PreviewData>("/api/v1/orders/preview", { method: "POST", body: {} });
      setReview({ cartId: cart.cart_id, version: cart.version, preview });
    } catch (e) {
      setReview(null);
      setError(reviewFailure(e));
    } finally {
      setBusy(false);
    }
  }, [cart]);

  const current = review !== null && review.cartId === cart?.cart_id && review.version === cart.version;
  return { preview: current ? review.preview : null, busy, error, start, close: () => setReview(null) };
}
