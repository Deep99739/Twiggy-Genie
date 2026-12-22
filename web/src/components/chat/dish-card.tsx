import { Link } from "react-router";
import { containsText, dishDetail, splitDishName } from "../../lib/dishes";
import type { Dish } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";
import { DietMark } from "../ui/diet-mark";
import { DishPhoto } from "../ui/dish-photo";

/** One dish from a tool result. Every field is the server's; names are plain text. */
function DishCard({ dish }: { dish: Dish }) {
  const contains = containsText(dish.allergens);
  return (
    <li className="flex items-center gap-3.5 border-t border-line p-3 first:border-t-0">
      <DishPhoto name={dish.name} className="size-14 rounded-[0.625rem]" />
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-2 font-semibold">
          <DietMark type={dish.veg_type} size={14} labelled />
          {splitDishName(dish.name).base}
        </p>
        <p className="text-[0.9375rem] text-muted">
          {dishDetail(dish)}
          {contains && `. ${contains}`}
        </p>
        {!dish.compatible && dish.blocked_reasons.length > 0 && (
          <p className="text-[0.9375rem] text-danger">{dish.blocked_reasons.map((r) => r.detail).join(" ")}</p>
        )}
      </div>
      <span className="tabular font-semibold">{formatRupees(dish.price)}</span>
    </li>
  );
}

interface DishListProps {
  dishes: Dish[];
  label: string;
  /** The menu these came from, and how many more it has. */
  menu?: { restaurantId: string; more: number };
}

export function DishList({ dishes, label, menu }: DishListProps) {
  if (dishes.length === 0) return null;
  return (
    <div className="max-w-[38rem] rounded-2xl border border-line">
      <p className="border-b border-line px-4 py-3 font-semibold">{label}</p>
      <ul aria-label={label}>
        {dishes.map((d) => (
          <DishCard key={d.id} dish={d} />
        ))}
      </ul>
      {menu && menu.more > 0 && (
        <p className="border-t border-line px-4 py-1.5">
          <Link to={`/restaurants/${encodeURIComponent(menu.restaurantId)}`} className="link inline-flex min-h-11 items-center">
            See {menu.more} more on the menu
          </Link>
        </p>
      )}
    </div>
  );
}
