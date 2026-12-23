// How an order's status and contents read in a row.

import type { ApprovedBy } from "./genie-types";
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

const APPROVED_TEXT: Record<ApprovedBy, string> = {
  web: "You placed this on Twiggy.",
  genie: "You said yes to Genie.",
  form: "You confirmed this in your assistant.",
  site: "You approved this on Twiggy.",
  assistant: "Your assistant told us you said yes.",
};

/** How your yes to an order reached Twiggy, or null when that was not kept. */
export function approvedText(by: ApprovedBy | null | undefined): string | null {
  return by ? (APPROVED_TEXT[by] ?? null) : null;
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
