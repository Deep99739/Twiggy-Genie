import { statusText } from "../../lib/order-words";
import type { OrderStatus } from "../../lib/types";

/** Where an order is, in words; the colour only repeats it. */
export function StatusChip({ status, className = "" }: { status: OrderStatus; className?: string }) {
  const colour = status === "DELIVERED" ? "bg-ok-soft text-ok" : status === "CANCELLED" ? "bg-cream text-muted" : "bg-warn-soft text-ink";
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-3 py-1 text-sm font-semibold ${colour} ${className}`}>
      {statusText(status)}
    </span>
  );
}
