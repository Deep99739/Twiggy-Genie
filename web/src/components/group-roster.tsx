import { pictured } from "../lib/dishes";
import type { GroupView } from "../lib/group";
import { formatRupees } from "../lib/profile";
import { DishPhoto } from "./ui/dish-photo";

/** Who has joined a group order and what each has picked. Names are guest-typed: plain text. */
export function GroupRoster({ group }: { group: GroupView }) {
  if (group.members.length === 0) return <p className="text-muted">Nobody has joined yet.</p>;
  return (
    <ul aria-label="Who's in">
      {group.members.map((m, i) => (
        <li key={i} className="flex items-center gap-4 border-t border-line py-3 first:border-t-0">
          <DishPhoto name={pictured(m.items.map((it) => it.name))} className="size-12 rounded-[0.625rem]" />
          <div className="min-w-0 flex-1">
            <p>
              <span data-testid="member-name" className="font-semibold">
                {m.untrusted_content.name}
              </span>
              {m.is_you && " (you)"}
            </p>
            <p className="text-muted">
              {m.items.length > 0 ? m.items.map((it) => `${it.quantity} × ${it.name}`).join(", ") : "No dishes yet"}
            </p>
          </div>
          <span className="tabular">{formatRupees(m.subtotal)}</span>
        </li>
      ))}
    </ul>
  );
}
