import { describe, expect, it } from "vitest";
import type { Order } from "./genie-types";
import {
  EMPTY_LOG,
  MAX_ORDERS,
  type StatusLog,
  capLog,
  clearLog,
  hideAll,
  loadLog,
  markPlaced,
  newStatuses,
  recordOrder,
  saveLog,
  statusLine,
  visibleLines,
} from "./status-lines";
import type { OrderStatus } from "./types";

function order(status: OrderStatus, id = "ORD1"): Order {
  return {
    order_id: id,
    status,
    restaurant: { id: "R1", name: "Udupi Grand" },
    lines: [],
    bill: { subtotal: 100, delivery_fee: 30, total: 130 },
    deliver_to: { label: "Home", line: "12 MG Road", city: "Bengaluru" },
    placed_at: "2026-12-22T10:00:00+00:00",
    eta_minutes: 30,
    estimated_delivery_at: "2026-12-22T10:30:00+00:00",
    cancellable: status === "PLACED" || status === "ACCEPTED" || status === "PREPARING",
  };
}

class MemoryStorage {
  data = new Map<string, string>();
  getItem(key: string) {
    return this.data.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.data.set(key, value);
  }
  removeItem(key: string) {
    this.data.delete(key);
  }
}

describe("statusLine", () => {
  it("names the restaurant when it accepts", () => {
    expect(statusLine(order("ACCEPTED"))).toBe("Udupi Grand accepted your order");
  });
  it("says the food is being prepared", () => {
    expect(statusLine(order("PREPARING"))).toBe("Your food is being prepared");
  });
  it("says the order is out for delivery", () => {
    expect(statusLine(order("OUT_FOR_DELIVERY"))).toBe("Your order is out for delivery");
  });
  it("says delivered", () => {
    expect(statusLine(order("DELIVERED"))).toBe("Delivered. Enjoy!");
  });
  it("says cancelled", () => {
    expect(statusLine(order("CANCELLED"))).toBe("Order cancelled");
  });
  it("has no line for a just-placed order", () => {
    expect(statusLine(order("PLACED"))).toBeNull();
  });
});

describe("newStatuses", () => {
  it("shows only the current status of an order seen for the first time", () => {
    expect(newStatuses(order("PREPARING"), [])).toEqual(["PREPARING"]);
  });
  it("fills in steps the stream skipped since the last one seen", () => {
    expect(newStatuses(order("OUT_FOR_DELIVERY"), ["PLACED"])).toEqual(["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"]);
  });
  it("adds nothing for a status already seen", () => {
    expect(newStatuses(order("ACCEPTED"), ["PLACED", "ACCEPTED"])).toEqual([]);
  });
  it("adds only the cancellation for a cancelled order", () => {
    expect(newStatuses(order("CANCELLED"), ["PLACED", "ACCEPTED"])).toEqual(["CANCELLED"]);
    expect(newStatuses(order("CANCELLED"), ["CANCELLED"])).toEqual([]);
  });
});

describe("recordOrder", () => {
  it("adds each status line once, however often the same order arrives", () => {
    let log: StatusLog = markPlaced(EMPTY_LOG, "ORD1");
    log = recordOrder(log, order("ACCEPTED"), 1);
    const again = recordOrder(log, order("ACCEPTED"), 1);
    expect(again).toBe(log);
    log = recordOrder(log, order("DELIVERED"), 2);
    expect(log.lines.map((l) => l.text)).toEqual([
      "Udupi Grand accepted your order",
      "Your food is being prepared",
      "Your order is out for delivery",
      "Delivered. Enjoy!",
    ]);
    expect(log.lines.map((l) => l.after)).toEqual([1, 2, 2, 2]);
  });

  it("records a placed order as seen without a line", () => {
    const log = recordOrder(EMPTY_LOG, order("PLACED"), 0);
    expect(log.lines).toEqual([]);
    expect(log.seen.ORD1).toEqual(["PLACED"]);
  });

  it("keeps the record across a reload through storage", () => {
    const storage = new MemoryStorage();
    const log = recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("PREPARING"), 1);
    saveLog(storage, "U1", log);
    const restored = loadLog(storage, "U1");
    expect(restored).toEqual(log);
    expect(recordOrder(restored, order("PREPARING"), 1)).toBe(restored);
  });

  it("reads a missing or broken record as empty", () => {
    const storage = new MemoryStorage();
    expect(loadLog(storage, "U1")).toEqual(EMPTY_LOG);
    storage.setItem("twiggy.status-lines:U1", "{not json");
    expect(loadLog(storage, "U1")).toEqual(EMPTY_LOG);
    expect(loadLog(null, "U1")).toEqual(EMPTY_LOG);
  });

  it("hides the shown lines on a new chat but still remembers them", () => {
    const log = hideAll(recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("ACCEPTED"), 1));
    expect(log.lines.every((l) => l.hidden)).toBe(true);
    expect(recordOrder(log, order("ACCEPTED"), 0)).toBe(log);
  });
});

