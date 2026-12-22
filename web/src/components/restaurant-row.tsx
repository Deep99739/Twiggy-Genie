import { Star } from "lucide-react";
import { Link } from "react-router";
import { plateFor, splitDishName } from "../lib/dishes";
import type { RestaurantHit } from "../lib/genie-types";
import { Plate } from "./ui/plate";

/** One restaurant from a search, linking to its menu. Server data only; names are plain text. */
export function RestaurantRow({ restaurant: r, showDishes = false }: { restaurant: RestaurantHit; showDishes?: boolean }) {
  const dishes = r.matching_dishes.map((d) => d.name);
  const names = [...new Set(dishes.map((d) => splitDishName(d).base))];
  return (
    <li className="border-t border-line last:border-b">
      <Link to={`/restaurants/${encodeURIComponent(r.id)}`} className="group flex items-center gap-3.5 py-4 nav:gap-5">
        <Plate name={plateFor(r.cuisine, dishes)} className="size-13 nav:size-16" />
        <div className="min-w-0 flex-1">
          <h3 className="title-row decoration-line-strong underline-offset-4 group-hover:underline">{r.name}</h3>
          <p className="text-muted">
            {r.cuisine}, {r.is_open ? `about ${r.eta_minutes} min` : "closed now"}
            <span className="tabular sm:hidden">, {r.distance_km.toFixed(1)} km</span>
          </p>
          {showDishes && names.length > 0 && <p className="text-muted">{names.slice(0, 3).join(", ")}</p>}
        </div>
        <span className="tabular hidden text-muted sm:block">{r.distance_km.toFixed(1)} km</span>
        <span className="tabular flex min-w-13 items-center justify-end gap-1.5 font-semibold">
          <Star aria-hidden="true" size={16} fill="currentColor" strokeWidth={0} className="text-gold" />
          <span className="sr-only">Rated </span>
          {r.rating.toFixed(1)}
        </span>
      </Link>
    </li>
  );
}

export function RestaurantList({ restaurants, showDishes }: { restaurants: readonly RestaurantHit[]; showDishes?: boolean }) {
  if (restaurants.length === 0) return null;
  return (
    <ul aria-label="Restaurants">
      {restaurants.map((r) => (
        <RestaurantRow key={r.id} restaurant={r} showDishes={showDishes} />
      ))}
    </ul>
  );
}
