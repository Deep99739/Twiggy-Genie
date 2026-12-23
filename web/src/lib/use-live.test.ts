import { describe, expect, it } from "vitest";
import type { Order } from "./genie-types";
import { type CartView, afterStream, newerCart, streamReader } from "./use-live";

describe("afterStream", () => {
  it("reconnects quickly after a healthy stream and clears the failures", () => {
    expect(afterStream(3, { events: 4, ms: 900_000 })).toEqual({ failures: 0, wait: 500 });
  });

  it("counts a stream that sent nothing as a failure", () => {
    expect(afterStream(0, { events: 0, ms: 60_000 })).toEqual({ failures: 1, wait: 1000 });
  });

  it("counts a stream that ended within two seconds as a failure, backing off further", () => {
    expect(afterStream(1, { events: 1, ms: 300 })).toEqual({ failures: 2, wait: 2000 });
    expect(afterStream(2, { events: 2, ms: 1999 })).toEqual({ failures: 3, wait: 4000 });
  });

  it("never waits longer than ten seconds", () => {
    expect(afterStream(20, { events: 0, ms: 10 }).wait).toBe(10_000);
  });
});

describe("newerCart", () => {
  const cart = (cart_id: string | null, version: number): CartView => ({
    cart_id,
    version,
    restaurant: null,
    lines: [],
    bill: { subtotal: 0, delivery_fee: 0, total: 0 },
    eta_minutes: null,
    item_count: 0,
  });

  it("takes only a newer version of the same cart", () => {
    const shown = cart("c1", 4);
    expect(newerCart(shown, cart("c1", 5), true)?.version).toBe(5);
    expect(newerCart(shown, cart("c1", 3), true)).toBe(shown);
    expect(newerCart(shown, cart("c2", 9), true)).toBe(shown);
  });

  it("takes another cart's answer only while the stream is down, as after an order", () => {
    const ordered = cart("c1", 4);
    expect(newerCart(ordered, cart("c2", 1), false)?.cart_id).toBe("c2");
    expect(newerCart(ordered, cart("c2", 1), true)).toBe(ordered);
    expect(newerCart(ordered, cart("c1", 3), false)).toBe(ordered);
  });

  it("shows a returned cart when the stream has not sent one", () => {
    expect(newerCart(null, cart("c1", 1), true)?.cart_id).toBe("c1");
  });

  it("takes the first cart a new user's add creates", () => {
    expect(newerCart(cart(null, 0), cart("c1", 1), true)?.cart_id).toBe("c1");
  });
});

describe("streamReader", () => {
  const event = (name: string, data: unknown) => ({ event: name, data: JSON.stringify(data) });
  const order = (order_id: string, status: string, placed_at: string) => event("order", { order_id, status, placed_at });

  /** What the page holds, across streams. */
  function page() {
    const held = { carts: [] as (string | null)[], orders: [] as string[] };
    return {
      held,
      cart: (cart: CartView) => void held.carts.push(cart.cart_id),
      orders: (orders: Order[]) => {
        held.orders = orders.map((o) => `${o.order_id} ${o.status}`);
      },
    };
  }

  it("shows the cart and orders of the user the page was loaded for", () => {
    const shown = page();
    const take = streamReader("usr_a", shown);
    expect(take(event("user", { user_id: "usr_a" }))).toBe(true);
    expect(take(event("cart", { cart_id: "c1" }))).toBe(true);
    take(order("o1", "PLACED", "2026-12-22T10:00:00Z"));
    take(order("o2", "PLACED", "2026-12-22T11:00:00Z"));
    take(order("o1", "ACCEPTED", "2026-12-22T10:00:00Z"));
    expect(shown.held).toEqual({ carts: ["c1"], orders: ["o2 PLACED", "o1 ACCEPTED"] });
  });

  it("refuses another user's stream before anything of theirs is shown", () => {
    const shown = page();
    const take = streamReader("usr_a", shown);
    expect(take(event("user", { user_id: "usr_b" }))).toBe(false);
    take(event("cart", { cart_id: "theirs" }));
    take(order("theirs", "PLACED", "2026-12-22T10:00:00Z"));
    expect(shown.held).toEqual({ carts: [], orders: [] });
  });

  it("shows nothing from a stream that has not said whose it is", () => {
    const shown = page();
    const take = streamReader("usr_a", shown);
    take(event("cart", { cart_id: "c1" }));
    take(order("o1", "PLACED", "2026-12-22T10:00:00Z"));
    expect(shown.held).toEqual({ carts: [], orders: [] });
  });

  it("replaces the orders an earlier stream left", () => {
    const shown = page();
    const first = streamReader("usr_a", shown);
    first(event("user", { user_id: "usr_a" }));
    first(order("old", "PREPARING", "2026-12-22T03:00:00Z"));
    expect(shown.held.orders).toEqual(["old PREPARING"]);
    const second = streamReader("usr_a", shown);
    second(event("user", { user_id: "usr_a" }));
    expect(shown.held.orders).toEqual([]);
    second(order("new", "PLACED", "2026-12-22T10:00:00Z"));
    expect(shown.held.orders).toEqual(["new PLACED"]);
  });
});
