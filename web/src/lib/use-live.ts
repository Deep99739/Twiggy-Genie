// The caller's cart and recent orders, live, from GET /api/events (twiggy/api/events.py).
//
// The server sends `cart` with the whole CartView and `order` with an OrderView whenever
// one changes, and ends the stream every quarter of an hour. This reconnects after any end
// or failure, with a growing wait after failures. It closes the stream itself while nobody
// is looking (lib/live-attention.ts) and opens it again when they are, which sends it all
// afresh. Everything it holds is server data; a cart from a REST answer (the panel's own
// edits) is taken only if it is newer.

import { useCallback, useEffect, useRef, useState } from "react";
import { reportUnauthorized } from "./api";
import type { Bill, Order } from "./genie-types";
import { stillComing, watchAttention } from "./live-attention";
import { readSseMessages } from "./sse";
import type { CartLine } from "./types";

export interface CartView {
  cart_id: string | null;
  version: number;
  restaurant: { id: string; name: string; is_open: boolean } | null;
  lines: CartLine[];
  bill: Bill;
  eta_minutes: number | null;
  item_count: number;
}

export interface Live {
  cart: CartView | null;
  /** Orders placed in the last six hours, newest first. */
  orders: Order[];
  /** The stream is open now. False while it is paused, too: not a sign of trouble. */
  connected: boolean;
  /** Show a cart the server just returned (a REST edit), if it is newer than the one shown. */
  offerCart(cart: CartView): void;
}

const RECONNECT_MS = 500;
const MAX_BACKOFF_MS = 10_000;
/** A stream shorter than this, or with no events, did not really work. */
const HEALTHY_STREAM_MS = 2000;

/** The failure count and wait after a stream that opened (200) and then ended.
 *
 * The server always sends the cart first and runs for minutes, so a stream that ended
 * with nothing, or within two seconds, counts as a failure: a server whose check keeps
 * failing is then retried with a growing wait, not twice a second. */
export function afterStream(failures: number, stream: { events: number; ms: number }): { failures: number; wait: number } {
  if (stream.events > 0 && stream.ms >= HEALTHY_STREAM_MS) return { failures: 0, wait: RECONNECT_MS };
  return { failures: failures + 1, wait: backoff(failures + 1) };
}

/** The newer of two carts: the stream and a REST answer can arrive in either order. The
 * answer is taken as it is while the stream has sent nothing (it may not be able to
 * connect), or when the user had no cart yet (no id) and their first add created one. While
 * the stream is down, another cart's answer means the one shown was ordered or replaced. */
export function newerCart(current: CartView | null, offered: CartView, connected: boolean): CartView {
  if (current === null || current.cart_id === null) return offered;
  if (current.cart_id !== offered.cart_id) return connected ? current : offered;
  return offered.version > current.version ? offered : current;
}

/** Orders with one more update applied, newest first. */
export function withOrder(orders: Order[], order: Order): Order[] {
  const rest = orders.filter((o) => o.order_id !== order.order_id);
  return [...rest, order].sort((a, b) => b.placed_at.localeCompare(a.placed_at));
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((done) => {
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      done();
    });
  });
}

/** Opens the stream; use it once per page, through <LiveProvider> (lib/live.tsx). */
export function useLiveStream(): Live {
  const [cart, setCart] = useState<CartView | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [connected, setConnected] = useState(false);
  const cartRef = useRef<CartView | null>(null);
  const ordersRef = useRef(orders);
  ordersRef.current = orders;

  const showCart = useCallback((next: CartView | null) => {
    cartRef.current = next;
    setCart(next);
  }, []);

  useEffect(() => {
    async function listen(signal: AbortSignal): Promise<void> {
      let failures = 0;
      while (!signal.aborted) {
        let wait: number;
        let opened: number | null = null;
        let events = 0;
        try {
          const response = await fetch("/api/events", {
            headers: { Accept: "text/event-stream" },
            credentials: "same-origin",
            signal,
          });
          if (response.status === 401) {
            reportUnauthorized();
            return;
          }
          if (!response.ok) {
            const retry = Number(response.headers.get("retry-after"));
            failures += 1;
            wait = Number.isFinite(retry) && retry > 0 ? retry * 1000 : backoff(failures);
          } else {
            opened = performance.now();
            setConnected(true);
            for await (const message of readSseMessages(response)) {
              events += 1;
              const data: unknown = JSON.parse(message.data);
              if (message.event === "cart") showCart(data as CartView);
              else if (message.event === "order") setOrders((all) => withOrder(all, data as Order));
            }
            ({ failures, wait } = afterStream(failures, { events, ms: performance.now() - opened }));
          }
        } catch {
          if (signal.aborted) return;
          if (opened === null) {
            failures += 1;
            wait = backoff(failures);
          } else {
            // Dropped mid-stream: as quick to retry as a stream that ended there.
            ({ failures, wait } = afterStream(failures, { events, ms: performance.now() - opened }));
          }
        }
        // Paused meanwhile: another call may be connected by now.
        if (signal.aborted) return;
        setConnected(false);
        await sleep(wait, signal);
      }
    }

    let controller = new AbortController();
    void listen(controller.signal);
    const stopWatching = watchAttention({
      page: document,
      busy: () => ordersRef.current.some((order) => stillComing(order, Date.now())),
      onPause: () => {
        controller.abort();
        setConnected(false);
      },
      onResume: () => {
        controller = new AbortController();
        void listen(controller.signal);
      },
    });
    return () => {
      stopWatching();
      controller.abort();
    };
  }, [showCart]);

  const offerCart = useCallback(
    (offered: CartView) => {
      const next = newerCart(cartRef.current, offered, connected);
      if (next !== cartRef.current) showCart(next);
    },
    [showCart, connected],
  );

  return { cart, orders, connected, offerCart };
}

function backoff(failures: number): number {
  return Math.min(1000 * 2 ** (failures - 1), MAX_BACKOFF_MS);
}
