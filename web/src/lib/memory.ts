import { useState } from "react";
import { api, errorMessage } from "./api";
import type { Profile, ProfileEnvelope, Usual } from "./types";

/** "1 × Mysore Masala Dosa, 2 × Idli Sambar". */
export function usualBasket(usual: Usual): string {
  return usual.lines.map((line) => `${line.quantity} × ${line.name}`).join(", ");
}

export function timesOrdered(count: number): string {
  return count === 2 ? "ordered twice" : `ordered ${count} times`;
}

/** Turn memory on or off; the saved profile. */
export async function setMemoryEnabled(enabled: boolean): Promise<Profile> {
  return (await api<ProfileEnvelope>("/api/v1/profile", { method: "PATCH", body: { memory_enabled: enabled } }))
    .profile;
}

/** Settings → What Genie remembers: the switch, saved at once; `afterSave` reloads the usual. */
export function useMemorySetting(
  profile: Profile,
  onSaved: (profile: Profile) => void,
  afterSave: () => Promise<void>,
) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function toggle() {
    setSaving(true);
    setError(null);
    try {
      onSaved(await setMemoryEnabled(!profile.memory_enabled));
      await afterSave();
    } catch (e) {
      setError(errorMessage(e, "Couldn't save that."));
    } finally {
      setSaving(false);
    }
  }

  return { enabled: profile.memory_enabled, saving, error, toggle };
}
