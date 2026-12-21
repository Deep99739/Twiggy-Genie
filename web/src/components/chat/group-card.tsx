import { useId } from "react";
import { type GroupView, LOCK_AND_REVIEW, timeLeft } from "../../lib/group";
import { formatRupees } from "../../lib/profile";
import { useCopy, useHostGroup } from "../../lib/use-group";
import { GroupRoster } from "../group-roster";
import { Button } from "../ui/button";

interface GroupCardProps {
  initial: GroupView;
  /** A turn is streaming: wait for it before sending another. */
  disabled: boolean;
  onSend: (text: string) => void;
}

/** The host's group order after start_group_order: the link to share and who has joined. */
export function GroupCard({ initial, disabled, onSend }: GroupCardProps) {
  const { group, current } = useHostGroup(initial);
  const { state, copy } = useCopy();
  const linkId = useId();
  const open = group.status === "open";

  return (
    <section aria-label="Group order" className="flex flex-col gap-2 rounded-panel border border-line bg-surface p-4">
      <p className="font-bold">Group order at {group.restaurant.name}</p>
      <p className="text-sm text-muted">
        {timeLeft(group, Date.now())}
        {group.per_person_cap !== null && ` · up to ${formatRupees(group.per_person_cap)} each`}
      </p>
      {open && (
        <div className="flex flex-col gap-1">
          <label htmlFor={linkId} className="text-sm font-semibold">
            Share link
          </label>
          <div className="flex gap-2">
            <input
              id={linkId}
              readOnly
              value={group.share_url}
              onFocus={(e) => e.currentTarget.select()}
              className="min-w-0 flex-1 rounded-control border border-line bg-canvas px-2 text-sm"
            />
            <Button variant="secondary" onClick={() => copy(group.share_url)}>
              Copy link
            </Button>
          </div>
          <p role="status" className="min-h-5 text-xs text-muted">
            {state === "copied" ? "Link copied" : state === "failed" ? "Couldn't copy. Select the link and copy it." : ""}
          </p>
        </div>
      )}
      <h3 className="text-sm font-semibold">Who's in</h3>
      <GroupRoster group={group} />
      <p className="text-sm">
        Total so far <span className="tabular font-semibold">{formatRupees(group.total)}</span>
      </p>
      {open && current && (
        <div>
          <Button disabled={disabled} onClick={() => onSend(LOCK_AND_REVIEW)}>
            Lock and review
          </Button>
        </div>
      )}
    </section>
  );
}
