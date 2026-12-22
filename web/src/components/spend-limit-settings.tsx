import { useSpendLimit } from "../lib/safety";
import type { Profile } from "../lib/types";
import { Button } from "./ui/button";
import { TextField } from "./ui/field";
import { FormError } from "./ui/notice";

/** Settings, Agent spend limit: a per-order ceiling for Genie and connected assistants. */
export function SpendLimitSettings({ profile, onSaved }: { profile: Profile; onSaved: (profile: Profile) => void }) {
  const { value, setValue, fieldError, error, saved, saving, submit } = useSpendLimit(profile, onSaved);

  return (
    <form onSubmit={submit} noValidate className="flex max-w-80 flex-col gap-4">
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
        <Button type="submit" variant="secondary" busy={saving}>
          Save limit
        </Button>
        {/* A live region of its own, not role="status": Settings has one status, the profile's. */}
        <p aria-live="polite" className="min-h-6 font-medium text-ok">
          {saved}
        </p>
      </div>
    </form>
  );
}
