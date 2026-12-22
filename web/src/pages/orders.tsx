import { Link } from "react-router";
import { PageHeading } from "../components/app-layout";
import { ButtonLink } from "../components/ui/button";
import { LoadError } from "../components/ui/notice";
import { Plate } from "../components/ui/plate";
import { pictured } from "../lib/dishes";
import { orderTitle, statusText } from "../lib/order-words";
import { useOrders } from "../lib/orders";
import { formatRupees } from "../lib/profile";
import type { OrderSummary } from "../lib/types";

const PLACED_AT = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

export function OrdersPage() {
  const { orders, error, reload } = useOrders();

  return (
    <div className="wrap max-w-[60rem] pt-8 pb-24 nav:pt-14">
      <PageHeading title="Orders" />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {orders === null && !error && <p className="text-muted">Loading orders…</p>}
      {orders?.length === 0 && <EmptyOrders />}
      {orders && orders.length > 0 && (
        <ul>
          {orders.map((o) => (
            <OrderRow key={o.order_id} order={o} />
          ))}
        </ul>
      )}
    </div>
  );
}

function OrderRow({ order }: { order: OrderSummary }) {
  return (
    <li className="border-t border-line last:border-b">
      <Link to={`/orders/${encodeURIComponent(order.order_id)}`} className="group flex items-center gap-3.5 py-4 nav:gap-5">
        <Plate name={pictured(order.lines.map((l) => l.name))} className="size-13 nav:size-16" />
        <div className="min-w-0 flex-1">
          <h2 className="title-row decoration-line-strong underline-offset-4 group-hover:underline">{orderTitle(order.lines)}</h2>
          <p className="text-muted">
            {order.restaurant.name}, <time dateTime={order.placed_at}>{PLACED_AT.format(new Date(order.placed_at))}</time>
          </p>
          <p className="text-muted sm:hidden">{statusText(order.status)}</p>
        </div>
        <span className="hidden text-muted sm:block">{statusText(order.status)}</span>
        <span className="tabular min-w-16 text-right font-semibold">{formatRupees(order.total)}</span>
      </Link>
    </li>
  );
}

function EmptyOrders() {
  return (
    <div className="flex flex-col items-center gap-2 py-10 text-center">
      <Plate name={null} size="large" className="mb-4 size-48" />
      <h2 className="title-section">No orders yet</h2>
      <p className="max-w-[26rem] text-muted">Orders you place here or from a connected assistant show up on this page.</p>
      <ButtonLink to="/chat" className="mt-4">
        Order something
      </ButtonLink>
    </div>
  );
}
