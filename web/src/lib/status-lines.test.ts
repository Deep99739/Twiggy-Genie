import { describe, expect, it } from "vitest";
import type { Order } from "./genie-types";
import {
  EMPTY_LOG,
  type StatusLog,
  hideAll,
  loadLog,
  markPlaced,
  newStatuses,
  recordOrder,
  saveLog,
  statusLine,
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
    saveLog(storage, log);
    const restored = loadLog(storage);
    expect(restored).toEqual(log);
    expect(recordOrder(restored, order("PREPARING"), 1)).toBe(restored);
  });

  it("reads a missing or broken record as empty", () => {
    const storage = new MemoryStorage();
    expect(loadLog(storage)).toEqual(EMPTY_LOG);
    storage.setItem("twiggy.status-lines", "{not json");
    expect(loadLog(storage)).toEqual(EMPTY_LOG);
    expect(loadLog(null)).toEqual(EMPTY_LOG);
  });

  it("hides the shown lines on a new chat but still remembers them", () => {
    const log = hideAll(recordOrder(markPlaced(EMPTY_LOG, "ORD1"), order("ACCEPTED"), 1));
    expect(log.lines.every((l) => l.hidden)).toBe(true);
    expect(recordOrder(log, order("ACCEPTED"), 0)).toBe(log);
  });
});
