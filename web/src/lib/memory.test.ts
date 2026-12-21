import { describe, expect, it } from "vitest";
import { timesOrdered, usualBasket } from "./memory";

describe("memory text", () => {
  it("lists the usual's lines with quantities", () => {
    const usual = {
      order_id: "ord_1",
      restaurant_id: "R001",
      restaurant_name: "Chaat Hub 1",
      lines: [
        { dish_id: "D0001", name: "Mysore Masala Dosa", quantity: 1 },
        { dish_id: "D0005", name: "Idli Sambar", quantity: 2 },
      ],
      times_ordered: 3,
      last_ordered_at: "2026-12-21T10:00:00+00:00",
      total_now: 915,
    };
    expect(usualBasket(usual)).toBe("1 × Mysore Masala Dosa, 2 × Idli Sambar");
  });

  it("says how often", () => {
    expect(timesOrdered(2)).toBe("ordered twice");
    expect(timesOrdered(5)).toBe("ordered 5 times");
  });
});
