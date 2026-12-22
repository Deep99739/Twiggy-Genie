import { useState } from "react";
import { useParams } from "react-router";
import { PageHeading } from "../components/app-layout";
import { DishRow } from "../components/dish-row";
import { ReplaceCartDialog } from "../components/replace-cart-dialog";
import { Button, ButtonLink } from "../components/ui/button";
import { FormError, InfoNote, LoadError } from "../components/ui/notice";
import { Plate } from "../components/ui/plate";
import { Stepper } from "../components/ui/stepper";
import { Switch } from "../components/ui/switch";
import { MAX_QTY_PER_LINE, useCartEdits } from "../lib/cart-edit";
import { hasPhoto, splitDishName } from "../lib/dishes";
import { lineFor } from "../lib/group";
import { useLive } from "../lib/live";
import { dishCount, useMenuCart } from "../lib/menu-cart";
import { formatRupees } from "../lib/profile";
import { type MenuPage, hoursText, useMenu } from "../lib/restaurants";
import type { CartView } from "../lib/use-live";

/** One restaurant's menu, each dish checked by the server against the user's profile. */
export function RestaurantPage() {
  const { id = "" } = useParams();
  const { menu, missing, error, reload } = useMenu(id);

  return (
    <div className="wrap flex max-w-[60rem] flex-1 flex-col pt-8 nav:pt-14">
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
  const photos = [...new Set(fitting.filter((d) => hasPhoto(d.name)).map((d) => splitDishName(d.name).base))].slice(0, 3);

  return (
    <>
      <PageHeading
        title={restaurant.name}
        lede={`${restaurant.cuisine} in ${restaurant.city}, rated ${restaurant.rating.toFixed(1)}. ${hoursText(restaurant)}.`}
      >
        <div className="hidden shrink-0 -space-x-5 nav:flex">
          {photos.map((name) => (
            <Plate key={name} name={name} className="size-28" />
          ))}
        </div>
      </PageHeading>
      {/* Restaurant-written text: plain text only, never markup or a link. */}
      {about && <p className="-mt-3 mb-8 max-w-[40rem]">{about}</p>}
      {warnings.length > 0 && (
        <div className="mb-8 grid gap-3">
          {warnings.map((text) => (
            <InfoNote key={text}>{text}</InfoNote>
          ))}
        </div>
      )}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-1">
        <p>
          {fitting.length} of {dishes.length} dishes fit you
        </p>
        <Switch checked={fitOnly} onChange={(e) => setFitOnly(e.target.checked)}>
          Only show what I can eat
        </Switch>
      </div>
      <FormError>{error ?? edits.error}</FormError>
      <h2 className="sr-only">Menu</h2>
      {fitOnly && fitting.length === 0 && (
        <p className="text-muted">Nothing on this menu fits your diet and allergies. Turn off the switch to see it anyway.</p>
      )}
      <ul>
        {(fitOnly ? fitting : dishes).map((dish) => {
          const line = cart?.lines.find((l) => l.dish_id === dish.id && lineFor(l) === null);
          return (
            <DishRow key={dish.id} dish={dish}>
              {line ? (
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
              )}
            </DishRow>
          );
        })}
      </ul>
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

/** What is in the cart, kept in reach at the bottom of the menu. */
function CartBar({ cart, here }: { cart: CartView | null; here: string }) {
  if (!cart || cart.lines.length === 0) return <div className="pb-24" />;
  const elsewhere = cart.restaurant && cart.restaurant.id !== here ? ` from ${cart.restaurant.name}` : "";
  return (
    <div className="sticky bottom-[calc(4.75rem+env(safe-area-inset-bottom))] z-10 mt-6 mb-6 nav:bottom-6 nav:mb-20">
      <section
        aria-label="Your cart"
        className="animate-reveal flex items-center justify-between gap-4 rounded-full border border-line-strong bg-canvas p-2 pl-6 shadow-lift"
      >
        <p className="min-w-0">
          {dishCount(cart.item_count)}
          {elsewhere}, <span className="tabular font-semibold">{formatRupees(cart.bill.total)}</span>
        </p>
        <ButtonLink to="/chat" state={{ review: true }}>
          Review order
        </ButtonLink>
      </section>
    </div>
  );
}
