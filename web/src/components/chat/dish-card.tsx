import { containsText, dishDetail, splitDishName } from "../../lib/dishes";
import type { Dish } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";
import { DietMark } from "../ui/diet-mark";
import { Plate } from "../ui/plate";

/** One dish from a tool result. Every field is the server's; names are plain text. */
function DishCard({ dish }: { dish: Dish }) {
  return (
    <li className="flex items-center gap-4 border-t border-line py-3 last:border-b">
      <Plate name={dish.name} className="size-13" />
      <div className="min-w-0 flex-1">
        <p className="flex items-baseline gap-2 font-semibold">
          <DietMark type={dish.veg_type} size={14} labelled />
          {splitDishName(dish.name).base}
        </p>
        <p className="text-muted">
          {dishDetail(dish)}
          {containsText(dish.allergens)}
        </p>
        {!dish.compatible && dish.blocked_reasons.length > 0 && (
          <p className="text-danger">{dish.blocked_reasons.map((r) => r.detail).join(" ")}</p>
        )}
      </div>
      <span className="tabular">{formatRupees(dish.price)}</span>
    </li>
  );
}

export function DishList({ dishes, label }: { dishes: Dish[]; label: string }) {
  if (dishes.length === 0) return null;
  return (
    <div className="max-w-[36rem]">
      <p className="mb-2 font-semibold">{label}</p>
      <ul aria-label={label}>
        {dishes.map((d) => (
          <DishCard key={d.id} dish={d} />
        ))}
      </ul>
    </div>
  );
}
