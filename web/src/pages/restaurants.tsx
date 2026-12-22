import { Search } from "lucide-react";
import { useState } from "react";
import { PageHeading } from "../components/app-layout";
import { RestaurantCards } from "../components/restaurant-row";
import { DishPhoto } from "../components/ui/dish-photo";
import { LoadError } from "../components/ui/notice";
import { Switch } from "../components/ui/switch";
import { cuisineDish } from "../lib/dishes";
import { useRestaurants } from "../lib/restaurants";

function placeCount(count: number): string {
  return `${count} ${count === 1 ? "restaurant" : "restaurants"}`;
}

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** Browse without Genie: the restaurants in the user's city. */
export function RestaurantsPage() {
  const [query, setQuery] = useState("");
  const [openOnly, setOpenOnly] = useState(true);
  const { restaurants, city, cuisines, answered, error, retry } = useRestaurants(query, openOnly);
  const byCuisine = cuisines.some((c) => same(c, answered));

  return (
    <div className="wrap pt-8 pb-20 nav:pt-10">
      <PageHeading title={city ? `Restaurants in ${city}` : "Restaurants"}>
        <div className="flex w-full flex-wrap items-center gap-x-6 gap-y-2 nav:w-auto">
          <div className="relative min-w-60 flex-1 nav:w-80">
            <Search aria-hidden="true" size={20} strokeWidth={1.75} className="pointer-events-none absolute inset-y-0 left-4 my-auto text-muted" />
            <input
              type="search"
              aria-label="Search restaurants"
              placeholder="Search by name or food"
              value={query}
              maxLength={100}
              onChange={(e) => setQuery(e.target.value)}
              className="min-h-12 w-full rounded-full border border-field bg-canvas pr-4 pl-12 transition-colors duration-150 placeholder:text-muted hover:border-muted"
            />
          </div>
          <Switch checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)}>
            Open now
          </Switch>
        </div>
      </PageHeading>

      {cuisines.length > 1 && (
        <CuisineButtons cuisines={cuisines} chosen={query} onChoose={setQuery} />
      )}

      <h2 className="sr-only">Results</h2>
      {error && <LoadError onRetry={retry}>{error}</LoadError>}
      {!error && restaurants === null && <LoadingCards />}
      <p role="status" className={restaurants?.length === 0 ? "panel p-6 text-muted" : "mb-4 text-muted empty:hidden"}>
        {!error && restaurants && restaurants.length > 0 && placeCount(restaurants.length)}
        {!error && restaurants?.length === 0 && (
          <>
            {answered ? `No restaurant here matches “${answered}”. Try a shorter word` : "No restaurant here is open right now. To see them all, turn off Open now"}
            {answered && openOnly && ", or turn off Open now"}.
          </>
        )}
      </p>
      {!error && restaurants && restaurants.length > 0 && (
        <RestaurantCards restaurants={restaurants} showDishes={answered !== "" && !byCuisine} />
      )}
    </div>
  );
}

/** The cuisines this city has, each by its best-known dish. Pressing one searches for it. */
function CuisineButtons({ cuisines, chosen, onChoose }: { cuisines: readonly string[]; chosen: string; onChoose: (cuisine: string) => void }) {
  return (
    <div role="group" aria-label="Cuisines" className="-mx-1 mb-8 flex gap-3 overflow-x-auto px-1 py-1 sm:gap-6">
      {cuisines.map((cuisine) => {
        const on = same(cuisine, chosen);
        return (
          <button
            key={cuisine}
            type="button"
            aria-pressed={on}
            onClick={() => onChoose(on ? "" : cuisine)}
            className="group flex w-24 shrink-0 flex-col items-center gap-2.5 rounded-2xl text-center text-[0.9375rem] font-medium transition-transform duration-150 ease-out-strong active:scale-[.97] aria-pressed:font-semibold"
          >
            <DishPhoto
              name={cuisineDish(cuisine)}
              className="size-20 rounded-full outline-2 outline-offset-3 outline-transparent transition-[outline-color] duration-150 group-hover:outline-line-strong group-aria-pressed:outline-tomato"
            />
            {cuisine}
          </button>
        );
      })}
    </div>
  );
}

function LoadingCards() {
  return (
    <div aria-busy="true">
      <p className="sr-only">Loading restaurants…</p>
      <div aria-hidden="true" className="grid gap-5 sm:grid-cols-2 nav:grid-cols-3 xl:grid-cols-4">
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} className="panel overflow-clip">
            <div className="aspect-[3/2] bg-cream" />
            <div className="grid gap-2.5 p-4">
              <div className="skeleton h-5 w-3/5" />
              <div className="skeleton h-4 w-2/5" />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
