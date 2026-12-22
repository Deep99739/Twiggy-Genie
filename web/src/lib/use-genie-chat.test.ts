import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import type { Part, Turn } from "./genie-types";
import { activePreview, applyEvent, chatBody, previewStatuses, resetConversation } from "./use-genie-chat";

function preview(id: string): Part {
  return { type: "preview", stage: "confirm", preview: { confirmation_id: id } as never };
}

function order(id: string): Part {
  return { type: "order", order: { order_id: id } as never };
}

function turn(key: string, ...parts: Part[]): Turn {
  return { key, user_text: key, parts };
}

const text = (t: string): Part => ({ type: "text", text: t });

describe("applyEvent", () => {
  it("never shows the speech event as a part", () => {
    const parts: Part[] = [{ type: "text", text: "Here you go." }];
    expect(applyEvent(parts, { type: "speech", text: "Say yes to place the order." })).toBe(parts);
  });

  it("keeps a preview's placement-time limit", () => {
    const preview = {
      type: "preview" as const,
      stage: "confirm_again" as const,
      preview: {} as never,
      limit: { reasons: ["above_profile_budget" as const], budget: 500 },
    };
    expect(applyEvent([], preview)).toEqual([preview]);
  });
});

describe("chatBody", () => {
  it("adds voice only for a spoken message", () => {
    expect(chatBody("hi", false)).toEqual({ message: "hi" });
    expect(chatBody("yes", true)).toEqual({ message: "yes", voice: true });
  });
});

describe("previewStatuses", () => {
  it("lets only the latest turn's last preview be confirmed", () => {
    const first = preview("cnf_1");
    const second = preview("cnf_2");
    const turns = [turn("a", first, text("Here it is.")), turn("b", second, text("Updated."))];
    const status = previewStatuses(turns);
    expect(status.get(second)).toBe("active");
    expect(status.get(first)).toBe("earlier");
    expect(activePreview(turns)).toBe(second);
  });

  it("makes a preview earlier as soon as a later turn starts, as the server's typed yes does", () => {
    const shown = preview("cnf_1");
    const turns = [turn("a", shown), turn("b", text("Actually, tell me about dessert."))];
    expect(previewStatuses(turns).get(shown)).toBe("earlier");
    expect(activePreview(turns)).toBeNull();
  });

  it("marks a preview with an order after it as ordered, never active", () => {
    const confirmed = preview("cnf_1");
    const byYes = preview("cnf_2");
    const turns = [turn("a", confirmed, order("ord_1")), turn("b", byYes), turn("c", order("ord_2"))];
    const status = previewStatuses(turns);
    expect(status.get(confirmed)).toBe("ordered");
    expect(status.get(byYes)).toBe("ordered");
    expect(activePreview(turns)).toBeNull();
  });

  it("keeps two previews in one turn apart: the last is active", () => {
    const old = preview("cnf_1");
    const again = { ...preview("cnf_1"), stage: "confirm_again" as const };
    const status = previewStatuses([turn("a", old, again)]);
    expect(status.get(old)).toBe("earlier");
    expect(status.get(again)).toBe("active");
  });
});

describe("resetConversation", () => {
  it("clears, then runs what follows the clear, and reports no error", async () => {
    const order: string[] = [];
    const error = await resetConversation(
      async () => void order.push("reset"),
      () => void order.push("cleared"),
    );
    expect(error).toBeNull();
    expect(order).toEqual(["reset", "cleared"]);
  });

  it("returns the server's message, or a plain one, and skips what follows", async () => {
    const after = vi.fn();
    const refused = async () => {
      throw new ApiError(429, "rate_limited", "Too many attempts.");
    };
    expect(await resetConversation(refused, after)).toBe("Too many attempts.");
    expect(
      await resetConversation(async () => {
        throw new Error("offline");
      }, after),
    ).toBe("Couldn't clear the chat.");
    expect(after).not.toHaveBeenCalled();
  });
});
