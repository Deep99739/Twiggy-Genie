// Status lines: one short chat line per order status, built from the server's OrderView
// (the live stream), never from anything the model wrote.
//
// They are display only and never written to the stored conversation. Which (order,
// status) pairs were already shown is kept in sessionStorage, so a reconnect (the stream
// sends every recent order again) or a reload never shows a line twice. That record only
// decides what to display; nothing that matters for safety reads it. It is kept per user
// (`twiggy.status-lines:<user_id>`) and cleared at logout, and only lines for orders in the
// chat being shown are ever rendered.

import type { Order } from "./genie-types";
import type { OrderStatus } from "./types";

/** The five steps of a delivery, in order. */
export const STEPS: { status: OrderStatus; label: string }[] = [
  { status: "PLACED", label: "Placed" },
  { status: "ACCEPTED", label: "Accepted" },
  { status: "PREPARING", label: "Preparing" },
  { status: "OUT_FOR_DELIVERY", label: "Out for delivery" },
  { status: "DELIVERED", label: "Delivered" },
];

const ORDER_OF: Record<OrderStatus, number> = {
  PLACED: 0,
  ACCEPTED: 1,
  PREPARING: 2,
  OUT_FOR_DELIVERY: 3,
  DELIVERED: 4,
  CANCELLED: 5,
};

/** How far along an order is; CANCELLED counts as the end. */
export function progress(status: OrderStatus): number {
  return ORDER_OF[status];
}

/** The further along of two views of the same order (the stream and a REST answer race). */
export function laterOrder(a: Order, b: Order | null | undefined): Order {
  return b && progress(b.status) > progress(a.status) ? b : a;
}

export function statusLine(order: Pick<Order, "status" | "restaurant">): string | null {
  switch (order.status) {
    case "ACCEPTED":
      return `${order.restaurant.name} accepted your order`;
    case "PREPARING":
      return "Your food is being prepared";
    case "OUT_FOR_DELIVERY":
      return "Your order is out for delivery";
    case "DELIVERED":
      return "Delivered. Enjoy!";
    case "CANCELLED":
      return "Order cancelled";
    default:
      return null;
  }
}

/** The statuses to record for an order, given the ones already seen for it.
 *
 * An order seen for the first time shows only where it is now. After that, steps the
 * stream skipped (a reconnect, a slow tick) are filled in, since a delivery passes
 * through every step in order. */
export function newStatuses(order: Order, seen: OrderStatus[]): OrderStatus[] {
  const now = order.status;
  if (seen.includes(now)) return [];
  if (now === "CANCELLED") return ["CANCELLED"];
  if (seen.length === 0) return [now];
  if (seen.includes("CANCELLED")) return [];
  const last = Math.max(...seen.map(progress));
  return STEPS.map((s) => s.status).filter((s) => progress(s) > last && progress(s) <= progress(now));
}

export interface StatusLineEntry {
  order_id: string;
  status: OrderStatus;
  text: string;
  /** How many turns the chat had when the line was shown: it sits after them. */
  after: number;
  /** Cleared by New chat; still counts as shown. */
  hidden?: boolean;
}

export interface StatusLog {
  seen: Record<string, OrderStatus[]>;
  lines: StatusLineEntry[];
}

export const EMPTY_LOG: StatusLog = { seen: {}, lines: [] };

/** The log with one more view of an order applied; the same object if nothing changed. */
export function recordOrder(log: StatusLog, order: Order, after: number): StatusLog {
  const seen = log.seen[order.order_id] ?? [];
  const added = newStatuses(order, seen);
  if (added.length === 0) return log;
  const lines = added.flatMap((status) => {
    const text = statusLine({ status, restaurant: order.restaurant });
    return text ? [{ order_id: order.order_id, status, text, after }] : [];
  });
  return { seen: { ...log.seen, [order.order_id]: [...seen, ...added] }, lines: [...log.lines, ...lines] };
}

