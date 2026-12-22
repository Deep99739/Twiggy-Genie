// Group orders (twiggy/core/groups.py, twiggy/api/groups.py): the shapes, the REST calls,
// and the small rules the screens show. Guest-typed text (names) arrives only under
// `untrusted_content`; it is shown as plain text and never as markup or a link.

import { api } from "./api";
import type { Dish, Envelope } from "./genie-types";
import type { CartLine, Diet, Message } from "./types";

export const GROUP_POLL_MS = 3000;
/** What "Lock and review" sends to Genie. */
export const LOCK_AND_REVIEW = "lock the group order and show me the total";
export const OUTSIDE_PROFILE = "group_line_outside_your_profile";

export type GroupStatus = "open" | "locked" | "ordered" | "cancelled";

export interface GroupItem {
  dish_id: string;
  name: string;
  quantity: number;
  line_total: number;
}

export interface GroupMember {
  /** The guest's name as they typed it: data, never markup. */
  untrusted_content: { name: string; note?: string };
  /** In a guest's own view, their row. */
  is_you: boolean;
  items: GroupItem[];
  subtotal: number;
}

export interface GroupView {
  code: string;
  share_url: string;
  restaurant: { id: string; name: string };
  status: GroupStatus;
  open_for_guests: boolean;
  closes_at: string;
  per_person_cap: number | null;
  members: GroupMember[];
  total: number;
}

export interface GroupEnvelope {
  ok: true;
  group: GroupView;
  messages: Message[];
}

export interface GuestMenu {
  ok: true;
  restaurant: { id: string; name: string };
  dishes: Dish[];
  messages: Message[];
}

export interface JoinForm {
  name: string;
  diet: Diet;
  allergens: string[];
}

const path = (code: string) => `/api/groups/${encodeURIComponent(code)}`;

// --- the guest (no Twiggy account; an HttpOnly cookie the server sets on join) -------------

export const guestApi = {
  view: (code: string) => api<GroupEnvelope>(path(code), { guest: true }),
  menu: (code: string) => api<GuestMenu>(`${path(code)}/menu`, { guest: true }),
  join: (code: string, form: JoinForm) =>
    api<GroupEnvelope>(`${path(code)}/join`, { method: "POST", body: form, guest: true }),
  setItem: (code: string, dishId: string, quantity: number) =>
    api<GroupEnvelope>(`${path(code)}/items`, {
      method: "POST",
      body: { dish_id: dishId, quantity },
      guest: true,
    }),
};

// --- the host ----------------------------------------------------------------------------------

export const hostApi = {
  current: () => api<GroupEnvelope>("/api/groups/current"),
};

// --- rules the screens show ----------------------------------------------------------------

/** Who a cart line is for: the guest's name for a group line, null for the owner's own. */
export function lineFor(line: CartLine): string | null {
  if (!line.for_group_member) return null;
  const name = line.untrusted_content?.added_for;
  return typeof name === "string" && name ? name : "a group member";
}

export interface PersonShare {
  /** The guest's name; null for the cart owner's own lines. */
  who: string | null;
  subtotal: number;
}

/** Each person's share of the items, in the order they first appear; empty when no line is
 * a group member's (there is nothing to split). */
export function splitByPerson(lines: CartLine[]): PersonShare[] {
  if (!lines.some((l) => l.for_group_member)) return [];
  const shares = new Map<string | null, number>();
  for (const l of lines) {
    const who = lineFor(l);
    shares.set(who, (shares.get(who) ?? 0) + l.line_total);
  }
  return [...shares].map(([who, subtotal]) => ({ who, subtotal }));
}

export function you(group: GroupView): GroupMember | null {
  return group.members.find((m) => m.is_you) ?? null;
}

/** How much more the guest can add under the per-person cap; null without a cap or a guest. */
export function capRemaining(group: GroupView): number | null {
  const me = you(group);
  if (group.per_person_cap === null || me === null) return null;
  return Math.max(0, group.per_person_cap - me.subtotal);
}

export function quantityOf(group: GroupView, dishId: string): number {
  return you(group)?.items.find((i) => i.dish_id === dishId)?.quantity ?? 0;
}

const CLOSED: Record<Exclude<GroupStatus, "open">, string> = {
  locked: "Locked by the host",
  ordered: "Ordered",
  cancelled: "Cancelled",
};

/** The deadline in words, at `now` (ms since the epoch). */
export function timeLeft(group: GroupView, now: number): string {
  if (group.status !== "open") return CLOSED[group.status];
  const ms = Date.parse(group.closes_at) - now;
  if (!group.open_for_guests || !(ms > 0)) return "Closed to new dishes";
  const minutes = Math.floor(ms / 60_000);
  return minutes < 1 ? "Closes in under a minute" : `Closes in ${minutes} min`;
}

/** A dish's allergens in words for a menu row: " · contains tree nut, dairy", or "". */
export function allergenText(allergens: readonly string[]): string {
  return allergens.length > 0 ? ` · contains ${allergens.join(", ").replaceAll("_", " ")}` : "";
}

/** The group in a start_group_order or get_group_order result, if it has one. */
export function groupFromResult(result: Envelope): GroupView | null {
  const group = result.ok ? result.group : null;
  return typeof group === "object" && group !== null && "code" in group ? (group as GroupView) : null;
}

/** The server's warnings about group lines that do not fit the host's own profile. */
export function outsideProfileWarnings(messages: unknown): Message[] {
  if (!Array.isArray(messages)) return [];
  return (messages as Message[]).filter((m) => m?.code === OUTSIDE_PROFILE);
}
