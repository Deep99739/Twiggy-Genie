import { lineFor } from "../lib/group";
import { formatRupees } from "../lib/profile";
import type { CartLine } from "../lib/types";
import { DietMark } from "./ui/diet-mark";

/** The dishes on a preview or an order, with what each line costs. */
export function BillLines({ lines }: { lines: readonly CartLine[] }) {
  return (
    <ul className="grid gap-3 border-y border-line py-5">
      {lines.map((line) => {
        const who = lineFor(line);
        return (
          <li key={line.line_id} className="grid grid-cols-[auto_1fr_auto] items-baseline gap-x-3">
            <DietMark type={line.veg_type} size={14} labelled />
            <span className="min-w-0">
              {line.quantity} × {line.name}
              {/* A guest's name: plain text only. */}
              {who !== null && <span className="text-muted"> for {who}</span>}
            </span>
            <span className="tabular">{formatRupees(line.line_total)}</span>
          </li>
        );
      })}
    </ul>
  );
}

/** Delivery and the total. */
export function BillTotal({ delivery, total, totalTestId }: { delivery: number; total: number; totalTestId?: string }) {
  return (
    <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-2">
      <dt className="text-muted">Delivery</dt>
      <dd className="tabular text-right">{delivery === 0 ? "Free" : formatRupees(delivery)}</dd>
      <dt className="font-semibold">Total</dt>
      <dd className="tabular text-right font-semibold" data-testid={totalTestId}>
        {formatRupees(total)}
      </dd>
    </dl>
  );
}
