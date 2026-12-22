import { ArrowLeft, Clock, MapPin, Star } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link, useParams } from "react-router";
import { PageHeading } from "../components/app-layout";
import { BillTotal } from "../components/bill";
import { EmptyCart } from "../components/cart-panel";
import { DishMenu } from "../components/dish-menu";
import { ReplaceCartDialog } from "../components/replace-cart-dialog";
import { Button, ButtonLink } from "../components/ui/button";
import { DishPhoto } from "../components/ui/dish-photo";
import { FormError, InfoNote, LoadError } from "../components/ui/notice";
import { Stepper } from "../components/ui/stepper";
import { Switch } from "../components/ui/switch";
import { MAX_QTY_PER_LINE, useCartEdits } from "../lib/cart-edit";
import { dishPhoto, groupDishes } from "../lib/dishes";
import { lineFor } from "../lib/group";
import { useLive } from "../lib/live";
import { dishCount, useMenuCart } from "../lib/menu-cart";
import { lineText } from "../lib/order-words";
import { formatRupees } from "../lib/profile";
import { type MenuPage, type RestaurantInfo, hoursText, useMenu } from "../lib/restaurants";
import { useTitle } from "../lib/title";
import type { CartView } from "../lib/use-live";

/** One restaurant's menu, each dish checked by the server against the user's profile. */
export function RestaurantPage() {
  const { id = "" } = useParams();
  const { menu, missing, error, reload } = useMenu(id);

  return (
    <div className="wrap flex flex-1 flex-col pt-4 nav:pt-6">
      <Link to="/restaurants" className="mb-3 inline-flex min-h-11 items-center gap-2 self-start font-medium text-muted transition-colors duration-150 hover:text-ink">
        <ArrowLeft aria-hidden="true" size={18} strokeWidth={1.75} />
        All restaurants
      </Link>
      {missing && (
        <>
          <PageHeading title="Restaurant not found" lede="The link may be old or mistyped." />
          <div>
            <ButtonLink to="/restaurants">See all restaurants</ButtonLink>
          </div>
        </>
      )}
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {!menu && !missing && !error && <PageHeading title="Restaurant" lede="Loading the menu…" />}
      {menu && <Menu {...menu} />}
    </div>
  );
}

function Menu({ restaurant, dishes, about, warnings }: MenuPage) {
  const { cart, offerCart } = useLive();
  const [fitOnly, setFitOnly] = useState(true);
  const { adding, error, conflict, add, keepCart } = useMenuCart(offerCart);
  const edits = useCartEdits(offerCart);
  const fitting = dishes.filter((d) => d.compatible);

  return (
    <>
      <RestaurantHeader restaurant={restaurant} about={about} photos={groupDishes(fitting.length > 0 ? fitting : dishes).map((g) => g.name)} />
      {warnings.length > 0 && (
        <div className="mt-4 grid gap-3">
          {warnings.map((text) => (
            <InfoNote key={text}>{text}</InfoNote>
          ))}
        </div>
      )}
      <div className="mt-8 grid flex-1 content-start gap-6 lg:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="min-w-0 lg:pb-20">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-1">
            <div className="flex flex-wrap items-baseline gap-x-3">
              <h2 className="title-section">Menu</h2>
              <p className="text-muted">
                {fitting.length} of {dishes.length} dishes fit you
              </p>
            </div>
            <Switch checked={fitOnly} onChange={(e) => setFitOnly(e.target.checked)}>
              Only show what I can eat
            </Switch>
          </div>
          <FormError>{error ?? edits.error}</FormError>
          {fitOnly && fitting.length === 0 && (
            <p className="panel p-6 text-muted">Nothing on this menu fits your diet and allergies. Turn off the switch to see it anyway.</p>
          )}
          <DishMenu
            dishes={fitOnly ? fitting : dishes}
            action={(dish) => {
              const line = cart?.lines.find((l) => l.dish_id === dish.id && lineFor(l) === null);
              return line ? (
                <Stepper
                  name={dish.name}
                  quantity={line.quantity}
                  max={MAX_QTY_PER_LINE}
                  busy={edits.pending.has(line.line_id)}
                  onChange={(q) => edits.setQuantity(line, q)}
                />
              ) : (
                <Button
                  variant="secondary"
                  aria-label={`Add ${dish.name}`}
                  busy={adding === dish.id}
                  disabled={!restaurant.is_open || adding !== null}
                  onClick={() => void add(dish)}
                >
                  Add
                </Button>
              );
            }}
          />
        </div>
        <CartAside cart={cart} here={restaurant.id} />
      </div>
      <CartBar cart={cart} here={restaurant.id} />
      {conflict && (
        <ReplaceCartDialog
          restaurant={conflict.restaurant}
          busy={adding !== null}
          onReplace={() => void add(conflict.dish, true)}
          onKeep={keepCart}
        />
      )}
    </>
  );
}

