// The Genie chat's wire types (twiggy/genie/stream.py) and the tool results the chat
// renders (twiggy/mcp/tools.py). Everything here is server data: the cards render it,
// never text the model wrote.

import type { CartLine, Message, OrderStatus } from "./types";

export interface ToolError {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

/** A tool's result: `{ok, error?, messages, ...fields}`. */
export interface Envelope {
  ok: boolean;
  error?: ToolError | null;
  [field: string]: unknown;
}

export interface Bill {
  subtotal: number;
  delivery_fee: number;
  total: number;
}

export interface Dish {
  id: string;
  restaurant_id: string;
  /** On a dish listed apart from its restaurant (similar_in_city, suggestions). */
  restaurant_name?: string;
  name: string;
  veg_type: string;
  spice_level: number;
  allergens: string[];
  price: number;
  rating: number;
  eta_minutes: number;
  compatible: boolean;
  blocked_reasons: { code: string; detail: string }[];
}

export interface RestaurantHit {
  id: string;
  name: string;
  cuisine: string;
  rating: number;
  is_open: boolean;
  distance_km: number;
  eta_minutes: number;
  matching_dishes: Dish[];
}

export interface Address {
  label: string;
  line: string;
  city: string;
}

export interface OrderPreview {
  restaurant: { id: string; name: string };
  lines: CartLine[];
  bill: Bill;
  deliver_to: Address;
  eta_minutes: number;
}

export type AckReason = "above_2000" | "above_profile_budget";

/** The `preview` event's data: preview_order's result with its real confirmation id. */
export interface PreviewData {
  confirmation_id: string;
  expires_at: string;
  order_preview: OrderPreview;
  requires_acknowledgment: boolean;
  acknowledgment_reasons: AckReason[];
  /** The server's notes on this preview (a group line outside your profile, say). */
  messages?: Message[];
}

export type PreviewStage = "confirm" | "confirm_again";

/** On a `confirm_again` preview from a typed or spoken yes: the limit the server named
 * when it refused to place the order (the reasons at placement, and the budget then). */
export interface PreviewLimit {
  reasons: AckReason[];
  budget: number | null;
}

export interface TimelineEntry {
  status: OrderStatus;
  at: string;
  reached: boolean;
}

export interface Order {
  order_id: string;
  status: OrderStatus;
  restaurant: { id: string; name: string };
  lines: CartLine[];
  bill: Bill;
  deliver_to: Address;
  placed_at: string;
  eta_minutes: number;
  estimated_delivery_at: string;
  cancellable: boolean;
  timeline?: TimelineEntry[];
  /** How your yes reached Twiggy; null or missing on orders from before it was kept. */
  approved_by?: ApprovedBy | null;
}

export type ApprovedBy = "web" | "genie" | "form" | "site" | "assistant";

export type GenieEvent =
  | { type: "text"; delta: string }
  /** The reply broke off: drop the text since the last other event. A new one follows. */
  | { type: "retract" }
  | { type: "tool_start"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_end"; id: string; name: string; ok: boolean; result: Envelope; ms: number }
  | { type: "clarify"; question: string; chips: string[] }
  | { type: "preview"; stage: PreviewStage; preview: PreviewData; limit?: PreviewLimit }
  | { type: "order"; order: Order }
  | { type: "notice"; code: string; content: string }
  | { type: "usage"; [field: string]: unknown }
  | { type: "error"; message: string }
  /** Only with `voice: true`, just before `done`: what to read aloud. Never stored. */
  | { type: "speech"; text: string }
  | { type: "done" };

/** A stored part: the events folded (text deltas merged, `done` and `speech` dropped). */
export type Part =
  | { type: "text"; text: string }
  | Exclude<GenieEvent, { type: "text" } | { type: "retract" } | { type: "done" } | { type: "speech" }>;

export interface Turn {
  /** Client-side key; stored turns have no id on the wire. */
  key: string;
  user_text: string;
  parts: Part[];
  /** The server is still working on it, and this page is not reading its stream. */
  running?: boolean;
}
