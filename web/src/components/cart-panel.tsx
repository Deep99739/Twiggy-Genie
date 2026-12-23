import { ShoppingBag } from "lucide-react";
import { useEffect, useRef } from "react";
import { Link } from "react-router";
import { MAX_QTY_PER_LINE, useCartEdits } from "../lib/cart-edit";
import type { CartReview } from "../lib/cart-review";
import type { Order } from "../lib/genie-types";
import { containsText } from "../lib/dishes";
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
import { DishPhoto } from "./ui/dish-photo";
import { Stepper } from "./ui/stepper";

interface CartPanelProps {
  cart: CartView | null;
  orders: Order[];
  connected: boolean;
  review: CartReview;
  /** The user's allergies, as their profile has them. */
  allergies: readonly string[];
  /** The conversation is already asking for a yes: that is the main action, not this one. */
  asking: boolean;
  /** A cart the server returned for an edit made here. */
  onCart: (cart: CartView) => void;
  onPlaced: (order: Order) => void;
  className?: string;
}

/** The live cart: only what the server last said, with buttons that ask it to change. */
export function CartPanel({ cart, orders, connected, review, allergies, asking, onCart, onPlaced, className = "" }: CartPanelProps) {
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
    <aside ref={panel} aria-label="Your cart" className={`flex scroll-mt-20 flex-col gap-4 ${className}`}>
      <div
        className={`panel flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain ${filled ? "" : "max-nav:hidden"}`}
      >
        {!filled ? (
          <EmptyCart
            text={cart ? "Your cart is empty. Ask Genie for something." : connected ? "Loading your cart…" : "Connecting…"}
          />
        ) : preview ? (
          <div className="p-5">
            <h2 className="sr-only">Review your order</h2>
            <ConfirmCard
              key={preview.confirmation_id}
              preview={preview}
              stage="confirm"
              status="active"
              disabled={false}
              onPlaced={onPlaced}
              onRefresh={review.start}
              className=""
            />
            <Button variant="quiet" className="mt-2 w-full" onClick={review.close}>
              Change the cart
            </Button>
          </div>
        ) : (
          <CartContents cart={cart} review={review} allergies={allergies} asking={asking} onCart={onCart} />
        )}
      </div>
      {orders.length > 0 && <RecentOrders orders={orders} />}
    </aside>
  );
}

/** Nothing in it yet. */
export function EmptyCart({ text }: { text: string }) {
  return (
    <>
      <h2 className="flex min-h-14 shrink-0 items-center border-b border-line px-5 font-semibold">Your cart</h2>
      <div className="m-auto flex max-w-60 flex-col items-center gap-4 px-6 py-10 text-center text-muted">
        <span aria-hidden="true" className="grid size-18 place-items-center rounded-full bg-cream text-ink">
          <ShoppingBag size={28} strokeWidth={1.5} />
        </span>
        <p>{text}</p>
      </div>
    </>
  );
}

function CartContents({
  cart,
  review,
  allergies,
  asking,
  onCart,
}: { cart: CartView } & Pick<CartPanelProps, "review" | "allergies" | "asking" | "onCart">) {
  // Lines with a change in flight; each stays disabled until its own answer arrives.
  const { pending, error, setQuantity } = useCartEdits(onCart);
  return (
    <>
      <div className="flex min-h-14 flex-wrap items-baseline justify-between gap-x-3 border-b border-line px-5 py-4">
        <h2 className="font-semibold">Your cart</h2>
        {cart.restaurant && (
          <h3>
            <Link to={`/restaurants/${encodeURIComponent(cart.restaurant.id)}`} className="link font-normal text-muted">
              {cart.restaurant.name}
            </Link>
          </h3>
        )}
      </div>
      <ul className="px-5">
        {cart.lines.map((line) => (
          <CartRow
            key={line.line_id}
            line={line}
            asked={pending.get(line.line_id)}
            allergies={allergies}
            onChange={(q) => setQuantity(line, q)}
          />
        ))}
      </ul>
      <div className="mt-auto flex flex-col gap-4 border-t border-line bg-canvas p-5 nav:sticky nav:bottom-0">
        <BillTotal delivery={cart.bill.delivery_fee} total={cart.bill.total} totalTestId="cart-total" />
        {(error ?? review.error) && (
          <p role="alert" className="text-danger">
            {error ?? review.error}
          </p>
        )}
        <Button
          variant={asking ? "secondary" : "primary"}
          className="w-full"
          busy={review.busy}
          disabled={pending.size > 0}
          onClick={() => void review.start()}
        >
          Review order
        </Button>
        {cart.eta_minutes !== null && <p className="-mt-1 text-center text-[0.9375rem] text-muted">Arrives in about {cart.eta_minutes} min</p>}
      </div>
    </>
  );
}

interface CartRowProps {
  line: CartLine;
  /** How many were asked for, while the server is being told. */
  asked: number | undefined;
  allergies: readonly string[];
  onChange: (quantity: number) => void;
}

function CartRow({ line, asked, allergies, onChange }: CartRowProps) {
  const busy = asked !== undefined;
  // Added before the user said so; the server will not order it. A guest's dish is theirs.
  const unsafe = line.for_group_member ? null : containsText(line.allergens.filter((a) => allergies.includes(a)));
  const who = lineFor(line);
  const actions = useRef<HTMLDivElement>(null);
  useKeptFocus(actions);
  const label = who === null ? line.name : `${line.name} for ${who}`;
  return (
    <li className="grid grid-cols-[3.5rem_minmax(0,1fr)] gap-x-3.5 border-t border-line py-4 first:border-t-0">
      <DishPhoto name={line.name} className="size-14 rounded-[0.625rem]" />
      <div className="grid gap-2">
        <div className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3">
          <span className="font-medium">
            <span className="mr-1.5 inline-block align-[-0.125rem]">
              <DietMark type={line.veg_type} size={14} labelled />
            </span>
            {line.name}
            {/* A guest's name: plain text only. */}
            {who !== null && <span className="font-normal text-muted"> for {who}</span>}
          </span>
          <span className="tabular">{formatRupees(line.line_total)}</span>
        </div>
        {unsafe && <p className="text-[0.9375rem] text-danger">{unsafe}, which you're allergic to. Remove it to order.</p>}
        <div ref={actions} className="flex items-center justify-between">
          <Stepper name={label} quantity={asked || line.quantity} min={1} max={MAX_QTY_PER_LINE} busy={busy} onChange={onChange} />
          <Button variant="quiet" className="-mr-3 font-medium text-muted" aria-label={`Remove ${label}`} disabled={busy} onClick={() => onChange(0)}>
            Remove
          </Button>
        </div>
      </div>
    </li>
  );
}

function RecentOrders({ orders }: { orders: Order[] }) {
  return (
    <div className="panel shrink-0 px-5 py-3">
      <h2 className="py-1 font-semibold">Recent orders</h2>
      <ul aria-live="polite">
        {orders.map((o) => (
          <li key={o.order_id} className="border-t border-line first:border-t-0">
            <Link to={`/orders/${encodeURIComponent(o.order_id)}`} className="flex min-h-11 items-center justify-between gap-3">
              <span className="link truncate">{o.restaurant.name}</span>
              <span className="shrink-0 text-muted">{statusText(o.status)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
