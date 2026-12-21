import { type FormEvent, useState } from "react";
import { useParams } from "react-router";
import { GroupRoster } from "../components/group-roster";
import { Button } from "../components/ui/button";
import { SelectField, TextField } from "../components/ui/field";
import { FormError } from "../components/ui/notice";
import type { Dish } from "../lib/genie-types";
import { type GroupView, capRemaining, quantityOf, timeLeft, you } from "../lib/group";
import { ALLERGENS, DIETS, formatRupees } from "../lib/profile";
import type { Diet } from "../lib/types";
import { type GuestGroup, useGuestGroup } from "../lib/use-group";

const MAX_QTY = 20;
const MAX_NAME = 40;

/** /g/:code: a guest of a group order, with no Twiggy account. They see the restaurant, the
 * menu checked against their own diet and allergies, and who else is in; never the host's
 * address, profile or budget (the server leaves those out). */
export function GuestGroupPage() {
  const { code = "" } = useParams();
  const guest = useGuestGroup(code);

  return (
    <main className="mx-auto flex max-w-[48rem] flex-col gap-4 p-4">
      {guest.phase === "loading" && <p className="text-sm text-muted">Loading the group order…</p>}
      {guest.phase === "failed" && (
        <div className="flex flex-col items-start gap-2">
          <FormError>{guest.error}</FormError>
          <Button variant="secondary" onClick={guest.retry}>
            Try again
          </Button>
        </div>
      )}
      {guest.phase === "join" && <JoinForm guest={guest} />}
      {guest.phase === "joined" && guest.group && <Joined guest={guest} group={guest.group} />}
    </main>
  );
}

function JoinForm({ guest }: { guest: GuestGroup }) {
  const [name, setName] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<ReadonlySet<string>>(() => new Set());

  function toggle(value: string) {
    setAllergens((all) => {
      const next = new Set(all);
      if (next.has(value)) next.delete(value);
      else next.add(value);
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
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <h1 className="text-xl font-bold">Join the group order</h1>
      <p className="text-sm text-muted">
        Pick your own dishes. They are checked against your diet and allergies, and the host places the order.
      </p>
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
      <fieldset className="flex flex-col gap-1.5">
        <legend className="text-sm font-semibold">Allergies</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {ALLERGENS.map((a) => (
            <label key={a.value} className="flex items-center gap-1.5 text-sm">
              <input type="checkbox" checked={allergens.has(a.value)} onChange={() => toggle(a.value)} />
              {a.label}
            </label>
          ))}
        </div>
      </fieldset>
      <div>
        <Button type="submit" busy={guest.joining} disabled={!name.trim()}>
          Join
        </Button>
      </div>
    </form>
  );
}

function Joined({ guest, group }: { guest: GuestGroup; group: GroupView }) {
  const me = you(group);
  const left = capRemaining(group);
  const canAdd = group.open_for_guests && group.status === "open";

  return (
    <>
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-bold">Group order at {group.restaurant.name}</h1>
        <p className="text-sm text-muted">
          {timeLeft(group, Date.now())}
          {left !== null && ` · you can add ${formatRupees(left)} more`}
        </p>
      </div>
      <FormError>{guest.error}</FormError>

      <section aria-label="Your dishes" className="flex flex-col gap-2 rounded-panel border border-line bg-surface p-4">
        <h2 className="font-semibold">Your dishes</h2>
        {me === null || me.items.length === 0 ? (
          <p className="text-sm text-muted">Nothing yet. Add dishes from the menu below.</p>
        ) : (
          <ul className="flex flex-col gap-1.5 text-sm">
            {me.items.map((it) => (
              <li key={it.dish_id} className="flex items-center justify-between gap-2">
                <span>
                  {it.quantity} × {it.name}
                </span>
                <span className="flex items-center gap-2">
                  <span className="tabular">{formatRupees(it.line_total)}</span>
                  {canAdd && (
                    <>
                      <Button
                        variant="secondary"
                        aria-label={`One fewer ${it.name}`}
                        disabled={guest.pending.has(it.dish_id)}
                        onClick={() => guest.setQuantity(it.dish_id, it.quantity - 1)}
                      >
                        −
                      </Button>
                      <Button
                        variant="quiet"
                        aria-label={`Remove ${it.name}`}
                        disabled={guest.pending.has(it.dish_id)}
                        onClick={() => guest.setQuantity(it.dish_id, 0)}
                      >
                        Remove
                      </Button>
                    </>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
        {me !== null && (
          <p className="text-sm">
            Your total <span className="tabular font-semibold">{formatRupees(me.subtotal)}</span>
          </p>
        )}
      </section>

      <section aria-label="Who's in" className="flex flex-col gap-2 rounded-panel border border-line bg-surface p-4">
        <h2 className="font-semibold">Who's in</h2>
        <GroupRoster group={group} />
      </section>

      <section aria-label="Menu" className="flex flex-col gap-2">
        <h2 className="font-semibold">Menu</h2>
        <ul className="flex flex-col gap-1.5">
          {guest.dishes.map((d) => (
            <MenuRow
              key={d.id}
              dish={d}
              quantity={quantityOf(group, d.id)}
              canAdd={canAdd}
              busy={guest.pending.has(d.id)}
              onAdd={(q) => guest.setQuantity(d.id, q)}
            />
          ))}
        </ul>
      </section>
    </>
  );
}

interface MenuRowProps {
  dish: Dish;
  quantity: number;
  canAdd: boolean;
  busy: boolean;
  onAdd: (quantity: number) => void;
}

function MenuRow({ dish, quantity, canAdd, busy, onAdd }: MenuRowProps) {
  return (
    <li
      data-testid={`dish-${dish.id}`}
      className="flex items-center justify-between gap-3 rounded-control border border-line bg-surface px-3 py-2 text-sm"
    >
      <div className="flex flex-col">
        <span className="font-semibold">{dish.name}</span>
        <span className="text-xs text-muted">
          {formatRupees(dish.price)}
          {dish.allergens.length > 0 && ` · contains ${dish.allergens.join(", ").replaceAll("_", " ")}`}
        </span>
        {!dish.compatible && (
          <span className="text-xs text-danger">
            Not for you: {dish.blocked_reasons.map((r) => r.detail).join(" ")}
          </span>
        )}
      </div>
      {dish.compatible && canAdd && (
        <Button
          variant="secondary"
          aria-label={`Add ${dish.name}`}
          busy={busy}
          disabled={quantity >= MAX_QTY}
          onClick={() => onAdd(quantity + 1)}
        >
          Add
        </Button>
      )}
    </li>
  );
}
