import { Check, Plus } from "lucide-react";
import { Link } from "react-router";
import { containsText, dishDetail, splitDishName } from "../../lib/dishes";
import type { Dish } from "../../lib/genie-types";
import { useLive } from "../../lib/live";
import { useMenuCart } from "../../lib/menu-cart";
import { formatRupees } from "../../lib/profile";
import { ReplaceCartDialog } from "../replace-cart-dialog";
import { DietMark } from "../ui/diet-mark";
import { DishPhoto } from "../ui/dish-photo";

const SHOWN = 10;

interface DishShelfProps {
  dishes: readonly Dish[];
  label: string;
  /** Genie is answering, and may be changing the cart. */
  waiting: boolean;
  /** The restaurant whose menu these come from. */
  menuOf?: string;
}

/** Dishes from a tool result, side by side, each ready to add to the cart. Every field is
 * the server's; names are plain text, and the server checks the dish again as it is added. */
export function DishShelf({ dishes, label, waiting, menuOf }: DishShelfProps) {
  const { cart, offerCart } = useLive();
  const { adding, error, conflict, add, keepCart } = useMenuCart(offerCart);
  if (dishes.length === 0) return null;
  const inCart = new Map(cart?.lines.map((l) => [l.dish_id, l.quantity]));
  return (
    <div className="min-w-0">
      <div className="mb-2 flex min-h-11 flex-wrap items-center justify-between gap-x-4">
        <p className="font-semibold">{label}</p>
        {menuOf && (
          <Link to={`/restaurants/${encodeURIComponent(menuOf)}`} className="link inline-flex min-h-11 items-center text-[0.9375rem]">
            See the full menu
          </Link>
        )}
      </div>
      {/* It scrolls sideways past the column's edges, so the next card shows there is more. */}
      <ul
        aria-label={label}
        className="flex snap-x gap-3 overflow-x-auto overscroll-x-contain pb-3 [scrollbar-color:var(--color-line-strong)_transparent] [scrollbar-width:thin]"
      >
        {dishes.slice(0, SHOWN).map((dish) => (
          <DishCard
            key={dish.id}
            dish={dish}
            quantity={inCart.get(dish.id) ?? 0}
            busy={adding === dish.id}
            disabled={waiting || adding !== null}
            onAdd={() => void add(dish)}
          />
        ))}
      </ul>
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      {conflict && (
        <ReplaceCartDialog
          restaurant={conflict.restaurant}
          busy={adding !== null}
          onReplace={() => void add(conflict.dish, true)}
          onKeep={keepCart}
        />
      )}
    </div>
  );
}

interface DishCardProps {
  dish: Dish;
  /** How many are in the cart now. */
  quantity: number;
  busy: boolean;
  disabled: boolean;
  onAdd: () => void;
}

function DishCard({ dish, quantity, busy, disabled, onAdd }: DishCardProps) {
  const contains = containsText(dish.allergens);
  const { base } = splitDishName(dish.name);
  return (
    <li className="flex w-44 shrink-0 snap-start flex-col overflow-clip rounded-2xl border border-line bg-canvas">
      <DishPhoto name={dish.name} size="large" lazy className="aspect-[4/3] w-full" />
      <div className="flex flex-1 flex-col p-3">
        <p className="flex items-start gap-1.5 leading-snug font-semibold">
          <span className="mt-1">
            <DietMark type={dish.veg_type} size={13} labelled />
          </span>
          {base}
        </p>
        {dish.restaurant_name && (
          <Link to={`/restaurants/${encodeURIComponent(dish.restaurant_id)}`} className="link self-start text-sm font-normal text-muted">
            {dish.restaurant_name}
          </Link>
        )}
        <p className="mt-0.5 text-sm text-muted">
          {dishDetail(dish)}
          {contains && `. ${contains}`}
        </p>
        {!dish.compatible && dish.blocked_reasons.length > 0 && (
          <p className="mt-0.5 text-sm text-danger">{dish.blocked_reasons.map((r) => r.detail).join(" ")}</p>
        )}
        <div className="mt-auto flex items-center justify-between gap-2 pt-2">
          <span className="tabular font-semibold">{formatRupees(dish.price)}</span>
          {dish.compatible && (
            <button
              type="button"
              aria-label={quantity > 0 ? `Add another ${dish.name}: ${quantity} in your cart` : `Add ${dish.name}`}
              aria-busy={busy || undefined}
              disabled={disabled}
              onClick={onAdd}
              className={`inline-flex h-11 items-center gap-1 rounded-full pr-3.5 pl-2.5 text-[0.9375rem] font-semibold transition-[transform,background-color,color] duration-150 ease-out-strong active:scale-[.97] disabled:cursor-wait ${quantity > 0 ? "bg-ok-soft text-ok" : "bg-ink text-canvas hover:bg-ink-hover"} ${busy ? "opacity-60" : ""}`}
            >
              {quantity > 0 ? (
                <>
                  <Check aria-hidden="true" size={16} strokeWidth={2.5} />
                  {quantity} added
                </>
              ) : (
                <>
                  <Plus aria-hidden="true" size={16} strokeWidth={2.5} />
                  Add
                </>
              )}
            </button>
          )}
        </div>
      </div>
    </li>
  );
}
