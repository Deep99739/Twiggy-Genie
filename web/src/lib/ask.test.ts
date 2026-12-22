import { describe, expect, it } from "vitest";
import { MAX_ASK_CHARS, saveAsk, takeAsk } from "./ask";

function memory() {
  const kept = new Map<string, string>();
  return {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
    removeItem: (k: string) => void kept.delete(k),
  };
}

describe("a request typed before signing in", () => {
  it("is handed over once", () => {
    const store = memory();
    saveAsk(store, "  something spicy  ");
    expect(takeAsk(store)).toBe("something spicy");
    expect(takeAsk(store)).toBeNull();
  });

  it("ignores blanks and keeps to the chat's limit", () => {
    const store = memory();
    saveAsk(store, "   ");
    expect(takeAsk(store)).toBeNull();
    saveAsk(store, "x".repeat(MAX_ASK_CHARS + 50));
    expect(takeAsk(store)).toHaveLength(MAX_ASK_CHARS);
  });

  it("does nothing when the browser has no storage", () => {
    saveAsk(null, "dosa");
    expect(takeAsk(null)).toBeNull();
  });
});
