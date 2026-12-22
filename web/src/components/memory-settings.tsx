import { timesOrdered, useMemorySetting, usualBasket } from "../lib/memory";
import { formatRupees } from "../lib/profile";
import type { Profile } from "../lib/types";
import { useUsual } from "../lib/use-usual";
import { FormError } from "./ui/notice";

/** Settings → What Genie remembers: the usual order, and the switch that turns memory off. */
export function MemorySettings({ profile, onSaved }: { profile: Profile; onSaved: (profile: Profile) => void }) {
  const { usual, loaded, reload } = useUsual();
  const { enabled, saving, error, toggle } = useMemorySetting(profile, onSaved, reload);

  return (
    <div className="flex flex-col gap-4">
      <label className="flex items-center gap-3 text-sm font-semibold">
        <input
          type="checkbox"
          role="switch"
          checked={enabled}
          disabled={saving}
          onChange={toggle}
          className="size-5 accent-primary"
        />
        Remember my usual order
      </label>
      <FormError>{error}</FormError>
      {!enabled ? (
        <p className="text-sm text-muted">
          Memory is off. Genie won't suggest your usual, but you can still ask it to repeat a past order.
        </p>
      ) : !loaded ? (
        <p className="text-sm text-muted">Loading…</p>
      ) : usual ? (
        <div className="text-sm">
          <p className="font-semibold">Your usual from {usual.restaurant_name}</p>
          <p>
            {usualBasket(usual)} · {formatRupees(usual.total_now)} today
          </p>
          <p className="text-muted">{timesOrdered(usual.times_ordered)} recently</p>
        </div>
      ) : (
        <p className="text-sm text-muted">
          Nothing yet. Order the same thing from the same place twice and Genie will offer it as your usual.
        </p>
      )}
    </div>
  );
}
