import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import { PageHeading } from "../components/app-layout";
import { BillLines, BillTotal } from "../components/bill";
import { CancelOrder } from "../components/cancel-order";
import { OrderSteps } from "../components/order-steps";
import { ButtonLink } from "../components/ui/button";
import { DishPhoto } from "../components/ui/dish-photo";
import { LoadError } from "../components/ui/notice";
import { pictured } from "../lib/dishes";
import type { Order } from "../lib/genie-types";
import { orderHeading, useMinutesLeft, useOrderPage } from "../lib/order-page";
import { approvedText } from "../lib/order-words";
import { useTitle } from "../lib/title";
import type { CancelFlow } from "../lib/use-order-tracking";

/** One order: where it is now, and what is in it. */
export function OrderPage() {
  const { id = "" } = useParams();
  // Keyed by the order, so nothing from one order's page is left on the next.
  return <OrderView key={id} id={id} />;
}

function OrderView({ id }: { id: string }) {
  const { order, missing, error, reload, cancel } = useOrderPage(id);
  return (
    <div className="wrap pt-4 pb-20 nav:pt-6">
      <Link to="/orders" className="mb-3 inline-flex min-h-11 items-center gap-2 font-medium text-muted transition-colors duration-150 hover:text-ink">
        <ArrowLeft aria-hidden="true" size={18} strokeWidth={1.75} />
        All orders
      </Link>
      {missing && (
        <>
          <PageHeading title="Order not found" lede="It may belong to another account, or the link may be mistyped." />
          <ButtonLink to="/orders">See your orders</ButtonLink>
        </>
      )}
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {!order && !missing && !error && <PageHeading title="Your order" lede="Loading…" />}
      {order && <Tracked order={order} cancel={cancel} />}
    </div>
  );
}

function whatNow(order: Order, left: number | null): string {
  if (order.status === "CANCELLED") return `${order.restaurant.name} stopped before it left the kitchen.`;
  if (order.status === "DELIVERED") return `From ${order.restaurant.name}. Enjoy your food.`;
  const arrives = left === null ? "" : `It should arrive in about ${left} min. `;
  return `${arrives}${order.cancellable ? "You can cancel until it leaves the kitchen." : "It has left the kitchen."}`;
}

function Tracked({ order, cancel }: { order: Order; cancel: CancelFlow }) {
  const left = useMinutesLeft(order);
  const heading = orderHeading(order.status);
  useTitle(heading);
  const { deliver_to: to, bill } = order;
  const approved = approvedText(order.approved_by);

  return (
    <div className="grid gap-5 nav:grid-cols-[minmax(0,1fr)_24rem] nav:items-start">
      <div className="card nav:p-8">
        <h1 aria-live="polite" className="title-page">
          {heading}
        </h1>
        <p className="mt-2 text-muted">{whatNow(order, left)}</p>
        {order.status !== "CANCELLED" && (
          <div className="mt-6 border-t border-line pt-5">
            <OrderSteps order={order} roomy />
          </div>
        )}
        <CancelOrder order={order} cancel={cancel} className="mt-6 border-t border-line pt-6" />
      </div>
      <aside aria-label="Order summary" className="panel overflow-clip">
        <DishPhoto name={pictured(order.lines.map((l) => l.name))} size="large" className="aspect-[2/1] w-full" />
        <div className="flex flex-col gap-5 p-5 nav:p-6">
          <div>
            <h2 className="title-section">Order summary</h2>
            <p className="mt-1 text-muted">
              {order.restaurant.name} to {to.label}, {to.line}
            </p>
          </div>
          <BillLines lines={order.lines} />
          <BillTotal delivery={bill.delivery_fee} total={bill.total} />
          {approved && <p className="border-t border-line pt-5 text-muted">{approved}</p>}
        </div>
      </aside>
    </div>
  );
}
