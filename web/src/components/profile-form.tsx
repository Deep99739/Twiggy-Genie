import { type FormEvent, useId, useState } from "react";
import { ApiError, api } from "../lib/api";
import { ALLERGENS, CITIES, DIETS, parseBudget } from "../lib/profile";
import type { AddressEnvelope, Allergen, City, Diet, Message, Profile, ProfileEnvelope } from "../lib/types";
import { Button } from "./ui/button";
import { DietMark } from "./ui/diet-mark";
import { SelectField, TextField } from "./ui/field";
import { FormError, InfoNote, StatusText } from "./ui/notice";

const HOME_LABEL = "Home";
const CITY_OPTIONS = CITIES.map((c) => ({ value: c, label: c }));

export interface ProfileFormProps {
  profile: Profile;
  /** Onboarding asks for the diet outright instead of showing the account default. */
  mode: "onboarding" | "settings";
  onSaved(profile: Profile): void | Promise<void>;
}

/** City, address line, diet, allergies and budget: onboarding and Settings → Profile. */
export function ProfileForm({ profile, mode, onSaved }: ProfileFormProps) {
  const onboarding = mode === "onboarding";
  const initialLine = onboarding ? "" : (profile.default_address?.line ?? "");

  const [city, setCity] = useState<City>(profile.city ?? "Bengaluru");
  const [line, setLine] = useState(initialLine);
  const [savedLine, setSavedLine] = useState(initialLine);
  const [diet, setDiet] = useState<Diet | null>(onboarding ? null : profile.diet);
  const [allergens, setAllergens] = useState<Set<Allergen>>(new Set(profile.allergens));
  const [budget, setBudget] = useState(profile.budget === null ? "" : String(profile.budget));

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<{ diet?: string; budget?: string }>({});
  const [notes, setNotes] = useState<Message[]>([]);
  const [status, setStatus] = useState("");

  function toggleAllergen(value: Allergen, on: boolean) {
    setAllergens((current) => {
      const next = new Set(current);
      if (on) next.add(value);
      else next.delete(value);
      return next;
    });
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus("");
    setNotes([]);

    const parsed = parseBudget(budget);
    const problems: { diet?: string; budget?: string } = {};
    if (!diet) problems.diet = "Choose how you eat. Genie filters every menu by it.";
    if ("error" in parsed) problems.budget = parsed.error;
    setFieldErrors(problems);
    if (!diet || "error" in parsed) return;

    setBusy(true);
    try {
      const saved = await api<ProfileEnvelope>("/api/v1/profile", {
        method: "PATCH",
        body: {
          city,
          diet,
          allergens: ALLERGENS.map((a) => a.value).filter((a) => allergens.has(a)),
          budget: parsed.budget,
        },
      });
      let next = saved.profile;
      const messages = [...saved.messages];

      // A new line becomes the default address; an untouched line is left to the
      // server, which moves the starting "Home" along with the city.
      const typed = line.trim();
      if (typed && typed !== savedLine.trim()) {
        const added = await api<AddressEnvelope>("/api/v1/addresses", {
          method: "POST",
          body: { label: HOME_LABEL, line: typed, city, make_default: true },
        });
        next = { ...next, default_address: added.address };
        messages.push(...added.messages);
      }
      const shownLine = onboarding ? typed : (next.default_address?.line ?? "");
      setLine(shownLine);
      setSavedLine(shownLine);
      if (next.default_address && next.default_address.city !== next.city) {
        messages.push({
          code: "address_in_other_city",
          severity: "info",
          content: `Your default address is in ${next.default_address.city}. Enter an address line in ${next.city} to deliver there.`,
        });
      }
      setNotes(messages);
      setStatus(onboarding ? "" : "Profile saved");
      await onSaved(next);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong saving your profile. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-8">
      <section aria-labelledby="where" className="grid gap-5 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <h2 id="where" className="sr-only">
          Where we deliver
        </h2>
        <SelectField
          label="City"
          value={city}
          onChange={(e) => setCity(e.target.value as City)}
          options={CITY_OPTIONS}
        />
        <TextField
          label="Address line"
          optional={onboarding}
          value={line}
          maxLength={200}
          autoComplete="street-address"
          placeholder={onboarding ? "Flat, building, street" : undefined}
          onChange={(e) => setLine(e.target.value)}
          hint={onboarding ? `Leave empty to deliver to the ${city} city centre for now.` : undefined}
        />
      </section>

      <DietChoice value={diet} onChange={setDiet} error={fieldErrors.diet} />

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
                onChange={(e) => toggleAllergen(a.value, e.target.checked)}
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
          onChange={(e) => setBudget(e.target.value)}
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
