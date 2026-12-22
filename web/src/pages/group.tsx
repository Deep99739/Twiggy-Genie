import { type FormEvent, useState } from "react";
import { useParams } from "react-router";
import { PageHeading } from "../components/app-layout";
import { DishRow } from "../components/dish-row";
import { GroupRoster } from "../components/group-roster";
import { AllergyChips } from "../components/ui/allergy-chips";
import { Button } from "../components/ui/button";
import { SelectField, TextField } from "../components/ui/field";
import { FormError, LoadError } from "../components/ui/notice";
import { Stepper } from "../components/ui/stepper";
import { MAX_QTY_PER_LINE } from "../lib/cart-edit";
import { type GroupView, capRemaining, quantityOf, timeLeft, you } from "../lib/group";
import { ALLERGENS, DIETS, formatRupees } from "../lib/profile";
import type { Allergen, Diet } from "../lib/types";
import { type GuestGroup, useGuestGroup } from "../lib/use-group";

const MAX_NAME = 40;

/** /g/:code: a guest of a group order, with no Twiggy account. They see the restaurant, the
 * menu checked against their own diet and allergies, and who else is in; never the host's
 * address, profile or budget (the server leaves those out). */
export function GuestGroupPage() {
  const { code = "" } = useParams();
  const guest = useGuestGroup(code);

  return (
    <div className={`wrap pt-6 pb-24 nav:pt-12 ${guest.phase === "joined" ? "" : "max-w-[39rem]"}`}>
      {guest.phase === "loading" && <p className="text-muted">Loading the group order…</p>}
      {guest.phase === "failed" && <LoadError onRetry={guest.retry}>{guest.error}</LoadError>}
      {guest.phase === "join" && <JoinForm guest={guest} />}
      {guest.phase === "joined" && guest.group && <Joined guest={guest} group={guest.group} />}
    </div>
  );
}

function JoinForm({ guest }: { guest: GuestGroup }) {
  const [name, setName] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<ReadonlySet<Allergen>>(() => new Set());

  function setAllergen(value: Allergen, on: boolean) {
    setAllergens((all) => {
      const next = new Set(all);
      if (on) next.add(value);
      else next.delete(value);
      return next;
    });
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void guest.join({
      name: name.trim(),
      diet,
      allergens: ALLERGENS.map((a) => a.value).filter((a) => allergens.has(a)),
    });
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-8">
      <PageHeading
        title="Join the group order"
        lede="Pick your own dishes. They are checked against your diet and allergies, and the host places the order."
      />
      <FormError>{guest.error}</FormError>
      <TextField
        label="Your name"
        value={name}
        maxLength={MAX_NAME}
        required
        autoComplete="given-name"
        aria-invalid={guest.errorField === "name" || undefined}
        onChange={(e) => setName(e.target.value)}
      />
      <SelectField
        label="Your diet"
        value={diet}
        options={DIETS.map((d) => ({ value: d.value, label: d.label }))}
        onChange={(e) => setDiet(e.target.value as Diet)}
      />
      <AllergyChips chosen={allergens} onChange={setAllergen} hint="Dishes tagged with these can't be added for you." />
      <div>
        <Button type="submit" busy={guest.joining} disabled={!name.trim()}>
          Join
        </Button>
      </div>
    </form>
  );
}

function Joined({ guest, group }: { guest: GuestGroup; group: GroupView }) {
  const left = capRemaining(group);
  const canAdd = group.open_for_guests && group.status === "open";

  return (
    <>
      <PageHeading
        title={`Group order at ${group.restaurant.name}`}
        lede={`${timeLeft(group, Date.now())}.${left === null ? "" : ` You can add ${formatRupees(left)} more.`}`}
      />
      <FormError>{guest.error}</FormError>
      <div className="grid gap-12 nav:grid-cols-[minmax(0,1fr)_24rem] nav:items-start nav:gap-16">
        <div className="grid gap-6 max-nav:order-first nav:sticky nav:top-6 nav:order-last">
          <YourDishes group={group} />
          <section aria-label="Who's in" className="card">
            <h2 className="title-section mb-2">Who's in</h2>
            <GroupRoster group={group} />
          </section>
        </div>
        <section aria-label="Menu" className="min-w-0">
          <h2 className="title-section mb-4">Menu</h2>
          <ul>
            {guest.dishes.map((dish) => {
              const quantity = quantityOf(group, dish.id);
              return (
                <DishRow key={dish.id} dish={dish} time="cooking">
                  {canAdd &&
                    (quantity === 0 ? (
                      <Button
                        variant="secondary"
                        aria-label={`Add ${dish.name}`}
                        busy={guest.pending.has(dish.id)}
                        onClick={() => guest.setQuantity(dish.id, 1)}
                      >
                        Add
                      </Button>
                    ) : (
                      <Stepper
                        name={dish.name}
                        quantity={quantity}
                        max={MAX_QTY_PER_LINE}
                        busy={guest.pending.has(dish.id)}
                        verbs={{ less: "One fewer", more: "Add" }}
                        onChange={(q) => guest.setQuantity(dish.id, q)}
                      />
                    ))}
                </DishRow>
              );
            })}
          </ul>
        </section>
      </div>
    </>
  );
}

function YourDishes({ group }: { group: GroupView }) {
  const me = you(group);
  return (
    <section aria-label="Your dishes" className="card">
      <h2 className="title-section">Your dishes</h2>
      {me === null || me.items.length === 0 ? (
        <p className="mt-1 text-muted">Nothing yet. Add dishes from the menu.</p>
      ) : (
        <ul className="mt-4 grid gap-3 border-y border-line py-4">
          {me.items.map((it) => (
            <li key={it.dish_id} className="flex justify-between gap-3">
              <span>
                {it.quantity} × {it.name}
              </span>
              <span className="tabular">{formatRupees(it.line_total)}</span>
            </li>
          ))}
        </ul>
      )}
      {me !== null && (
        <p className="mt-4 flex justify-between font-semibold">
          <span>Your total</span>
          <span className="tabular">{formatRupees(me.subtotal)}</span>
        </p>
      )}
    </section>
  );
}
