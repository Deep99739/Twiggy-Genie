import { useState } from "react";
import { ApiError, api } from "../../lib/api";
import type { Order } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";
import { Button } from "../ui/button";

const STATUS: Record<Order["status"], string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

/** An order the server placed, as the server reported it. Can be cancelled from here. */
export function OrderCard({ order: placed }: { order: Order }) {
  const [order, setOrder] = useState(placed);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancelled = order.status === "CANCELLED";
  const headingId = `order-${order.order_id}`;

  async function cancel() {
    setBusy(true);
    setError(null);
    try {
      setOrder((await api<{ order: Order }>(`/api/v1/orders/${encodeURIComponent(order.order_id)}/cancel`, { method: "POST", body: {} })).order);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't cancel the order.");
    } finally {
      setBusy(false);
    }
  }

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
      {order.cancellable && !cancelled && (
        <div>
          <Button variant="secondary" busy={busy} onClick={cancel}>
            Cancel order
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