/** Who cooks, whether they are open, and what their food looks like. */
function RestaurantHeader({ restaurant, about, photos }: { restaurant: RestaurantInfo; about: string | null; photos: string[] }) {
  const [main, second, third] = photos.filter((name) => dishPhoto(name) !== null);
  useTitle(restaurant.name);
  return (
    <div className="panel grid overflow-clip nav:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <div className="flex flex-col justify-center gap-4 p-5 nav:p-8">
        <div>
          <h1 className="title-page">{restaurant.name}</h1>
          <p className="mt-1 text-muted">
            {restaurant.cuisine} in {restaurant.city}
          </p>
        </div>
        <ul className="flex flex-wrap gap-x-6 gap-y-2 font-medium">
          <Fact icon={<Star aria-hidden="true" size={18} fill="currentColor" strokeWidth={0} className="text-gold" />}>
            Rated {restaurant.rating.toFixed(1)}
          </Fact>
          <Fact icon={<Clock aria-hidden="true" size={18} strokeWidth={1.75} className="text-muted" />}>{hoursText(restaurant)}</Fact>
          <Fact icon={<MapPin aria-hidden="true" size={18} strokeWidth={1.75} className="text-muted" />}>
            {restaurant.distance_km.toFixed(1)} km away
          </Fact>
        </ul>
        {/* Restaurant-written text: plain text only, never markup or a link. */}
        {about && <p className="max-w-[34rem] text-muted">{about}</p>}
      </div>
      {main && (
        <div className="grid h-44 grid-cols-[2fr_1fr] grid-rows-[repeat(2,minmax(0,1fr))] gap-1 max-nav:order-first nav:h-72">
          <DishPhoto name={main} size="large" className={`h-full min-h-0 w-full row-span-2 ${third ? "" : "col-span-2"}`} />
          {second && third && (
            <>
              <DishPhoto name={second} size="large" className="h-full min-h-0 w-full" />
              <DishPhoto name={third} size="large" className="h-full min-h-0 w-full" />
            </>
          )}
        </div>
      )}
    </div>
  );
}

function Fact({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <li className="tabular inline-flex items-center gap-2">
      {icon}
      {children}
    </li>
  );
}

/** The restaurant a cart is from, when it is not the one on this page. */
function elsewhere(cart: CartView, here: string): string | null {
  return cart.restaurant && cart.restaurant.id !== here ? cart.restaurant.name : null;
}

/** On wide screens the cart sits beside the menu, and stays there. */
function CartAside({ cart, here }: { cart: CartView | null; here: string }) {
  const filled = cart !== null && cart.lines.length > 0;
  const other = filled ? elsewhere(cart, here) : null;
  return (
    <div className="hidden lg:block">
      <div className="panel sticky top-21 flex max-h-[calc(100dvh-6.5rem)] flex-col overflow-y-auto">
        {!filled ? (
          <EmptyCart text="Your cart is empty. Dishes you add show up here." />
        ) : (
          <section aria-label="Your cart">
            <div className="border-b border-line px-5 py-4">
              <h2 className="font-semibold">Your cart</h2>
              <p className="text-muted">
                {dishCount(cart.item_count)}
                {other && ` from ${other}`}
              </p>
            </div>
            <ul className="grid gap-3 p-5">
              {cart.lines.map((line) => (
                <li key={line.line_id} className="flex items-baseline justify-between gap-3">
                  <span className="min-w-0">{lineText(line)}</span>
                  <span className="tabular">{formatRupees(line.line_total)}</span>
                </li>
              ))}
            </ul>
            <div className="grid gap-4 border-t border-line p-5">
              <BillTotal delivery={cart.bill.delivery_fee} total={cart.bill.total} />
              <ButtonLink to="/chat" state={{ review: true }}>
                Review order
              </ButtonLink>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

/** On narrower screens the cart is a bar, kept in reach at the bottom of the menu. */
function CartBar({ cart, here }: { cart: CartView | null; here: string }) {
  if (!cart || cart.lines.length === 0) return <div className="pb-10 lg:hidden" />;
  const other = elsewhere(cart, here);
  return (
    <div className="sticky bottom-[calc(4.75rem+env(safe-area-inset-bottom))] z-10 my-6 nav:bottom-6 lg:hidden">
      <section
        aria-label="Your cart"
        className="animate-reveal flex items-center justify-between gap-4 rounded-full border border-line-strong bg-canvas p-2 pl-6 shadow-lift"
      >
        <p className="min-w-0">
          {dishCount(cart.item_count)}
          {other && ` from ${other}`}, <span className="tabular font-semibold">{formatRupees(cart.bill.total)}</span>
        </p>
        <ButtonLink to="/chat" state={{ review: true }}>
          Review order
        </ButtonLink>
      </section>
    </div>
  );
}
