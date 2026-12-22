import { type ReactNode, useRef } from "react";
import { type DishGroup, containsText, dishDetail, groupDishes, sharedAllergens } from "../lib/dishes";
import type { Dish } from "../lib/genie-types";
import { formatRupees } from "../lib/profile";
import { useKeptFocus } from "../lib/use-kept-focus";
import { DietMark } from "./ui/diet-mark";
import { DishPhoto } from "./ui/dish-photo";

interface DishMenuProps {
  dishes: readonly Dish[];
  time?: "arrival" | "cooking";
  /** What adds this dish; not asked for one that does not fit. */
  action: (dish: Dish) => ReactNode;
}

/** A menu: each dish once, with its photo, and every size and strength it comes in below. */
export function DishMenu({ dishes, time, action }: DishMenuProps) {
  return (
    <ul className="grid gap-4">
      {groupDishes(dishes).map((group) => (
        <MenuDish key={group.name} group={group} time={time} action={action} />
      ))}
    </ul>
  );
}

function MenuDish({ group, time, action }: { group: DishGroup<Dish> } & Pick<DishMenuProps, "time" | "action">) {
  const [first] = group.dishes;
  const shared = sharedAllergens(group.dishes);
  const fits = group.dishes.some((d) => d.compatible);
  if (!first) return null;
  return (
    <li className="panel grid grid-cols-[5rem_minmax(0,1fr)] gap-x-4 p-4 sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-x-6 sm:p-5">
      <DishPhoto
        name={group.name}
        size="large"
        lazy
        className={`size-20 rounded-xl sm:row-span-2 sm:size-36 ${fits ? "" : "opacity-60 grayscale"}`}
      />
      <div className="self-center sm:self-start">
        <h3 className="flex items-baseline gap-2 text-lg leading-snug font-semibold">
          <DietMark type={first.veg_type} size={14} labelled />
          <span className="min-w-0">{group.name}</span>
        </h3>
        {shared && shared.length > 0 && <p className="text-[0.9375rem] text-muted">{containsText(shared)}</p>}
      </div>
      <ul className="col-span-2 mt-3 sm:col-span-1 sm:col-start-2 sm:mt-2">
        {group.dishes.map((dish) => (
          <DishChoice key={dish.id} dish={dish} time={time} ownAllergens={shared === null}>
            {dish.compatible && action(dish)}
          </DishChoice>
        ))}
      </ul>
    </li>
  );
}

interface DishChoiceProps {
  dish: Dish;
  time?: "arrival" | "cooking";
  /** The group's dishes differ in allergens, so this row says its own. */
  ownAllergens: boolean;
  children: ReactNode;
}

/** One size of a dish: what it is, its price, and `children` to add it. One that does not
 * fit says why, in the server's words. */
function DishChoice({ dish, time, ownAllergens, children }: DishChoiceProps) {
  const actions = useRef<HTMLDivElement>(null);
  useKeptFocus(actions);
  const contains = ownAllergens ? containsText(dish.allergens) : "";
  return (
    <li data-testid={`dish-${dish.id}`} className="flex min-h-15 items-center gap-3 border-t border-line py-2">
      <p className="min-w-0 flex-1">
        <span className="sr-only">{dish.name}: </span>
        {dishDetail(dish, time)}
        {contains && <span className="text-muted">. {contains}</span>}
        {!dish.compatible && (
          <span className="block text-[0.9375rem] text-danger">Not for you: {dish.blocked_reasons.map((r) => r.detail).join(" ")}</span>
        )}
      </p>
      <span className="tabular font-semibold">{formatRupees(dish.price)}</span>
      {dish.compatible && (
        <div ref={actions} className="flex min-w-[7.25rem] justify-end">
          {children}
        </div>
      )}
    </li>
  );
}
