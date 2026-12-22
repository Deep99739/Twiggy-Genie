import { describe, expect, it } from "vitest";
import { type CartView, afterStream, newerCart } from "./use-live";

describe("afterStream", () => {
  it("reconnects quickly after a healthy stream and clears the failures", () => {
    expect(afterStream(3, { events: 4, ms: 280_000 })).toEqual({ failures: 0, wait: 500 });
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
