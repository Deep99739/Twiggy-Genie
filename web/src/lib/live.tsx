import { createContext, type ReactNode, useContext, useMemo } from "react";
import { type Live, useLiveStream } from "./use-live";
import { LiveOrders } from "./use-order-tracking";

const LiveContext = createContext<Live | null>(null);

/** One live stream for every signed-in page, so moving between them keeps the cart and
 * orders on screen instead of reconnecting. */
export function LiveProvider({ children }: { children: ReactNode }) {
  const live = useLiveStream();
  const orders = useMemo(() => new Map(live.orders.map((o) => [o.order_id, o])), [live.orders]);
  return (
    <LiveContext value={live}>
      <LiveOrders value={orders}>{children}</LiveOrders>
    </LiveContext>
  );
}

export function useLive(): Live {
  const live = useContext(LiveContext);
  if (!live) throw new Error("useLive needs a <LiveProvider> above it");
  return live;
}
