import { useId } from "react";
import { ALLERGENS, CITIES, DIETS } from "../lib/profile";
import { useProfileForm } from "../lib/profile-save";
import type { City, Diet, Profile } from "../lib/types";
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
}

/** City, address line, diet, allergies and budget: onboarding and Settings → Profile. */
export function ProfileForm({ profile, mode, onSaved }: ProfileFormProps) {
  const form = useProfileForm(profile, mode, onSaved);
  const { onboarding, fields, set, busy, error, fieldErrors, notes, status } = form;
  const { city, line, diet, allergens, budget } = fields;

  return (
    <form onSubmit={form.submit} noValidate className="flex flex-col gap-8">
      <section aria-labelledby="where" className="grid gap-5 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <h2 id="where" className="sr-only">
          Where we deliver
        </h2>
        <SelectField
          label="City"
          value={city}
          onChange={(e) => set.city(e.target.value as City)}
          options={CITY_OPTIONS}
        />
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
      </section>

      <DietChoice value={diet} onChange={set.diet} error={fieldErrors.diet} />

      <fieldset className="flex flex-col gap-3">
        <legend className="text-sm font-semibold">Allergies</legend>
        <p className="-mt-1 text-xs text-muted">Dishes tagged with these never reach your cart.</p>
        <div className="flex flex-wrap gap-2">
          {ALLERGENS.map((a) => (
            <label
              key={a.value}
              className="inline-flex min-h-10 cursor-pointer items-center gap-2 rounded-full border border-line bg-surface py-1.5 pr-4 pl-3 text-sm transition-colors select-none hover:border-ink/40 has-checked:border-danger/50 has-checked:bg-danger-soft has-checked:text-danger has-focus-visible:outline-3 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent"
            >
              <input
                type="checkbox"
                checked={allergens.has(a.value)}
                onChange={(e) => set.allergen(a.value, e.target.checked)}
                className="size-4 cursor-pointer appearance-none rounded-[4px] border-[1.5px] border-muted bg-surface bg-center bg-no-repeat outline-none checked:border-danger checked:bg-danger checked:bg-[url('data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22%20viewBox=%220%200%2016%2016%22%3E%3Cpath%20d=%22M4%208.5l2.5%202.5L12%205.5%22%20fill=%22none%22%20stroke=%22white%22%20stroke-width=%222%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22/%3E%3C/svg%3E')]"
              />
              {a.label}
            </label>
          ))}
        </div>
      </fieldset>

      <div className="max-w-[16rem]">
        <TextField
          label="Default budget"
          optional
          prefix="₹"
          inputMode="numeric"
          value={budget}
          onChange={(e) => set.budget(e.target.value)}
          error={fieldErrors.budget}
          hint="What you usually spend on one order. Leave empty for no limit."
        />
      </div>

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
}

function DietChoice({ value, onChange, error }: { value: Diet | null; onChange(d: Diet): void; error?: string }) {
  const name = useId();
  return (
    <fieldset aria-describedby={error ? `${name}-error` : undefined} className="flex flex-col gap-3">
      <legend className="text-sm font-semibold">Diet</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {DIETS.map((d) => (
          <label
            key={d.value}
            className="flex cursor-pointer items-start gap-3 rounded-control border border-line bg-surface px-3.5 py-3 transition-colors hover:border-ink/40 has-checked:border-primary has-checked:bg-primary-soft has-focus-visible:outline-3 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent"
          >
            <input
              type="radio"
              aria-labelledby={`${name}-${d.value}`}
              aria-describedby={`${name}-${d.value}-hint`}
              name={name}
              value={d.value}
              checked={value === d.value}
              onChange={() => onChange(d.value)}
              className="mt-0.5 size-[18px] shrink-0 cursor-pointer appearance-none rounded-full border-[1.5px] border-muted bg-surface outline-none checked:border-[5px] checked:border-primary"
            />
            <span className="flex min-w-0 flex-col">
              <span className="flex items-center gap-2 text-sm font-semibold">
                <span id={`${name}-${d.value}`}>{d.label}</span>
                <DietMark diet={d.value} size={15} />
              </span>
              <span id={`${name}-${d.value}-hint`} className="text-xs text-muted">
                {d.hint}
              </span>
            </span>
          </label>
        ))}
      </div>
      {error && (
        <p id={`${name}-error`} className="text-xs font-medium text-danger">
          {error}
        </p>
      )}
    </fieldset>
  );
}
