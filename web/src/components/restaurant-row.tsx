import { Star } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { coverDish, splitDishName } from "../lib/dishes";
import type { RestaurantHit } from "../lib/genie-types";
import { Button } from "./ui/button";
import { DishPhoto } from "./ui/dish-photo";

const TILES_SHOWN = 4;

function Rating({ value }: { value: number }) {
  return (
    <span className="tabular inline-flex shrink-0 items-center gap-1 font-semibold">
      <Star aria-hidden="true" size={15} fill="currentColor" strokeWidth={0} className="text-gold" />
      <span className="sr-only">Rated </span>
      {value.toFixed(1)}
    </span>
  );
}

function menuLink(r: RestaurantHit): string {
  return `/restaurants/${encodeURIComponent(r.id)}`;
}

/** The dishes a search matched there, each named once. */
function found(r: RestaurantHit): string[] {
  return [...new Set(r.matching_dishes.map((d) => splitDishName(d.name).base))];
}

/** Restaurants to browse: a card each, led by the food. Server data only; names are plain text. */
export function RestaurantCards({ restaurants, showDishes }: { restaurants: readonly RestaurantHit[]; showDishes: boolean }) {
  return (
    <ul aria-label="Restaurants" className="grid gap-5 sm:grid-cols-2 nav:grid-cols-3 xl:grid-cols-4">
      {restaurants.map((r) => {
        const dishes = found(r);
        return (
          <li key={r.id}>
            <Link
              to={menuLink(r)}
              className="panel group flex h-full flex-col overflow-clip transition-[border-color,box-shadow] duration-200 hover:border-line-strong hover:shadow-lift"
            >
              <span className="relative block overflow-clip">
                <DishPhoto
                  name={coverDish(r.cuisine, r.id, showDishes ? dishes : [])}
                  size="large"
                  lazy
                  className={`aspect-[3/2] w-full transition-transform duration-500 ease-out-strong [@media(hover:hover)_and_(pointer:fine)]:group-hover:scale-[1.03] ${r.is_open ? "" : "opacity-60 grayscale"}`}
                />
                {!r.is_open && (
                  <span className="absolute bottom-3 left-3 rounded-full bg-canvas px-3 py-1 text-sm font-semibold">Closed now</span>
                )}
              </span>
              <span className="flex flex-1 flex-col gap-0.5 p-4">
                <span className="flex items-baseline justify-between gap-3">
                  <h3 className="title-row min-w-0">{r.name}</h3>
                  <Rating value={r.rating} />
                </span>
                <span className="text-muted">{r.cuisine}</span>
                {showDishes && dishes.length > 0 && <span className="text-muted">Has {dishes.slice(0, 3).join(", ")}</span>}
                <span className="tabular mt-auto pt-2 text-[0.9375rem] font-medium">
                  {r.is_open && `About ${r.eta_minutes} min, `}
                  {r.distance_km.toFixed(1)} km
                </span>
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/** Restaurants Genie found: small tiles, the first few until somebody asks for the rest. */
export function RestaurantTiles({ restaurants }: { restaurants: readonly RestaurantHit[] }) {
  const [all, setAll] = useState(false);
  if (restaurants.length === 0) return null;
  const shown = all ? restaurants : restaurants.slice(0, TILES_SHOWN);
  return (
    <div className="@container grid justify-items-start gap-3">
      <ul aria-label="Restaurants" className="grid w-full gap-2.5 @lg:grid-cols-2">
        {shown.map((r) => {
          const dishes = found(r);
          return (
            <li key={r.id} className="min-w-0">
              <Link
                to={menuLink(r)}
                className="flex items-center gap-3 rounded-2xl border border-line p-2 pr-3.5 transition-colors duration-150 hover:border-line-strong hover:bg-soft"
              >
                <DishPhoto name={coverDish(r.cuisine, r.id, dishes)} className="size-18 rounded-[0.625rem]" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline justify-between gap-2">
                    <h3 className="title-row truncate">{r.name}</h3>
                    <Rating value={r.rating} />
                  </span>
                  <span className="tabular block truncate text-[0.9375rem] text-muted">
                    {r.cuisine}, {r.is_open ? `${r.eta_minutes} min` : "closed now"}, {r.distance_km.toFixed(1)} km
                  </span>
                  {dishes.length > 0 && <span className="block truncate text-[0.9375rem]">{dishes.slice(0, 3).join(", ")}</span>}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      {!all && restaurants.length > TILES_SHOWN && (
        <Button variant="secondary" onClick={() => setAll(true)}>
          Show {restaurants.length - TILES_SHOWN} more
        </Button>
      )}
    </div>
  );
}