/** An order placed on this page: every step after Placed gets its line. */
export function markPlaced(log: StatusLog, orderId: string): StatusLog {
  if (log.seen[orderId]) return log;
  return { ...log, seen: { ...log.seen, [orderId]: ["PLACED"] } };
}

export function hideAll(log: StatusLog): StatusLog {
  return { ...log, lines: log.lines.map((l) => ({ ...l, hidden: true })) };
}

/** Orders remembered per user; older ones are dropped (they have long left the live window). */
export const MAX_ORDERS = 50;

/** The log holding only the most recently recorded orders. */
export function capLog(log: StatusLog): StatusLog {
  const ids = Object.keys(log.seen);
  if (ids.length <= MAX_ORDERS) return log;
  const keep = new Set(ids.slice(-MAX_ORDERS));
  const seen: Record<string, OrderStatus[]> = {};
  for (const id of keep) seen[id] = log.seen[id] ?? [];
  return { seen, lines: log.lines.filter((l) => keep.has(l.order_id)) };
}

/** The lines to show: not cleared by New chat, and for an order in this chat. */
export function visibleLines(log: StatusLog, chatOrders: ReadonlySet<string>): StatusLineEntry[] {
  return log.lines.filter((l) => !l.hidden && chatOrders.has(l.order_id));
}

const KEY = "twiggy.status-lines";
const keyFor = (userId: string) => `${KEY}:${userId}`;

type KeyValueStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function isStatus(value: unknown): value is OrderStatus {
  return typeof value === "string" && Object.hasOwn(ORDER_OF, value);
}

function validLine(value: unknown): StatusLineEntry | null {
  if (typeof value !== "object" || value === null) return null;
  const { order_id, status, text, after, hidden } = value as Record<string, unknown>;
  if (typeof order_id !== "string" || !isStatus(status) || typeof text !== "string") return null;
  if (typeof after !== "number" || !Number.isFinite(after)) return null;
  return hidden === true ? { order_id, status, text, after, hidden } : { order_id, status, text, after };
}

/** Whatever was stored, as a well-formed log: bad entries are dropped, never thrown on. */
function parseLog(raw: string): StatusLog {
  const parsed: unknown = JSON.parse(raw);
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return EMPTY_LOG;
  const { seen: rawSeen, lines: rawLines } = parsed as Record<string, unknown>;
  const seen: Record<string, OrderStatus[]> = {};
  if (typeof rawSeen === "object" && rawSeen !== null && !Array.isArray(rawSeen)) {
    for (const [id, statuses] of Object.entries(rawSeen)) {
      if (!Array.isArray(statuses)) continue;
      const valid = statuses.filter(isStatus);
      if (valid.length > 0) seen[id] = valid;
    }
  }
  const lines = Array.isArray(rawLines)
    ? rawLines.map(validLine).filter((l): l is StatusLineEntry => l !== null)
    : [];
  return { seen, lines };
}

export function loadLog(storage: Pick<KeyValueStorage, "getItem"> | null, userId: string): StatusLog {
  try {
    const raw = storage?.getItem(keyFor(userId));
    return raw ? parseLog(raw) : EMPTY_LOG;
  } catch {
    return EMPTY_LOG;
  }
}

export function saveLog(storage: Pick<KeyValueStorage, "setItem"> | null, userId: string, log: StatusLog): void {
  try {
    storage?.setItem(keyFor(userId), JSON.stringify(capLog(log)));
  } catch {
    // Storage full or blocked: lines may show again after a reload, nothing worse.
  }
}

/** Forget a user's record (logout, or the session ended). */
export function clearLog(storage: Pick<KeyValueStorage, "removeItem"> | null, userId: string): void {
  try {
    storage?.removeItem(keyFor(userId));
  } catch {
    // Blocked storage holds nothing to clear.
  }
}

/** The tab's sessionStorage, or null where there is none (tests, blocked storage). */
export function sessionStore(): Storage | null {
  try {
    return typeof sessionStorage === "undefined" ? null : sessionStorage;
  } catch {
    return null;
  }
}
