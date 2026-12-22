// How an order's status and contents read in a row.

import type { CartLine, OrderStatus } from "./types";

const STATUS_TEXT: Record<OrderStatus, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Being prepared",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

export function statusText(status: OrderStatus): string {
  return STATUS_TEXT[status];
}

/** Still being made or brought. */
export function isUnderway(status: OrderStatus): boolean {
  return status !== "DELIVERED" && status !== "CANCELLED";
}

type Line = Pick<CartLine, "name" | "quantity">;

/** "Idli Sambar" or "2 × Idli Sambar". */
export function lineText({ name, quantity }: Line): string {
  return quantity === 1 ? name : `${quantity} × ${name}`;
}

/** What was ordered, in one line: the first two dishes, then how many more. */
export function orderTitle(lines: readonly Line[]): string {
  const shown = lines.slice(0, 2).map(lineText);
  const more = lines.length - shown.length;
  return more > 0 ? `${shown.join(", ")} and ${more} more` : shown.join(", ");
}
