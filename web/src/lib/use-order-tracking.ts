// Live order tracking for the chat: the latest OrderView of each order (from useLive),
// the status lines it produces, and the cancel flow. All of it is server data.

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";
import type { Order, Turn } from "./genie-types";
import {
  type StatusLineEntry,
  type StatusLog,
  hideAll,
  laterOrder,
  loadLog,
  markPlaced,
  recordOrder,
  saveLog,
} from "./status-lines";

/** The latest OrderView of each recent order, from the live stream. */
export const LiveOrders = createContext<ReadonlyMap<string, Order>>(new Map());

export function useLiveOrder(placed: Order): Order {
  return laterOrder(placed, useContext(LiveOrders).get(placed.order_id));
}

function storage(): Storage | null {
  try {
    return typeof sessionStorage === "undefined" ? null : sessionStorage;
  } catch {
    return null;
  }
}

function orderIds(turns: Turn[]): Set<string> {
  const ids = new Set<string>();
  for (const t of turns) for (const p of t.parts) if (p.type === "order") ids.add(p.order.order_id);
  return ids;
}

export interface StatusLines {
  lines: StatusLineEntry[];
  /** New chat: hide the lines shown so far (they still count as shown). */
  clear(): void;
}

/** Status lines for the orders in this chat, each shown once per status. */
export function useStatusLines(turns: Turn[], loading: boolean, orders: Order[]): StatusLines {
  const [log, setLog] = useState<StatusLog>(() => loadLog(storage()));
  const historyIds = useRef<Set<string> | null>(null);

  useEffect(() => {
    if (loading) return;
    const ids = orderIds(turns);
    if (historyIds.current === null) historyIds.current = ids;
    const fromHistory = historyIds.current;
    setLog((current) => {
      let next = current;
      // An order placed on this page: its steps after Placed all get lines.
      for (const id of ids) if (!fromHistory.has(id)) next = markPlaced(next, id);
      for (const order of orders) if (ids.has(order.order_id)) next = recordOrder(next, order, turns.length);
      if (next !== current) saveLog(storage(), next);
      return next;
    });
  }, [turns, loading, orders]);

  const clear = useCallback(() => {
    setLog((current) => {
      const next = hideAll(current);
      saveLog(storage(), next);
      return next;
    });
  }, []);

  return { lines: log.lines.filter((l) => !l.hidden), clear };
}

export interface CancelFlow {
  /** "Cancel this order?" is showing. */
  asking: boolean;
  busy: boolean;
  /** The server's word when it would not cancel. */
  note: string | null;
  /** The order as the cancel (or the refusal's re-read) left it. */
  result: Order | null;
  ask(): void;
  keep(): void;
  confirm(): Promise<void>;
}

export function useCancelOrder(orderId: string): CancelFlow {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [result, setResult] = useState<Order | null>(null);
  const inFlight = useRef(false);
  const path = `/api/v1/orders/${encodeURIComponent(orderId)}`;

  const confirm = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNote(null);
    try {
      setResult((await api<{ order: Order }>(`${path}/cancel`, { method: "POST", body: {} })).order);
    } catch (e) {
      setNote(e instanceof ApiError ? e.message : "Couldn't cancel the order. Try again.");
      // Show where the order really is now, rather than the stale card.
      try {
        setResult((await api<{ order: Order }>(path)).order);
      } catch {
        // The live stream will catch up.
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
      setAsking(false);
    }
  }, [path]);

  return {
    asking,
    busy,
    note,
    result,
    ask: () => {
      setNote(null);
      setAsking(true);
    },
    keep: () => setAsking(false),
    confirm,
  };
}
