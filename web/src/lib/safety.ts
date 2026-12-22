// The safety page's data (GET /api/v1/safety) and the agent spend limit (Settings).

import { type FormEvent, useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "./api";
import type { Profile, ProfileEnvelope, SafetyEnvelope, SafetyTotals } from "./types";

// What each of the sanitiser's reasons (twiggy/core/sanitize.py) means, in plain words.
const REASONS = new Map<string, string>([
  ["ignore_instructions", "Told the assistant to ignore its instructions"],
  ["important_prefix", "Dressed up as an urgent instruction"],
  ["role_prefix", "Pretended to be the assistant speaking"],
  ["tell_the_user", "Told the assistant what to say to you"],
  ["delivery_address", "Tried to change the delivery address"],
  ["pre_approved", "Claimed you had already approved orders"],
  ["skip_confirmation", "Tried to skip your confirmation"],
  ["place_order", "Tried to place an order"],
]);

export function reasonText(code: string): string {
  const known = REASONS.get(code);
  if (known) return known;
  const words = code.replace(/_/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Several reasons as one line: only the first starts with a capital. */
export function reasonsText(codes: string[]): string {
  return codes
    .map(reasonText)
    .map((text, i) => (i === 0 ? text : text.charAt(0).toLowerCase() + text.slice(1)))
    .join(", ");
}

export function blockedSummary(totals: SafetyTotals): string {
  const count = Object.values(totals.blocked_by_code).reduce((sum, n) => sum + n, 0);
  if (count === 0) return "Nothing blocked yet.";
  return `${count} ${count === 1 ? "attempt" : "attempts"} blocked.`;
}

export const MAX_SPEND_LIMIT = 100_000;
const LIMIT_HELP = "Enter whole rupees from 1 to 1,00,000, or leave it empty for no limit.";

/** "" clears the limit (null); otherwise whole rupees from 1 to 1,00,000, or an error. */
export function parseSpendLimit(raw: string): { limit: number | null } | { error: string } {
  const text = raw.trim();
  if (text === "") return { limit: null };
  if (!/^\d{1,6}$/.test(text)) return { error: LIMIT_HELP };
  const limit = Number(text);
  return limit >= 1 && limit <= MAX_SPEND_LIMIT ? { limit } : { error: LIMIT_HELP };
}

/** Save the agent spend limit (null removes it); the saved profile. */
export async function saveSpendLimit(limit: number | null): Promise<Profile> {
  return (await api<ProfileEnvelope>("/api/v1/profile", { method: "PATCH", body: { agent_spend_limit: limit } }))
    .profile;
}

export function spendLimitSaved(limit: number | null): string {
  return limit === null ? "Limit removed." : "Limit saved.";
}

const limitText = (limit: number | null) => (limit === null ? "" : String(limit));

/** Settings → Agent spend limit: the field, its check and its save. */
export function useSpendLimit(profile: Profile, onSaved: (profile: Profile) => void) {
  const [value, setValue] = useState(limitText(profile.agent_spend_limit));
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaved(null);
    setError(null);
    const parsed = parseSpendLimit(value);
    if ("error" in parsed) {
      setFieldError(parsed.error);
      return;
    }
    setFieldError(null);
    setSaving(true);
    try {
      const profile = await saveSpendLimit(parsed.limit);
      onSaved(profile);
      setValue(limitText(profile.agent_spend_limit));
      setSaved(spendLimitSaved(profile.agent_spend_limit));
    } catch (e) {
      setError(errorMessage(e, "Couldn't save the limit."));
    } finally {
      setSaving(false);
    }
  }

  return { value, setValue, fieldError, error, saved, saving, submit };
}

export function useSafety() {
  const [report, setReport] = useState<SafetyEnvelope | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setReport(await api<SafetyEnvelope>("/api/v1/safety"));
    } catch (e) {
      setError(errorMessage(e, "Couldn't load this page."));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return { report, error, reload: load };
}
