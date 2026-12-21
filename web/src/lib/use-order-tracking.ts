// Live order tracking for the chat: the latest OrderView of each order (from useLive),
// the status lines it produces, and the cancel flow. All of it is server data.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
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
  sessionStore,
  visibleLines,
} from "./status-lines";

/** The latest OrderView of each recent order, from the live stream. */
export const LiveOrders = createContext<ReadonlyMap<string, Order>>(new Map());

export function useLiveOrder(placed: Order): Order {
  return laterOrder(placed, useContext(LiveOrders).get(placed.order_id));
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

/** Status lines for the orders in this chat, each shown once per status, for this user only. */
export function useStatusLines(userId: string, turns: Turn[], loading: boolean, orders: Order[]): StatusLines {
  const [state, setState] = useState<{ userId: string; log: StatusLog }>(() => ({
    userId,
    log: loadLog(sessionStore(), userId),
  }));
  const historyIds = useRef<Set<string> | null>(null);
  // Another account in this tab: start from that account's own record.
  const log = state.userId === userId ? state.log : loadLog(sessionStore(), userId);
  const ids = useMemo(() => orderIds(turns), [turns]);

  useEffect(() => {
    if (loading || !userId) return;
    if (historyIds.current === null) historyIds.current = ids;
    const fromHistory = historyIds.current;
    setState((current) => {
      let next = current.userId === userId ? current.log : loadLog(sessionStore(), userId);
      const before = next;
      // An order placed on this page: its steps after Placed all get lines.
      for (const id of ids) if (!fromHistory.has(id)) next = markPlaced(next, id);
      for (const order of orders) if (ids.has(order.order_id)) next = recordOrder(next, order, turns.length);
      if (next !== before) saveLog(sessionStore(), userId, next);
      return next === current.log && current.userId === userId ? current : { userId, log: next };
    });
  }, [userId, ids, turns.length, loading, orders]);

  const clear = useCallback(() => {
    setState((current) => {
      const next = hideAll(current.log);
      saveLog(sessionStore(), current.userId, next);
      return { userId: current.userId, log: next };
    });
  }, []);

  return { lines: userId ? visibleLines(log, ids) : [], clear };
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
