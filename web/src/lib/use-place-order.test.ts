import { describe, expect, it } from "vitest";
import type { PreviewData } from "./genie-types";
import { ackStart, limitText } from "./use-place-order";

const PREVIEW = {
  confirmation_id: "c1",
  expires_at: "2026-12-22T10:10:00+00:00",
  order_preview: { bill: { subtotal: 2400, delivery_fee: 40, total: 2440 } },
  requires_acknowledgment: true,
  acknowledgment_reasons: ["above_2000"],
} as unknown as PreviewData;

describe("ackStart", () => {
  it("uses the server's placement-time reasons and budget when the preview carries a limit", () => {
    expect(ackStart(PREVIEW, { reasons: ["above_2000", "above_profile_budget"], budget: 500 })).toEqual({
      reasons: ["above_2000", "above_profile_budget"],
      budget: 500,
    });
  });

  it("falls back to the card's own reasons without one", () => {
    expect(ackStart(PREVIEW, undefined)).toEqual({ reasons: ["above_2000"], budget: null });
    expect(ackStart(PREVIEW, { reasons: "nope" as never, budget: "x" as never })).toEqual({
      reasons: ["above_2000"],
      budget: null,
    });
  });

  it("names the lower limit from those reasons", () => {
    const start = ackStart(PREVIEW, { reasons: ["above_2000", "above_profile_budget"], budget: 500 });
    expect(limitText(start.reasons, start.budget)).toBe("your ₹500 budget");
    expect(limitText(ackStart(PREVIEW, undefined).reasons, null)).toBe("₹2,000");
  });
});
