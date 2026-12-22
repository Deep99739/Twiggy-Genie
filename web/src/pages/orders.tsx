import { ReceiptText } from "lucide-react";
import { Link } from "react-router";
import { PageHeading } from "../components/app-layout";
import { ButtonLink } from "../components/ui/button";
import { DishPhoto } from "../components/ui/dish-photo";
import { LoadError } from "../components/ui/notice";
import { StatusChip } from "../components/ui/status-chip";
import { pictured } from "../lib/dishes";
import { isUnderway, orderTitle } from "../lib/order-words";
import { useOrders } from "../lib/orders";
import { formatRupees } from "../lib/profile";
import type { OrderSummary } from "../lib/types";

const PLACED_AT = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

export function OrdersPage() {
  const { orders, error, reload } = useOrders();
  const underway = orders?.filter((o) => isUnderway(o.status)) ?? [];
  const past = orders?.filter((o) => !isUnderway(o.status)) ?? [];

  return (
    <div className="wrap pt-8 pb-20 nav:pt-10">
      <PageHeading title="Orders" />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {orders === null && !error && <LoadingOrders />}
      {orders?.length === 0 && <EmptyOrders />}
      <div className="grid gap-8">
        {underway.length > 0 && <OrderGroup title="On the way" orders={underway} />}
        {past.length > 0 && <OrderGroup title="Past orders" orders={past} />}
      </div>
    </div>
  );
}

function OrderGroup({ title, orders }: { title: string; orders: readonly OrderSummary[] }) {
  return (
    <section aria-label={title}>
      <h2 className="title-section mb-3">{title}</h2>
      <ul className="panel overflow-clip">
        {orders.map((o) => (
          <OrderRow key={o.order_id} order={o} />
        ))}
      </ul>
    </section>
  );
}

function OrderRow({ order }: { order: OrderSummary }) {
  return (
    <li className="border-t border-line first:border-t-0">
      <Link
        to={`/orders/${encodeURIComponent(order.order_id)}`}
        className="flex items-center gap-4 p-4 -outline-offset-2 transition-colors duration-150 hover:bg-soft nav:gap-5 nav:px-5"
      >
        <DishPhoto name={pictured(order.lines.map((l) => l.name))} className="size-16 rounded-xl" />
        <div className="min-w-0 flex-1">
          <h3 className="title-row">{orderTitle(order.lines)}</h3>
          <p className="text-muted">
            {order.restaurant.name}, <time dateTime={order.placed_at}>{PLACED_AT.format(new Date(order.placed_at))}</time>
          </p>
          <StatusChip status={order.status} className="mt-2 sm:hidden" />
        </div>
        <StatusChip status={order.status} className="max-sm:hidden" />
        <span className="tabular min-w-16 text-right font-semibold">{formatRupees(order.total)}</span>
      </Link>
    </li>
  );
}

function LoadingOrders() {
  return (
    <div aria-busy="true" className="panel">
      <p className="sr-only">Loading orders…</p>
      {[0, 1, 2].map((i) => (
        <div key={i} aria-hidden="true" className="flex items-center gap-5 border-t border-line p-4 first:border-t-0">
          <div className="skeleton size-16" />
          <div className="grid flex-1 gap-2.5">
            <div className="skeleton h-5 w-2/5" />
            <div className="skeleton h-4 w-1/4" />
          </div>
        </div>
      ))}
    </div>
  );
}

function EmptyOrders() {
  return (
    <div className="panel flex flex-col items-center gap-2 px-6 py-14 text-center">
      <span aria-hidden="true" className="mb-3 grid size-18 place-items-center rounded-full bg-cream">
        <ReceiptText size={28} strokeWidth={1.5} />
      </span>
      <h2 className="title-section">No orders yet</h2>
      <p className="max-w-[26rem] text-muted">Orders you place here or from a connected assistant show up on this page.</p>
      <ButtonLink to="/chat" className="mt-4">
        Order something
      </ButtonLink>
    </div>
  );
}
