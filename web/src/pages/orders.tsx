import { ReceiptText } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { PageHeading } from "../components/app-layout";
import { Button } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { ApiError, api } from "../lib/api";
import { formatRupees } from "../lib/profile";
import type { OrderStatus, OrderSummary, OrdersEnvelope } from "../lib/types";

const ORDERS_SHOWN = 20; // the API's most per request

const STATUS: Record<OrderStatus, { label: string; tone: string }> = {
  PLACED: { label: "Placed", tone: "bg-accent-soft text-ink" },
  ACCEPTED: { label: "Accepted", tone: "bg-accent-soft text-ink" },
  PREPARING: { label: "Preparing", tone: "bg-accent-soft text-ink" },
  OUT_FOR_DELIVERY: { label: "Out for delivery", tone: "bg-primary text-surface" },
  DELIVERED: { label: "Delivered", tone: "bg-primary-soft text-primary" },
  CANCELLED: { label: "Cancelled", tone: "bg-canvas text-muted" },
};

const PLACED_AT = new Intl.DateTimeFormat("en-IN", {
  day: "numeric",
  month: "short",
  hour: "numeric",
  minute: "2-digit",
});

export function OrdersPage() {
  const [orders, setOrders] = useState<OrderSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setOrders((await api<OrdersEnvelope>(`/api/v1/orders?limit=${ORDERS_SHOWN}`)).orders);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't load your orders.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="max-w-[48rem]">
      <PageHeading title="Orders" lede="Everything you've ordered, from Genie or a connected assistant." />
      {error && (
        <div className="flex flex-col items-start gap-3">
          <FormError>{error}</FormError>
          <Button variant="secondary" onClick={load}>
            Try again
          </Button>
        </div>
      )}
      {orders === null && !error && <p className="text-sm text-muted">Loading orders…</p>}
      {orders?.length === 0 && <EmptyOrders />}
      {orders && orders.length > 0 && (
        <ul className="divide-y divide-line rounded-panel border border-line bg-surface">
          {orders.map((o) => (
            <OrderRow key={o.order_id} order={o} />
          ))}
        </ul>
      )}
    </div>
  );
}

function OrderRow({ order }: { order: OrderSummary }) {
  const status = STATUS[order.status];
  return (
    <li className="grid gap-3 px-5 py-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:gap-6">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h2 className="text-base font-bold">{order.restaurant.name}</h2>
          <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${status.tone}`}>{status.label}</span>
        </div>
        <p className="mt-0.5 text-xs text-muted">
          <time dateTime={order.placed_at}>{PLACED_AT.format(new Date(order.placed_at))}</time>
        </p>
        <ul className="mt-2 text-sm text-ink/85">
          {order.lines.map((line) => (
            <li key={line.line_id}>
              <span className="tabular">{line.quantity}</span> × {line.name}
            </li>
          ))}
        </ul>
      </div>
      <p className="tabular text-lg font-bold sm:text-right">{formatRupees(order.total)}</p>
    </li>
  );
}

function EmptyOrders() {
  return (
    <div className="flex flex-col items-start gap-4 rounded-panel border border-dashed border-line px-6 py-10">
      <ReceiptText aria-hidden="true" size={28} strokeWidth={1.6} className="text-primary" />
      <div>
        <h2 className="text-lg font-bold">No orders yet</h2>
        <p className="mt-1 max-w-[46ch] text-sm text-muted">
          Ask Genie for something to eat, or order from a connected assistant. Orders from both show up here.
        </p>
      </div>
      <Link
        to="/chat"
        className="inline-flex min-h-11 items-center rounded-control bg-primary px-4 text-sm font-semibold text-surface hover:bg-primary-strong"
      >
        Open chat
      </Link>
    </div>
  );
}
