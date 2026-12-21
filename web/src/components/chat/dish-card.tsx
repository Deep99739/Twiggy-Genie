import type { Dish } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";

const VEG_TYPES: Record<string, string> = { veg: "Veg", egg: "Egg", nonveg: "Non-veg" };

/** One dish from a tool result. Every field is the server's; names are plain text. */
export function DishCard({ dish }: { dish: Dish }) {
  return (
    <div className="rounded-control border border-line bg-surface px-3 py-2 text-sm">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-semibold">{dish.name}</span>
        <span className="tabular">{formatRupees(dish.price)}</span>
      </div>
      <p className="text-xs text-muted">
        {VEG_TYPES[dish.veg_type] ?? dish.veg_type} · spice {dish.spice_level}/5 · ★ {dish.rating.toFixed(1)}
        {dish.allergens.length > 0 && ` · contains ${dish.allergens.join(", ").replaceAll("_", " ")}`}
      </p>
      {!dish.compatible && dish.blocked_reasons.length > 0 && (
        <p className="text-xs text-danger">{dish.blocked_reasons.map((r) => r.detail).join(" ")}</p>
      )}
    </div>
  );
}

export function DishList({ dishes, label }: { dishes: Dish[]; label: string }) {
  if (dishes.length === 0) return null;
  return (
    <div className="flex flex-col gap-1.5">
      <p className="text-xs font-semibold text-muted" id={`dishes-${label}`}>
        {label}
      </p>
      <ul aria-label={label} className="grid gap-1.5 sm:grid-cols-2">
        {dishes.map((d) => (
          <li key={d.id}>
            <DishCard dish={d} />
          </li>
        ))}
      </ul>
    </div>
  );
}
