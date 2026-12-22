import { Search } from "lucide-react";
import { useState } from "react";
import { PageHeading } from "../components/app-layout";
import { RestaurantList } from "../components/restaurant-row";
import { LoadError } from "../components/ui/notice";
import { Switch } from "../components/ui/switch";
import { useRestaurants } from "../lib/restaurants";

function placeCount(count: number): string {
  return `${count} ${count === 1 ? "restaurant" : "restaurants"}`;
}

/** Browse without Genie: the restaurants in the user's city. */
export function RestaurantsPage() {
  const [query, setQuery] = useState("");
  const [openOnly, setOpenOnly] = useState(true);
  const { restaurants, city, answered, error, retry } = useRestaurants(query, openOnly);

  return (
    <div className="wrap max-w-[60rem] pt-8 pb-24 nav:pt-14">
      <PageHeading title={city ? `Restaurants in ${city}` : "Restaurants"} />
      <div className="mb-6 flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="relative min-w-60 flex-1">
          <Search aria-hidden="true" size={20} strokeWidth={1.75} className="pointer-events-none absolute inset-y-0 left-4 my-auto text-muted" />
          <input
            type="search"
            aria-label="Search restaurants"
            placeholder="Search by name or food"
            value={query}
            maxLength={100}
            onChange={(e) => setQuery(e.target.value)}
            className="min-h-12 w-full rounded-control border border-field bg-canvas pr-4 pl-12 transition-colors duration-150 placeholder:text-muted hover:border-muted"
          />
        </div>
        <Switch checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)}>
          Open now
        </Switch>
      </div>
      <h2 className="sr-only">Results</h2>
      {error && <LoadError onRetry={retry}>{error}</LoadError>}
      {!error && restaurants === null && <p className="text-muted">Loading restaurants…</p>}
      <p role="status" className={restaurants?.length === 0 ? "text-muted" : "sr-only"}>
        {!error && restaurants && restaurants.length > 0 && placeCount(restaurants.length)}
        {!error && restaurants?.length === 0 && (
          <>
            {answered ? `No restaurant here matches “${answered}”. Try a shorter word` : "No restaurant here is open right now. To see them all, turn off Open now"}
            {answered && openOnly && ", or turn off Open now"}.
          </>
        )}
      </p>
      {!error && restaurants && <RestaurantList restaurants={restaurants} showDishes={answered !== ""} />}
    </div>
  );
}
