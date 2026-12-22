import type { Order } from "../../lib/genie-types";
import { useMinutesLeft } from "../../lib/order-page";
import { statusText } from "../../lib/order-words";
import { laterOrder } from "../../lib/status-lines";
import { useCancelOrder, useLiveOrder } from "../../lib/use-order-tracking";
import { BillLines, BillTotal } from "../bill";
import { CancelOrder } from "../cancel-order";
import { OrderSteps } from "../order-steps";
import { ButtonLink } from "../ui/button";

/** An order the server placed, kept up to date from the live stream. Can be cancelled from here. */
export function OrderCard({ order: placed }: { order: Order }) {
  const cancel = useCancelOrder(placed.order_id);
  const order = laterOrder(useLiveOrder(placed), cancel.result);
  const left = useMinutesLeft(order);
  const cancelled = order.status === "CANCELLED";
  const headingId = `order-${order.order_id}`;

  return (
    <section aria-labelledby={headingId} className="rounded-2xl border border-line-strong p-5 flex max-w-[32rem] flex-col gap-5">
      <div>
        <h3 id={headingId} className="title-section">
          {cancelled ? "Order cancelled" : "Order placed"}
        </h3>
        <p className="text-muted">
          {order.restaurant.name}. {left === null ? `${statusText(order.status)}.` : `About ${left} min left.`}
        </p>
      </div>
      {!cancelled && <OrderSteps order={order} />}
      <BillLines lines={order.lines} />
      <BillTotal delivery={order.bill.delivery_fee} total={order.bill.total} />
      <div className="flex flex-wrap items-start gap-2">
        {!cancel.asking && (
          <ButtonLink variant="secondary" to={`/orders/${encodeURIComponent(order.order_id)}`}>
            Track order
          </ButtonLink>
        )}
        <CancelOrder order={order} cancel={cancel} />
      </div>
    </section>
  );
}
