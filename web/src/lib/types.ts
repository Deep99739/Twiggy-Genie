// Response shapes from the Python API (twiggy/api/auth.py, twiggy/api/v1.py,
// twiggy/core/types.py). Only the fields the web app reads.

export type City = "Bengaluru" | "Chennai" | "Delhi" | "Hyderabad" | "Mumbai" | "Pune";
export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";
export type Allergen = "peanut" | "tree_nut" | "dairy" | "gluten" | "egg" | "soy" | "shellfish";
export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export interface Me {
  user_id: string;
  email: string;
  name: string;
  onboarded: boolean;
}

export interface Message {
  code: string;
  severity: string;
  content: string;
  path?: string | null;
}

export interface Address {
  address_id: string;
  label: string;
  line: string;
  city: string;
}

export interface Profile {
  diet: Diet | null;
  allergens: Allergen[];
  allergens_untracked: string[];
  budget: number | null;
  city: City | null;
  default_address: Address | null;
  memory_enabled: boolean;
  /** Per-order ceiling on what an agent may preview, in rupees; null is no limit. */
  agent_spend_limit: number | null;
  /** An outside assistant's order waits for the user's yes at /approve/<id>. */
  approve_on_site: boolean;
}

export interface ProfileEnvelope {
  ok: true;
  profile: Profile;
  messages: Message[];
}

export interface AddressEnvelope {
  ok: true;
  address: Address;
  messages: Message[];
}

export interface CartLine {
  line_id: string;
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string;
  spice_level: number;
  allergens: string[];
  /** Server-set: a line a locked group order put there. Who it is for is in untrusted_content. */
  for_group_member?: boolean;
  /** A guest's own words (their name): data, shown only as plain text. */
  untrusted_content?: GuestLineContent | null;
}

export interface GuestLineContent {
  added_for?: string | null;
  allergens_untracked?: string[];
  note?: string;
}

export interface OrderSummary {
  order_id: string;
  status: OrderStatus;
  restaurant: { id: string; name: string };
  lines: CartLine[];
  total: number;
  placed_at: string;
}

/** The basket the user has ordered at least twice (twiggy/core/memory.py). */
export interface Usual {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  lines: { dish_id: string; name: string; quantity: number }[];
  times_ordered: number;
  last_ordered_at: string;
  total_now: number;
}

export interface OrdersEnvelope {
  ok: true;
  orders: OrderSummary[];
  /** Absent when there is no usual or memory is off. */
  usual?: Usual | null;
  messages: Message[];
}

export interface TokenInfo {
  id: string;
  label: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  can_order: boolean;
}

export interface MintedToken {
  id: string;
  token: string;
  label: string;
  created_at: string;
  can_order: boolean;
}

/** One of GET /api/v1/suggestions' picks for right now (twiggy/core/suggest.py). */
export interface Suggestion {
  headline: string;
  reason: string;
  dishes: unknown[];
}

export interface SuggestionsEnvelope {
  ok: true;
  context: { meal_slot: string; weather: string | null };
  suggestions: Suggestion[];
  messages: Message[];
}

/** GET /api/v1/safety (twiggy/core/safety.py). `removed_text` comes only to a session. */
export interface FlaggedRestaurant {
  id: string;
  name: string;
  city: string;
  reasons: string[];
  removed_text?: string[];
}

export interface BlockedAttempt {
  at: string;
  tool: string;
  code: string;
  detail: string;
}

export interface SafetyTotals {
  blocked_by_code: Record<string, number>;
}

export interface SafetyEnvelope {
  ok: true;
  flagged_restaurants: FlaggedRestaurant[];
  blocked: BlockedAttempt[];
  totals: SafetyTotals;
  messages: Message[];
}
