import { useEffect, useRef } from "react";
import { Link } from "react-router";
import { MAX_QTY_PER_LINE, useCartEdits } from "../lib/cart-edit";
import type { CartReview } from "../lib/cart-review";
import { pictured } from "../lib/dishes";
import type { Order } from "../lib/genie-types";
import { lineFor } from "../lib/group";
import { statusText } from "../lib/order-words";
import { formatRupees } from "../lib/profile";
import type { CartLine } from "../lib/types";
import { useKeptFocus } from "../lib/use-kept-focus";
import type { CartView } from "../lib/use-live";
import { BillTotal } from "./bill";
import { ConfirmCard } from "./chat/confirm-card";
import { Button } from "./ui/button";
import { DietMark } from "./ui/diet-mark";
import { Plate } from "./ui/plate";
import { Stepper } from "./ui/stepper";

interface CartPanelProps {
  cart: CartView | null;
  orders: Order[];
  connected: boolean;
  review: CartReview;
  /** The conversation is already asking for a yes: that is the main action, not this one. */
  asking: boolean;
  /** Genie is answering, and may be changing this cart. */
  waiting: boolean;
  /** A cart the server returned for an edit made here. */
  onCart: (cart: CartView) => void;
  onPlaced: (order: Order) => void;
  className?: string;
}

/** The live cart: only what the server last said, with buttons that ask it to change. */
export function CartPanel({ cart, orders, connected, review, asking, waiting, onCart, onPlaced, className = "" }: CartPanelProps) {
  const panel = useRef<HTMLElement>(null);
  const filled = cart !== null && cart.lines.length > 0;
  const { preview } = review;

  // On a phone the cart sits below the conversation: bring the review into view.
  useEffect(() => {
    const el = panel.current;
    if (!preview || !el) return;
    const { top } = el.getBoundingClientRect();
    if (top < 0 || top > innerHeight / 2) el.scrollIntoView({ block: "start" });
  }, [preview]);

  return (
    <aside ref={panel} aria-label="Your cart" className={`scroll-mt-28 ${className}`}>
      {filled ? (
        <div className="card">
          <Plate
            key={pictured(cart.lines.map((l) => l.name))}
            name={pictured(cart.lines.map((l) => l.name))}
            size="large"
            sizes="13rem"
            className="plate-served"
          />
          {preview ? (
            <>
              <h2 className="sr-only">Review your order</h2>
              <ConfirmCard
                key={preview.confirmation_id}
                preview={preview}
                stage="confirm"
                status="active"
                disabled={waiting}
                onPlaced={onPlaced}
                onRefresh={review.start}
                className=""
              />
              <Button variant="quiet" className="mt-3 w-full" onClick={review.close}>
                Change the cart
              </Button>
            </>
          ) : (
            <CartContents cart={cart} review={review} asking={asking} waiting={waiting} onCart={onCart} />
          )}
        </div>
      ) : (
        <p className="text-center text-muted">
          {cart ? "Your cart is empty. Ask Genie for something." : connected ? "Loading your cart…" : "Connecting…"}
        </p>
      )}
      {orders.length > 0 && <RecentOrders orders={orders} />}
    </aside>
  );
}

function CartContents({
  cart,
  review,
  asking,
  waiting,
  onCart,
}: { cart: CartView } & Pick<CartPanelProps, "review" | "asking" | "waiting" | "onCart">) {
  // Lines with a change in flight; each stays disabled until its own answer arrives.
  const { pending, error, setQuantity } = useCartEdits(onCart);
  return (
    <div className="flex flex-col gap-5">
      <div>
        <h2 className="title-section">Your cart</h2>
        {cart.restaurant && <h3 className="text-muted">{cart.restaurant.name}</h3>}
      </div>
      <ul className="border-y border-line">
        {cart.lines.map((line) => (
          <CartRow key={line.line_id} line={line} busy={pending.has(line.line_id)} onChange={(q) => setQuantity(line, q)} />
        ))}
      </ul>
      <BillTotal delivery={cart.bill.delivery_fee} total={cart.bill.total} totalTestId="cart-total" />
      {cart.eta_minutes !== null && <p className="text-muted">Arrives in about {cart.eta_minutes} min</p>}
      {(error ?? review.error) && (
        <p role="alert" className="text-danger">
          {error ?? review.error}
        </p>
      )}
      <Button
        variant={asking ? "secondary" : "primary"}
        busy={review.busy}
        disabled={waiting || pending.size > 0}
        onClick={() => void review.start()}
      >
        Review order
      </Button>
    </div>
  );
}

function CartRow({ line, busy, onChange }: { line: CartLine; busy: boolean; onChange: (quantity: number) => void }) {
  const who = lineFor(line);
  const actions = useRef<HTMLDivElement>(null);
  useKeptFocus(actions);
  const label = who === null ? line.name : `${line.name} for ${who}`;
  return (
    <li className="grid gap-2 border-t border-line py-4 first:border-t-0">
      <div className="grid grid-cols-[auto_1fr_auto] items-baseline gap-x-3">
        <DietMark type={line.veg_type} size={14} labelled />
        <span className="min-w-0">
          {line.name}
          {/* A guest's name: plain text only. */}
          {who !== null && <span className="text-muted"> for {who}</span>}
        </span>
        <span className="tabular">{formatRupees(line.line_total)}</span>
      </div>
      <div ref={actions} className="flex items-center justify-between pl-6.5">
        <Stepper name={label} quantity={line.quantity} min={1} max={MAX_QTY_PER_LINE} busy={busy} onChange={onChange} />
        <Button variant="quiet" aria-label={`Remove ${label}`} disabled={busy} onClick={() => onChange(0)}>
          Remove
        </Button>
      </div>
    </li>
  );
}

function RecentOrders({ orders }: { orders: Order[] }) {
  return (
    <div className="mt-8">
      <h2 className="mb-1 font-semibold">Recent orders</h2>
      <ul aria-live="polite">
        {orders.map((o) => (
          <li key={o.order_id} className="border-t border-line first:border-t-0">
            <Link to={`/orders/${encodeURIComponent(o.order_id)}`} className="flex min-h-11 items-center justify-between gap-3">
              <span className="link">{o.restaurant.name}</span>
              <span className="text-muted">{statusText(o.status)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
