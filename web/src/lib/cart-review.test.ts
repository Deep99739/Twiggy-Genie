import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { reviewFailure } from "./cart-review";

describe("reviewFailure", () => {
  it("speaks to the person, not to an assistant", () => {
    const limit = new ApiError(409, "over_spend_limit", "Tell the user; only they can raise it");
    expect(reviewFailure(limit)).toBe("This total is above your agent spend limit. You can change the limit in Settings.");
    const agentWords = new ApiError(409, "something_new", "call preview_order again");
    expect(reviewFailure(agentWords)).toBe("Couldn't review this order. Try again.");
  });

  it("keeps the server's words when they are for the reader", () => {
    expect(reviewFailure(new ApiError(409, "restaurant_closed", "Chaat Hub 1 is closed now and cannot take orders."))).toBe(
      "Chaat Hub 1 is closed now and cannot take orders.",
    );
    expect(reviewFailure(new ApiError(0, "network_error", "Can't reach Twiggy."))).toBe("Can't reach Twiggy.");
    expect(reviewFailure(new Error("boom"))).toBe("Couldn't review this order. Try again.");
  });
});
