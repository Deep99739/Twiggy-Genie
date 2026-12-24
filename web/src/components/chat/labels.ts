// One line of plain words per tool call, from the call's input and the server's result.

import type { Envelope } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";
import { isTrimmed } from "../../lib/results";
import { STEPS } from "../../lib/status-lines";

export type TraceState = "running" | "done" | "error";

const RUNNING: Record<string, string> = {
  search_restaurants: "Searching restaurants near you…",
  get_menu: "Reading the menu…",
  add_to_cart: "Adding to your cart…",
  update_cart_item: "Updating your cart…",
  preview_order: "Pricing your order…",
  place_order: "Placing your order…",
  reorder: "Rebuilding a past order…",
  track_order: "Checking your order…",
};

// What a tool did, for a result cut to {ok, code} (an old turn): nothing to count or name.
const DONE: Record<string, string> = {
  search_restaurants: "Searched restaurants",
  get_menu: "Read the menu",
  add_to_cart: "Added to your cart",
  update_cart_item: "Cart updated",
  preview_order: "Order ready to confirm",
  place_order: "Order placed",
  reorder: "Cart rebuilt",
  track_order: "Checked your order",
  get_suggestions: "Picked some ideas",
  clear_cart: "Cart emptied",
  view_cart: "Checked your cart",
  get_profile: "Checked your food rules",
  list_orders: "Looked at your past orders",
  start_group_order: "Group order started",
  get_group_order: "Checked the group order",
  lock_group_order: "Group order closed",
};

const STATUS_WORDS = new Map<string, string>([...STEPS.map((s) => [s.status, s.label] as const), ["CANCELLED", "Cancelled"]]);

/** What stopped a step, in a few words; the reply says what comes of it. */
const REFUSED: Record<string, string> = {
  not_as_asked: "Left out a dish that isn't what you asked for",
  same_search: "Looked at the same dishes again",
  cart_restaurant_conflict: "Your cart has another restaurant's dishes",
  cart_kept: "Your cart was kept as it is",
  over_request_budget: "Over the limit you gave",
  restaurant_closed: "That restaurant is closed",
  out_of_delivery_area: "That restaurant is in another city",
};

const POLICY_REFUSALS = new Set(["allergen_conflict", "diet_conflict"]);

function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** "Contains peanut, which you are allergic to." → "contains peanut". */
function firstClause(text: string): string {
  const clause = text.split(/[,.;]/)[0]?.trim() ?? "";
  return clause.charAt(0).toLowerCase() + clause.slice(1);
}

function blockedLabel(result: Envelope | undefined): string | null {
  if (isTrimmed(result)) return POLICY_REFUSALS.has(String(result?.code)) ? "Blocked" : null;
  const error = result?.error;
  if (!error || !POLICY_REFUSALS.has(error.code)) return null;
  const reasons = list(record(error.details).blocked_reasons);
  const detail = record(reasons[0]).detail;
  const source = typeof detail === "string" ? detail : error.message;
  const clause = firstClause(source);
  return clause ? `Blocked: ${clause}` : "Blocked";
}

function doneLabel(name: string, input: Record<string, unknown>, result: Envelope | undefined): string {
  const r = record(result);
  switch (name) {
    case "search_restaurants":
      return `Found ${plural(list(r.restaurants).length, "restaurant", "restaurants")}`;
    case "get_menu": {
      const dishes = list(r.dishes);
      const fit = dishes.filter((d) => record(d).compatible === true).length;
      return `${plural(dishes.length, "dish", "dishes")}, ${fit} fit your diet`;
    }
    case "add_to_cart": {
      const line = list(record(r.cart).lines)
        .map(record)
        .find((l) => l.dish_id === input.dish_id);
      const quantity = typeof input.quantity === "number" ? input.quantity : 1;
      return line && typeof line.name === "string" ? `Added ${quantity} × ${line.name}` : "Added to your cart";
    }
    case "update_cart_item":
      return "Cart updated";
    case "preview_order": {
      const total = record(record(r.order_preview).bill).total;
      return typeof total === "number" ? `Order ready to confirm: ${formatRupees(total)}` : "Order ready to confirm";
    }
    case "place_order":
      return "Order placed";
    case "reorder": {
      const count = record(r.cart).item_count;
      const items = typeof count === "number" ? plural(count, "item", "items") : "done";
      const left = list(r.messages).filter((m) => POLICY_REFUSALS.has(String(record(m).code))).length;
      return left > 0 ? `Cart rebuilt: ${items}, ${left} left out` : `Cart rebuilt: ${items}`;
    }
    case "track_order": {
      const status = record(r.order).status;
      const words = typeof status === "string" ? STATUS_WORDS.get(status) : undefined;
      return words ? `Checked your order: ${words}` : "Checked your order";
    }
    default:
      return DONE[name] ?? "Done";
  }
}

export function toolLabel(name: string, input: object, state: TraceState, result?: Envelope): string {
  if (state === "running") return RUNNING[name] ?? "Working…";
  if (state === "error" && result?.error?.code === "stopped") return "Stopped";
  if (state === "error") {
    const code = String(result?.error?.code ?? result?.code);
    return blockedLabel(result) ?? REFUSED[code] ?? "Couldn't finish that step";
  }
  if (isTrimmed(result)) return DONE[name] ?? "Done";
  return doneLabel(name, record(input), result);
}
