// The requests the cart panel, Settings and the Orders page make, moved out of their
// components: each one's path, method and body, and what it hands back.

import { afterEach, describe, expect, it, vi } from "vitest";
import { setLineQuantity } from "./cart-edit";
import { setMemoryEnabled } from "./memory";
import { ORDERS_SHOWN, loadOrders } from "./orders";
import { saveSpendLimit, spendLimitSaved } from "./safety";

function stubFetch(body: unknown, status = 200) {
  const fetchMock = vi.fn(
    async () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function sent(fetchMock: ReturnType<typeof stubFetch>) {
  const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
  return { path, method: init.method, body: init.body === undefined ? undefined : JSON.parse(String(init.body)) };
}

afterEach(() => vi.unstubAllGlobals());

describe("cart edits", () => {
  it("PATCHes one line's quantity and returns the server's cart", async () => {
    const cart = { lines: [], bill: { total: 0 } };
    const fetchMock = stubFetch({ ok: true, cart, messages: [] });
    expect(await setLineQuantity("ln/1", 0)).toEqual(cart);
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/cart/items/ln%2F1", method: "PATCH", body: { quantity: 0 } });
  });

  it("rejects with the server's message when it refuses", async () => {
    stubFetch({ ok: false, error: { code: "allergen_conflict", message: "Contains peanut." } }, 409);
    await expect(setLineQuantity("ln_1", 2)).rejects.toThrow("Contains peanut.");
  });
});

describe("memory", () => {
  it("turns memory on or off and returns the saved profile", async () => {
    const fetchMock = stubFetch({ ok: true, profile: { memory_enabled: false }, messages: [] });
    expect(await setMemoryEnabled(false)).toEqual({ memory_enabled: false });
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/profile", method: "PATCH", body: { memory_enabled: false } });
  });
});

describe("spend limit", () => {
  it("saves the limit (null clears it) and returns the saved profile", async () => {
    const fetchMock = stubFetch({ ok: true, profile: { agent_spend_limit: null }, messages: [] });
    expect(await saveSpendLimit(null)).toEqual({ agent_spend_limit: null });
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/profile", method: "PATCH", body: { agent_spend_limit: null } });
  });

  it("says what was saved", () => {
    expect(spendLimitSaved(null)).toBe("Limit removed.");
    expect(spendLimitSaved(800)).toBe("Limit saved.");
  });
});

describe("orders", () => {
  it("loads the most recent orders the API gives in one page", async () => {
    const fetchMock = stubFetch({ ok: true, orders: [{ order_id: "ord_1" }], usual: null, messages: [] });
    expect(await loadOrders()).toEqual([{ order_id: "ord_1" }]);
    expect(ORDERS_SHOWN).toBe(20);
    expect(sent(fetchMock)).toEqual({ path: "/api/v1/orders?limit=20", method: "GET", body: undefined });
  });
});
