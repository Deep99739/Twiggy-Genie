import { type ReactNode, useId } from "react";
import { CITIES, DIETS } from "../lib/profile";
import { useProfileForm } from "../lib/profile-save";
import type { Allergen, City, Diet, Profile } from "../lib/types";
import { AllergyChips } from "./ui/allergy-chips";
import { Button } from "./ui/button";
import { DietMark } from "./ui/diet-mark";
import { SelectField, TextField } from "./ui/field";
import { FormError, InfoNote, StatusText } from "./ui/notice";

const CITY_OPTIONS = CITIES.map((c) => ({ value: c, label: c }));

export interface ProfileFormProps {
  profile: Profile;
  /** Onboarding asks for the diet outright instead of showing the account default. */
  mode: "onboarding" | "settings";
  onSaved(profile: Profile): void | Promise<void>;
  /** Shown next to the form, and told the diet and allergies as they are chosen. */
  beside?: (diet: Diet | null, allergens: ReadonlySet<Allergen>) => ReactNode;
}

/** Diet, allergies, budget, city and address line: onboarding and Settings. */
export function ProfileForm({ profile, mode, onSaved, beside }: ProfileFormProps) {
  const form = useProfileForm(profile, mode, onSaved);
  const { onboarding, fields, set, busy, error, fieldErrors, notes, status } = form;
  const { city, line, diet, allergens, budget } = fields;

  const main = (
    <form onSubmit={form.submit} noValidate className="flex min-w-0 flex-col gap-8">
      <DietChoice value={diet} onChange={set.diet} error={fieldErrors.diet} />
      <AllergyChips chosen={allergens} onChange={set.allergen} hint="Dishes tagged with these never reach your cart." />
      <div className="max-w-80">
        <TextField
          label="Default budget"
          optional
          prefix="₹"
          inputMode="numeric"
          value={budget}
          onChange={(e) => set.budget(e.target.value)}
          error={fieldErrors.budget}
          hint="What you usually spend on one order. Above it, Twiggy asks again before ordering."
        />
      </div>
      <section aria-labelledby="where">
        <h3 id="where" className="title-row mb-3 scroll-mt-24">
          Where to deliver
        </h3>
        <div className="grid gap-5 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <SelectField label="City" value={city} onChange={(e) => set.city(e.target.value as City)} options={CITY_OPTIONS} />
          <TextField
            label="Address line"
            optional={onboarding}
            value={line}
            maxLength={200}
            autoComplete="street-address"
            placeholder={onboarding ? "Flat, building, street" : undefined}
            onChange={(e) => set.line(e.target.value)}
            hint={onboarding ? `Leave empty to deliver to the ${city} city centre for now.` : undefined}
          />
        </div>
      </section>
      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-3" aria-live="polite">
          {notes.map((m) => (
            <InfoNote key={m.code}>{m.content}</InfoNote>
          ))}
        </div>
        <FormError>{error}</FormError>
        <div className="flex flex-wrap items-center gap-4">
          <Button type="submit" busy={busy}>
            {onboarding ? "Save and start ordering" : "Save profile"}
          </Button>
          {!onboarding && <StatusText>{status}</StatusText>}
        </div>
      </div>
    </form>
  );
  if (!beside) return main;
  return (
    <div className="grid gap-6 nav:grid-cols-[minmax(0,1fr)_minmax(0,25rem)] nav:items-start nav:gap-6">
      <div className="card nav:p-8">{main}</div>
      {beside(diet, allergens)}
    </div>
  );
}

function DietChoice({ value, onChange, error }: { value: Diet | null; onChange(d: Diet): void; error?: string }) {
  const name = useId();
  return (
    <fieldset aria-describedby={error ? `${name}-error` : undefined}>
      <legend className="title-row">Diet</legend>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {DIETS.map((d) => (
          <label
            key={d.value}
            className="flex cursor-pointer items-start gap-3 rounded-2xl border border-line-strong p-4 transition-colors duration-150 hover:border-muted has-checked:border-ink has-checked:bg-soft has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-ink"
          >
            <input
              type="radio"
              aria-labelledby={`${name}-${d.value}`}
              aria-describedby={`${name}-${d.value}-hint`}
              name={name}
              value={d.value}
              checked={value === d.value}
              onChange={() => onChange(d.value)}
              className="mt-0.5 size-5 shrink-0 cursor-pointer appearance-none rounded-full border-[1.5px] border-muted bg-canvas outline-none checked:border-[6px] checked:border-ink"
            />
            <span className="min-w-0">
              <span className="flex items-center gap-2 font-semibold">
                <span id={`${name}-${d.value}`}>{d.label}</span>
                <DietMark type={d.value} />
              </span>
              <span id={`${name}-${d.value}-hint`} className="block text-muted">
                {d.hint}
              </span>
            </span>
          </label>
        ))}
      </div>
      {error && (
        <p id={`${name}-error`} className="mt-3 font-medium text-danger">
          {error}
        </p>
      )}
    </fieldset>
  );
}
