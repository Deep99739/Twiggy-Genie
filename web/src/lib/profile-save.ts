// Saving the profile form (onboarding and Settings → Profile): check, PATCH the profile,
// then add a newly typed address line as the default address.

import { type FormEvent, useState } from "react";
import { api, errorMessage } from "./api";
import { ALLERGENS, parseBudget } from "./profile";
import type { AddressEnvelope, Allergen, City, Diet, Message, Profile, ProfileEnvelope } from "./types";

const HOME_LABEL = "Home";
const CHOOSE_DIET = "Choose how you eat. Genie filters every menu by it.";

export interface ProfileFieldErrors {
  diet?: string;
  budget?: string;
}

/** The form's diet and budget checked: what is wrong with each, or the values to save. */
export function checkProfile(
  diet: Diet | null,
  budget: string,
): { fieldErrors: ProfileFieldErrors; valid: { diet: Diet; budget: number | null } | null } {
  const parsed = parseBudget(budget);
  const fieldErrors: ProfileFieldErrors = {};
  if (!diet) fieldErrors.diet = CHOOSE_DIET;
  if ("error" in parsed) fieldErrors.budget = parsed.error;
  if (!diet || "error" in parsed) return { fieldErrors, valid: null };
  return { fieldErrors, valid: { diet, budget: parsed.budget } };
}

export interface ProfileInput {
  city: City;
  diet: Diet;
  allergens: ReadonlySet<Allergen>;
  budget: number | null;
  /** The address line as typed, and as it was last saved. */
  line: string;
  savedLine: string;
  onboarding: boolean;
}

export interface SavedProfile {
  profile: Profile;
  messages: Message[];
  /** The address line the form shows after saving. */
  shownLine: string;
}

export async function saveProfile(input: ProfileInput): Promise<SavedProfile> {
  const saved = await api<ProfileEnvelope>("/api/v1/profile", {
    method: "PATCH",
    body: {
      city: input.city,
      diet: input.diet,
      allergens: ALLERGENS.map((a) => a.value).filter((a) => input.allergens.has(a)),
      budget: input.budget,
    },
  });
  let profile = saved.profile;
  const messages = [...saved.messages];

  // A new line becomes the default address; an untouched line is left to the server,
  // which moves the starting "Home" along with the city.
  const typed = input.line.trim();
  if (typed && typed !== input.savedLine.trim()) {
    const added = await api<AddressEnvelope>("/api/v1/addresses", {
      method: "POST",
      body: { label: HOME_LABEL, line: typed, city: input.city, make_default: true },
    });
    profile = { ...profile, default_address: added.address };
    messages.push(...added.messages);
  }
  if (profile.default_address && profile.default_address.city !== profile.city) {
    messages.push({
      code: "address_in_other_city",
      severity: "info",
      content: `Your default address is in ${profile.default_address.city}. Enter an address line in ${profile.city} to deliver there.`,
    });
  }
  const shownLine = input.onboarding ? typed : (profile.default_address?.line ?? "");
  return { profile, messages, shownLine };
}

/** The profile form's state and its submit. */
export function useProfileForm(
  profile: Profile,
  mode: "onboarding" | "settings",
  onSaved: (profile: Profile) => void | Promise<void>,
) {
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
  const [fieldErrors, setFieldErrors] = useState<ProfileFieldErrors>({});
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

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus("");
    setNotes([]);
    const checked = checkProfile(diet, budget);
    setFieldErrors(checked.fieldErrors);
    if (!checked.valid) return;

    setBusy(true);
    try {
      const saved = await saveProfile({ city, ...checked.valid, allergens, line, savedLine, onboarding });
      setLine(saved.shownLine);
      setSavedLine(saved.shownLine);
      setNotes(saved.messages);
      setStatus(onboarding ? "" : "Profile saved");
      await onSaved(saved.profile);
    } catch (e) {
      setError(errorMessage(e, "Something went wrong saving your profile. Try again."));
    } finally {
      setBusy(false);
    }
  }

  return {
    onboarding,
    fields: { city, line, diet, allergens, budget },
    set: { city: setCity, line: setLine, diet: setDiet, budget: setBudget, allergen: toggleAllergen },
    busy,
    error,
    fieldErrors,
    notes,
    status,
    submit,
  };
}
