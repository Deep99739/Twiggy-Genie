import { type GroupView, LOCK_AND_REVIEW, timeLeft } from "../../lib/group";
import { formatRupees } from "../../lib/profile";
import { useHostGroup } from "../../lib/use-group";
import { CopyField } from "../copy-field";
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
  const open = group.status === "open";
  const cap = group.per_person_cap;

  return (
    <section aria-label="Group order" className="rounded-2xl border border-line-strong p-5 flex max-w-[36rem] flex-col gap-6">
      <div>
        <h3 className="title-section">Group order at {group.restaurant.name}</h3>
        <p className="text-muted">
          {timeLeft(group, Date.now())}
          {cap !== null && `, up to ${formatRupees(cap)} each`}. You pay for everyone.
        </p>
      </div>
      {open && <CopyField label="Share link" value={group.share_url} copyLabel="Copy link" mono={false} />}
      <div>
        <h4 className="mb-1 font-semibold">Who's in</h4>
        <GroupRoster group={group} />
      </div>
      <p className="flex justify-between border-t border-line pt-5 font-semibold">
        <span>Total so far</span>
        <span className="tabular">{formatRupees(group.total)}</span>
      </p>
      {open && current && (
        <Button disabled={disabled} onClick={() => onSend(LOCK_AND_REVIEW)}>
          Lock and review
        </Button>
      )}
    </section>
  );
}
