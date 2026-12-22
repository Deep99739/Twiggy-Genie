import { describe, expect, it } from "vitest";
import { buyerWarnings } from "./buyer-warnings";

const message = (code: string, severity: string, content: string) => ({ code, severity, content });

describe("buyerWarnings", () => {
  it("keeps what the buyer must read, in the server's words", () => {
    const far = "Sweet Corner 85 is in Pune, 730 km away. Delivery would take about 900 minutes.";
    expect(
      buyerWarnings([
        message("far_restaurant", "requires_buyer_review", far),
        message("restaurant_closed", "recoverable", "Chaat Hub 1 is closed now and cannot take orders."),
        message("info", "info", "x"),
      ]),
    ).toEqual([far]);
  });

  it("rewords the group warning that is written for an assistant", () => {
    const own = "Your allergens sesame are not tracked in the menu data and cannot be checked.";
    const guest = "A group member's allergens include names the menu data does not track; the lines' untrusted_content lists them.";
    const shown = buyerWarnings([
      message("allergen_untracked", "requires_buyer_review", own),
      message("allergen_untracked", "requires_buyer_review", guest),
    ]);
    expect(shown[0]).toBe(own);
    expect(shown[1]).toMatch(/^Someone in the group has an allergy that menus don't list/);
    expect(shown.join()).not.toContain("untrusted_content");
  });

  it("takes anything", () => {
    expect(buyerWarnings(undefined)).toEqual([]);
    expect(buyerWarnings([null, 3, {}])).toEqual([]);
  });
});
