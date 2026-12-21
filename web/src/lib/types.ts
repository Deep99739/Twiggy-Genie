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
}

export interface MintedToken {
  id: string;
  token: string;
  label: string;
  created_at: string;
}
