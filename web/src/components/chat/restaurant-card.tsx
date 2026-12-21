import type { RestaurantHit } from "../../lib/genie-types";

/** One restaurant from search_restaurants. Server data only; names are plain text. */
export function RestaurantCard({ restaurant }: { restaurant: RestaurantHit }) {
  const dishes = restaurant.matching_dishes.slice(0, 3).map((d) => d.name);
  return (
    <div className="rounded-control border border-line bg-surface px-3 py-2 text-sm">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-semibold">{restaurant.name}</span>
        <span className="text-xs text-muted">{restaurant.is_open ? "Open" : "Closed"}</span>
      </div>
      <p className="text-xs text-muted">
        {restaurant.cuisine} · ★ {restaurant.rating.toFixed(1)} · {restaurant.distance_km.toFixed(1)} km · about{" "}
        {restaurant.eta_minutes} min
      </p>
      {dishes.length > 0 && <p className="mt-1 text-xs">{dishes.join(", ")}</p>}
    </div>
  );
}

export function RestaurantList({ restaurants }: { restaurants: RestaurantHit[] }) {
  if (restaurants.length === 0) return null;
  return (
    <ul aria-label="Restaurants" className="grid gap-1.5 sm:grid-cols-2">
      {restaurants.map((r) => (
        <li key={r.id}>
          <RestaurantCard restaurant={r} />
        </li>
      ))}
    </ul>
  );
}
