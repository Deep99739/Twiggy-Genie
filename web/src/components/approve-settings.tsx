import { useApproveSetting } from "../lib/approval";
import type { Profile } from "../lib/types";
import { FormError } from "./ui/notice";
import { Switch } from "./ui/switch";

/** Settings, Approve orders on Twiggy: whether an assistant's order waits for a yes here. */
export function ApproveSettings({ profile, onSaved }: { profile: Profile; onSaved: (profile: Profile) => void }) {
  const { on, saving, error, toggle } = useApproveSetting(profile, onSaved);
  return (
    <div className="flex flex-col gap-4">
      <Switch checked={on} disabled={saving} onChange={toggle}>
        Ask me on Twiggy first
      </Switch>
      <FormError>{error}</FormError>
      <p className="text-muted">
        {on
          ? "Your assistant will give you a link. Nothing is ordered until you approve it there."
          : "Your assistant can place an order once you tell it yes in the chat."}
      </p>
    </div>
  );
}
