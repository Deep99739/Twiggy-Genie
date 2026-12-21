import type { GroupView } from "../lib/group";
import { formatRupees } from "../lib/profile";

/** Who has joined a group order and what each has picked. Names are guest-typed: plain text. */
export function GroupRoster({ group }: { group: GroupView }) {
  if (group.members.length === 0) return <p className="text-sm text-muted">Nobody has joined yet.</p>;
  return (
    <ul aria-label="Who's in" className="flex flex-col gap-1.5 text-sm">
      {group.members.map((m, i) => (
        <li key={i} className="flex flex-col">
          <div className="flex justify-between gap-3">
            <span>
              <span data-testid="member-name" className="font-semibold">
                {m.untrusted_content.name}
              </span>
              {m.is_you && " (you)"}
            </span>
            <span className="tabular">{formatRupees(m.subtotal)}</span>
          </div>
          {m.items.length > 0 ? (
            <span className="text-xs text-muted">
              {m.items.map((it) => `${it.quantity} × ${it.name}`).join(", ")}
            </span>
          ) : (
            <span className="text-xs text-muted">No dishes yet</span>
          )}
        </li>
      ))}
    </ul>
  );
}
