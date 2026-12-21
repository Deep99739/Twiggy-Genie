import { type FormEvent, useState } from "react";
import { ApiError, api } from "../lib/api";
import { parseSpendLimit } from "../lib/safety";
import type { Profile, ProfileEnvelope } from "../lib/types";
import { Button } from "./ui/button";
import { TextField } from "./ui/field";
import { FormError } from "./ui/notice";

/** Settings → Agent spend limit: a per-order ceiling for Genie and connected assistants. */
export function SpendLimitSettings({ profile, onSaved }: { profile: Profile; onSaved: (profile: Profile) => void }) {
  const [value, setValue] = useState(profile.agent_spend_limit === null ? "" : String(profile.agent_spend_limit));
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function onSubmit(e: FormEvent) {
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
      const r = await api<ProfileEnvelope>("/api/v1/profile", {
        method: "PATCH",
        body: { agent_spend_limit: parsed.limit },
      });
      onSaved(r.profile);
      setValue(r.profile.agent_spend_limit === null ? "" : String(r.profile.agent_spend_limit));
      setSaved(r.profile.agent_spend_limit === null ? "Limit removed." : "Limit saved.");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't save the limit.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-3">
      <TextField
        label="Agent spend limit"
        prefix="₹"
        inputMode="numeric"
        autoComplete="off"
        optional
        value={value}
        onChange={(e) => setValue(e.target.value)}
        hint="Leave empty for no limit."
        error={fieldError}
      />
      <FormError>{error}</FormError>
      <div className="flex items-center gap-3">
        <Button type="submit" busy={saving}>
          Save limit
        </Button>
        {/* A live region of its own, not role="status": Settings has one status, the profile's. */}
        <p aria-live="polite" className="min-h-5 text-sm font-medium text-primary">
          {saved}
        </p>
      </div>
    </form>
  );
}
