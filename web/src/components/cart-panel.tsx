import { useState } from "react";
import { ApiError, api } from "../lib/api";
import { lineFor } from "../lib/group";
import type { Order } from "../lib/genie-types";
import { formatRupees } from "../lib/profile";
import type { CartLine } from "../lib/types";
import type { CartView } from "../lib/use-live";
import { Button } from "./ui/button";

const MAX_QTY_PER_LINE = 20;
const STATUS_TEXT: Record<Order["status"], string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

interface CartPanelProps {
  cart: CartView | null;
  orders: Order[];
  connected: boolean;
  /** A cart the server returned for an edit made here. */
  onCart: (cart: CartView) => void;
}

/** The live cart: only what the server last said, with buttons that ask it to change. */
export function CartPanel({ cart, orders, connected, onCart }: CartPanelProps) {
  // Lines with a change in flight; each stays disabled until its own answer arrives.
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  const [error, setError] = useState<string | null>(null);

  async function setQuantity(line: CartLine, quantity: number) {
    setPending((all) => new Set(all).add(line.line_id));
    setError(null);
    try {
      const r = await api<{ cart: CartView }>(`/api/v1/cart/items/${encodeURIComponent(line.line_id)}`, {
        method: "PATCH",
        body: { quantity },
      });
      onCart(r.cart);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't change the cart. Try again.");
    } finally {
      setPending((all) => {
        const rest = new Set(all);
        rest.delete(line.line_id);
        return rest;
      });
    }
  }

  return (
    <aside aria-label="Your cart" className="flex flex-col gap-3 rounded-panel border border-line bg-surface p-4 text-sm">
      <h2 className="font-bold">Your cart</h2>
      {cart === null ? (
        <p className="text-muted">{connected ? "Loading your cart…" : "Connecting…"}</p>
      ) : cart.lines.length === 0 ? (
        <p className="text-muted">Your cart is empty. Ask Genie for something.</p>
      ) : (
        <>
          {cart.restaurant && <h3 className="font-semibold">{cart.restaurant.name}</h3>}
          <ul className="flex flex-col gap-2">
            {cart.lines.map((line) => {
              const busy = pending.has(line.line_id);
              const forWhom = lineFor(line);
              const label = forWhom === null ? line.name : `${line.name} for ${forWhom}`;
              return (
                <li key={line.line_id} className="flex flex-col gap-1">
                  <div className="flex justify-between gap-2">
                    <span>
                      {line.name}
                      {/* A guest's name: plain text only. */}
                      {forWhom !== null && <span className="text-muted"> for {forWhom}</span>}
                    </span>
                    <span className="tabular">{formatRupees(line.line_total)}</span>
                  </div>
                  <div className="flex items-center gap-2" aria-busy={busy || undefined}>
                    <Button
                      variant="secondary"
                      aria-label={`Decrease ${label}`}
                      disabled={busy || line.quantity <= 1}
                      onClick={() => setQuantity(line, line.quantity - 1)}
                    >
                      −
                    </Button>
                    <output aria-label={`Quantity of ${label}`} className="tabular min-w-6 text-center">
                      {line.quantity}
                    </output>
                    <Button
                      variant="secondary"
                      aria-label={`Increase ${label}`}
                      disabled={busy || line.quantity >= MAX_QTY_PER_LINE}
                      onClick={() => setQuantity(line, line.quantity + 1)}
                    >
                      +
                    </Button>
                    <Button
                      variant="quiet"
                      aria-label={`Remove ${label}`}
                      disabled={busy}
                      onClick={() => setQuantity(line, 0)}
                    >
                      Remove
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
          <dl className="grid grid-cols-[1fr_auto] gap-x-3 border-t border-line pt-2">
            <dt>Delivery</dt>
            <dd className="tabular">{formatRupees(cart.bill.delivery_fee)}</dd>
            <dt className="font-semibold">Total</dt>
            <dd className="tabular font-semibold" data-testid="cart-total">
              {formatRupees(cart.bill.total)}
            </dd>
          </dl>
          {cart.eta_minutes !== null && <p className="text-muted">Arrives in about {cart.eta_minutes} min</p>}
        </>
      )}
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      {orders.length > 0 && (
        <div className="border-t border-line pt-2">
          <h3 className="font-semibold">Recent orders</h3>
          <ul aria-live="polite">
            {orders.map((o) => (
              <li key={o.order_id} className="flex justify-between gap-2">
                <span>{o.restaurant.name}</span>
                <span>{STATUS_TEXT[o.status]}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </aside>
  );
}
