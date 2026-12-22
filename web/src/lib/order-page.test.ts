import { describe, expect, it } from "vitest";
import { minutesLeft, orderHeading, stepTimes } from "./order-page";

describe("orderHeading", () => {
  it("says where the order is", () => {
    expect(orderHeading("PLACED")).toBe("Your order is placed");
    expect(orderHeading("PREPARING")).toBe("Your order is being prepared");
    expect(orderHeading("CANCELLED")).toBe("Your order was cancelled");
  });
});

describe("stepTimes", () => {
  it("gives times only for steps already reached", () => {
    const times = stepTimes([
      { status: "PLACED", at: "2026-12-22T10:00:00+00:00", reached: true },
      { status: "ACCEPTED", at: "2026-12-22T10:01:00+00:00", reached: false },
      { status: "PREPARING", at: "not a date", reached: true },
    ]);
    expect([...times.keys()]).toEqual(["PLACED"]);
    expect(times.get("PLACED")).toMatch(/\d{1,2}:\d{2}/);
    expect(stepTimes(undefined).size).toBe(0);
  });
});

describe("minutesLeft", () => {
  const now = Date.parse("2026-12-22T10:00:00Z");
  const order = (status: "PREPARING" | "DELIVERED" | "CANCELLED", estimated_delivery_at: string) => ({ status, estimated_delivery_at });

  it("counts up to the next minute and never below one", () => {
    expect(minutesLeft(order("PREPARING", "2026-12-22T10:12:30Z"), now)).toBe(13);
    expect(minutesLeft(order("PREPARING", "2026-12-22T09:59:00Z"), now)).toBe(1);
  });

  it("is null when the order is over or the time is unreadable", () => {
    expect(minutesLeft(order("DELIVERED", "2026-12-22T10:12:30Z"), now)).toBeNull();
    expect(minutesLeft(order("CANCELLED", "2026-12-22T10:12:30Z"), now)).toBeNull();
    expect(minutesLeft(order("PREPARING", "soon"), now)).toBeNull();
  });
});
