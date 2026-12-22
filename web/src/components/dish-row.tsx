import { type ReactNode, useRef } from "react";
import { containsText, dishDetail, splitDishName } from "../lib/dishes";
import type { Dish } from "../lib/genie-types";
import { formatRupees } from "../lib/profile";
import { useKeptFocus } from "../lib/use-kept-focus";
import { DietMark } from "./ui/diet-mark";
import { Plate } from "./ui/plate";

/** One dish on a menu: its plate, what it is, its price, and `children` to add it. A dish
 * that does not fit says why, in the server's words. */
export function DishRow({ dish, showAllergens = false, children }: { dish: Dish; showAllergens?: boolean; children?: ReactNode }) {
  const fits = dish.compatible;
  const actions = useRef<HTMLDivElement>(null);
  useKeptFocus(actions);
  return (
    <li data-testid={`dish-${dish.id}`} className="flex items-center gap-3.5 border-t border-line py-4 last:border-b nav:gap-5">
      <Plate name={dish.name} className="size-13 nav:size-16" />
      <div className="min-w-0 flex-1">
        <h3 className={`title-row flex items-baseline gap-2 ${fits ? "" : "font-normal text-muted"}`}>
          <DietMark type={dish.veg_type} size={14} labelled />
          <span className="min-w-0">{splitDishName(dish.name).base}</span>
        </h3>
        <p className="text-muted">
          {fits ? `${dishDetail(dish)}${showAllergens ? containsText(dish.allergens) : ""}` : `Not for you: ${dish.blocked_reasons.map((r) => r.detail).join(" ")}`}
        </p>
        <p className="tabular mt-0.5 nav:hidden">{formatRupees(dish.price)}</p>
      </div>
      <span className="tabular hidden min-w-14 text-right nav:block">{formatRupees(dish.price)}</span>
      <div ref={actions} className={`flex justify-end nav:min-w-36 ${fits ? "min-w-[5.25rem]" : ""}`}>
        {fits && children}
      </div>
    </li>
  );
}
