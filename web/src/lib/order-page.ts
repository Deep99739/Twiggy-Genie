// One order's page: GET /orders/{id}, kept current by the live stream and by a cancel.

import { useCallback, useContext, useEffect, useState } from "react";
import { ApiError, api, errorMessage } from "./api";
import type { Order, TimelineEntry } from "./genie-types";
import { laterOrder } from "./status-lines";
import type { OrderStatus } from "./types";
import { type CancelFlow, LiveOrders, useCancelOrder } from "./use-order-tracking";

const HEADINGS: Record<OrderStatus, string> = {
  PLACED: "Your order is placed",
  ACCEPTED: "Your order was accepted",
  PREPARING: "Your order is being prepared",
  OUT_FOR_DELIVERY: "Your order is on its way",
  DELIVERED: "Your order was delivered",
  CANCELLED: "Your order was cancelled",
};

export function orderHeading(status: OrderStatus): string {
  return HEADINGS[status];
}

const CLOCK = new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit" });

/** When each step was reached. The server also sends expected times for later steps; those
 * are left out, so a time shown is always one that happened. */
export function stepTimes(timeline: readonly TimelineEntry[] | undefined): ReadonlyMap<OrderStatus, string> {
  const times = new Map<OrderStatus, string>();
  for (const { status, at, reached } of timeline ?? []) {
    const date = new Date(at);
    if (reached && !Number.isNaN(date.getTime())) times.set(status, CLOCK.format(date));
  }
  return times;
}

/** Minutes until an order arrives; null once it has, or when it was cancelled. */
export function minutesLeft(order: Pick<Order, "status" | "estimated_delivery_at">, now: number): number | null {
  if (order.status === "DELIVERED" || order.status === "CANCELLED") return null;
  const at = Date.parse(order.estimated_delivery_at);
  return Number.isNaN(at) ? null : Math.max(1, Math.ceil((at - now) / 60_000));
}

/** `minutesLeft`, counted down while the page is open. */
export function useMinutesLeft(order: Order): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 10_000);
    return () => clearInterval(timer);
  }, []);
  return minutesLeft(order, now);
}

export interface OrderPage {
  order: Order | null;
  missing: boolean;
  error: string | null;
  reload(): void;
  cancel: CancelFlow;
}

export function useOrderPage(orderId: string): OrderPage {
  const [loaded, setLoaded] = useState<Order | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancel = useCancelOrder(orderId);
  const live = useContext(LiveOrders).get(orderId);

  const load = useCallback(async () => {
    setError(null);
    try {
      setLoaded((await api<{ order: Order }>(`/api/v1/orders/${encodeURIComponent(orderId)}`)).order);
    } catch (e) {
      if (e instanceof ApiError && e.code === "not_found") setMissing(true);
      else setError(errorMessage(e, "Couldn't load this order."));
    }
  }, [orderId]);

  useEffect(() => {
    void load();
  }, [load]);

  const order = loaded && laterOrder(laterOrder(loaded, live), cancel.result);
  return { order, missing, error, reload: load, cancel };
}
