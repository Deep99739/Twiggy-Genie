import { describe, expect, it } from "vitest";
import type { Part } from "./genie-types";
import { applyEvent, chatBody } from "./use-genie-chat";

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