describe("per-user storage", () => {
  it("keeps each user's record under their own key", () => {
    const storage = new MemoryStorage();
    const log = recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("ACCEPTED"), 1);
    saveLog(storage, "A", log);
    expect(storage.data.has("twiggy.status-lines:A")).toBe(true);
    expect(loadLog(storage, "B")).toEqual(EMPTY_LOG);
  });

  it("forgets a user's record on logout", () => {
    const storage = new MemoryStorage();
    saveLog(storage, "A", recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("ACCEPTED"), 1));
    clearLog(storage, "A");
    expect(loadLog(storage, "A")).toEqual(EMPTY_LOG);
  });

  it("shows only lines for orders in the current chat", () => {
    let log = recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("ACCEPTED"), 1);
    log = recordOrder(markPlaced(log, "ORD2"), order("ACCEPTED", "ORD2"), 1);
    expect(visibleLines(log, new Set(["ORD2"])).map((l) => l.order_id)).toEqual(["ORD2"]);
    expect(visibleLines(hideAll(log), new Set(["ORD1", "ORD2"]))).toEqual([]);
  });
});

describe("malformed storage", () => {
  const cases = [
    '{"lines":[null]}',
    '{"seen":{"X":"str"}}',
    '{"seen":null,"lines":"x"}',
    '{"seen":{"X":["NOPE", 3]},"lines":[{"order_id":"X","status":"BOGUS","text":"t","after":0}]}',
    '{"lines":[{"order_id":"X","status":"ACCEPTED","text":5,"after":"a"}]}',
    "[]",
    "null",
  ];
  for (const raw of cases) {
    it(`reads ${raw} without throwing and drops the bad entries`, () => {
      const storage = new MemoryStorage();
      storage.setItem("twiggy.status-lines:U1", raw);
      const log = loadLog(storage, "U1");
      for (const line of log.lines) {
        expect(typeof line.order_id).toBe("string");
        expect(typeof line.text).toBe("string");
        expect(typeof line.after).toBe("number");
      }
      for (const statuses of Object.values(log.seen)) expect(Array.isArray(statuses)).toBe(true);
      // And the log still works.
      expect(() => recordOrder(log, order("ACCEPTED", "X"), 0)).not.toThrow();
      expect(() => visibleLines(log, new Set(["X"]))).not.toThrow();
    });
  }

  it("keeps the good entries next to bad ones", () => {
    const storage = new MemoryStorage();
    storage.setItem(
      "twiggy.status-lines:U1",
      JSON.stringify({
        seen: { ORD1: ["PLACED", "ACCEPTED", "bad"], ORD2: "x" },
        lines: [null, { order_id: "ORD1", status: "ACCEPTED", text: "ok", after: 1 }],
      }),
    );
    expect(loadLog(storage, "U1")).toEqual({
      seen: { ORD1: ["PLACED", "ACCEPTED"] },
      lines: [{ order_id: "ORD1", status: "ACCEPTED", text: "ok", after: 1 }],
    });
  });
});

describe("capLog", () => {
  it("keeps only the most recent orders and their lines", () => {
    let log: StatusLog = EMPTY_LOG;
    for (let i = 0; i < MAX_ORDERS + 10; i++) {
      const id = `ORD${i}`;
      log = recordOrder(markPlaced(log, id), order("ACCEPTED", id), 0);
    }
    const capped = capLog(log);
    expect(Object.keys(capped.seen)).toHaveLength(MAX_ORDERS);
    expect(capped.seen.ORD0).toBeUndefined();
    expect(capped.seen[`ORD${MAX_ORDERS + 9}`]).toBeDefined();
    expect(capped.lines.every((l) => capped.seen[l.order_id])).toBe(true);
    expect(capped.lines).toHaveLength(MAX_ORDERS);
  });

  it("is the same object when under the cap", () => {
    const log = recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("ACCEPTED"), 1);
    expect(capLog(log)).toBe(log);
  });

  it("is applied when saving", () => {
    const storage = new MemoryStorage();
    let log: StatusLog = EMPTY_LOG;
    for (let i = 0; i < MAX_ORDERS + 5; i++) log = markPlaced(log, `ORD${i}`);
    saveLog(storage, "U1", log);
    expect(Object.keys(loadLog(storage, "U1").seen)).toHaveLength(MAX_ORDERS);
  });
});
