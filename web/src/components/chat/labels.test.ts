import { describe, expect, it } from "vitest";
import { toolLabel } from "./labels";

describe("toolLabel", () => {
  it("says what each known tool is doing while it runs", () => {
    expect(toolLabel("search_restaurants", {}, "running")).toBe("Searching restaurants near you…");
    expect(toolLabel("get_menu", {}, "running")).toBe("Reading the menu…");
    expect(toolLabel("add_to_cart", {}, "running")).toBe("Adding to your cart…");
    expect(toolLabel("update_cart_item", {}, "running")).toBe("Updating your cart…");
    expect(toolLabel("preview_order", {}, "running")).toBe("Pricing your order…");
    expect(toolLabel("view_cart", {}, "running")).toBe("Working…");
  });

  it("summarises each known tool's result from the server's data", () => {
    const restaurants = Array.from({ length: 6 }, (_, i) => ({ id: `R${i}` }));
    expect(toolLabel("search_restaurants", {}, "done", { ok: true, restaurants })).toBe("Found 6 restaurants");
    expect(toolLabel("search_restaurants", {}, "done", { ok: true, restaurants: [{}] })).toBe("Found 1 restaurant");

    const dishes = Array.from({ length: 25 }, (_, i) => ({ compatible: i < 18 }));
    expect(toolLabel("get_menu", {}, "done", { ok: true, dishes })).toBe("25 dishes, 18 fit your diet");

    const cart = { lines: [{ dish_id: "D0001", name: "Mysore Masala Dosa", quantity: 1 }] };
    expect(toolLabel("add_to_cart", { dish_id: "D0001" }, "done", { ok: true, cart })).toBe(
      "Added 1 × Mysore Masala Dosa",
    );
    expect(toolLabel("add_to_cart", { dish_id: "D0001", quantity: 2 }, "done", { ok: true, cart })).toBe(
      "Added 2 × Mysore Masala Dosa",
    );
    expect(toolLabel("update_cart_item", {}, "done", { ok: true })).toBe("Cart updated");
    expect(toolLabel("view_cart", {}, "done", { ok: true })).toBe("Checked your cart");
  });

  it("names a blocked dish's reason", () => {
    expect(
      toolLabel("add_to_cart", {}, "error", { ok: false, error: { code: "allergen_conflict", message: "Contains peanut" } }),
    ).toBe("Blocked: contains peanut");
    // The real refusal: the reason is in details, the message is written for an agent.
    expect(
      toolLabel("add_to_cart", { dish_id: "D0010" }, "error", {
        ok: false,
        error: {
          code: "allergen_conflict",
          message: "Lemon Rice cannot be added: Contains peanut, which you are allergic to.",
          details: { blocked_reasons: [{ code: "allergen_conflict", detail: "Contains peanut, which you are allergic to." }] },
        },
      }),
    ).toBe("Blocked: contains peanut");
  });

  it("quotes the preview's total", () => {
    expect(toolLabel("preview_order", {}, "done", { ok: true, order_preview: { bill: { total: 343 } } })).toBe(
      "Order ready to confirm: ₹343",
    );
    expect(toolLabel("preview_order", {}, "done", { ok: true, order_preview: { bill: { total: 2058 } } })).toBe(
      "Order ready to confirm: ₹2,058",
    );
  });

  it("never throws on a result missing the fields it reads", () => {
    expect(toolLabel("search_restaurants", {}, "done", { ok: true })).toBe("Found 0 restaurants");
    expect(toolLabel("add_to_cart", {}, "done", { ok: true })).toBe("Added to your cart");
    expect(toolLabel("preview_order", {}, "done", { ok: true })).toBe("Order ready to confirm");
    expect(toolLabel("get_menu", {}, "error", { ok: false })).toBe("Couldn't finish that step");
  });

  it("says what reorder did, naming what was left out", () => {
    expect(toolLabel("reorder", {}, "running")).toBe("Rebuilding a past order…");
    const cart = { item_count: 3, lines: [{}, {}] };
    expect(toolLabel("reorder", { order_id: "ord_1" }, "done", { ok: true, cart, messages: [] })).toBe(
      "Cart rebuilt: 3 items",
    );
    const skipped = [{ code: "allergen_conflict", severity: "info", content: "x" }];
    expect(
      toolLabel("reorder", {}, "done", { ok: true, cart: { item_count: 1 }, messages: skipped }),
    ).toBe("Cart rebuilt: 1 item, 1 left out");
  });

  it("names the order's status after a track_order call", () => {
    expect(toolLabel("track_order", {}, "running")).toBe("Checking your order…");
    expect(toolLabel("track_order", {}, "done", { ok: true, order: { status: "PREPARING" } })).toBe(
      "Checked your order: Preparing",
    );
    expect(toolLabel("track_order", {}, "done", { ok: true, order: { status: "OUT_FOR_DELIVERY" } })).toBe(
      "Checked your order: Out for delivery",
    );
    expect(toolLabel("track_order", {}, "done", { ok: true, order: { status: "CANCELLED" } })).toBe(
      "Checked your order: Cancelled",
    );
    expect(toolLabel("track_order", {}, "done", { ok: true })).toBe("Checked your order");
    expect(toolLabel("track_order", {}, "done", { ok: true, order: { status: "<b>odd</b>" } })).toBe(
      "Checked your order",
    );
  });
});

describe("toolLabel on a trimmed result", () => {
  // GET /api/chat cuts tool results older than five turns to {ok, code}.
  it("says what was done, never a count it cannot know", () => {
    expect(toolLabel("search_restaurants", {}, "done", { ok: true, code: null })).toBe("Searched restaurants");
    expect(toolLabel("get_menu", {}, "done", { ok: true, code: null })).toBe("Read the menu");
    expect(toolLabel("add_to_cart", { dish_id: "D0001" }, "done", { ok: true, code: null })).toBe(
      "Added to your cart",
    );
    expect(toolLabel("preview_order", {}, "done", { ok: true, code: null })).toBe("Order ready to confirm");
    expect(toolLabel("view_cart", {}, "done", { ok: true, code: null })).toBe("Checked your cart");
  });

  it("still says a policy refusal was a block", () => {
    expect(toolLabel("add_to_cart", {}, "error", { ok: false, code: "allergen_conflict" })).toBe("Blocked");
    expect(toolLabel("add_to_cart", {}, "error", { ok: false, code: "not_found" })).toBe(
      "Couldn't finish that step",
    );
  });
});
