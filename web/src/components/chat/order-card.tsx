import type { Order } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";
import { laterOrder } from "../../lib/status-lines";
import { useCancelOrder, useLiveOrder } from "../../lib/use-order-tracking";
import { TrackerCard } from "./tracker-card";

const STATUS: Record<Order["status"], string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

/** An order the server placed, kept up to date from the live stream. Can be cancelled from here. */
export function OrderCard({ order: placed }: { order: Order }) {
  const cancel = useCancelOrder(placed.order_id);
  const order = laterOrder(useLiveOrder(placed), cancel.result);
  const cancelled = order.status === "CANCELLED";
  const headingId = `order-${order.order_id}`;

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-2 rounded-panel border border-line bg-surface p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 id={headingId} className="font-bold">
          {cancelled ? "Order cancelled" : "Order placed"}
        </h3>
        <span className="text-xs text-muted">
          {STATUS[order.status]} · {order.order_id}
        </span>
      </div>
      <p className="text-sm">{order.restaurant.name}</p>
      <ul className="text-sm">
        {order.lines.map((l) => (
          <li key={l.line_id} className="flex justify-between gap-3">
            <span>
              {l.quantity} × {l.name}
            </span>
            <span className="tabular">{formatRupees(l.line_total)}</span>
          </li>
        ))}
      </ul>
      <p className="flex justify-between border-t border-line pt-2 text-sm font-semibold">
        <span>Total</span>
        <span className="tabular">{formatRupees(order.bill.total)}</span>
      </p>
      <p className="text-xs text-muted">
        To {order.deliver_to.label}, {order.deliver_to.line} · about {order.eta_minutes} min
      </p>
      <TrackerCard order={order} cancel={cancel} />
    </section>
  );
}
