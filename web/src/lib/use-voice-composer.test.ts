import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createHeardQueue, isSendKey } from "./use-voice-composer";

describe("createHeardQueue", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("sends what was heard after the delay", () => {
    const sent: string[] = [];
    const queue = createHeardQueue(1000, (text) => sent.push(text));
    queue.hear("one mysore masala dosa");
    expect(queue.pending()).toBe(true);
    vi.advanceTimersByTime(999);
    expect(sent).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(sent).toEqual(["one mysore masala dosa"]);
    expect(queue.pending()).toBe(false);
  });

  it("sends nothing when cancelled in the window (the user typed, or clicked the mic again)", () => {
    const sent: string[] = [];
    const queue = createHeardQueue(1000, (text) => sent.push(text));
    queue.hear("yes");
    vi.advanceTimersByTime(500);
    queue.cancel();
    expect(queue.pending()).toBe(false);
    vi.advanceTimersByTime(5000);
    expect(sent).toEqual([]);
  });

  it("sends only the latest words when more are heard in the window", () => {
    const sent: string[] = [];
    const queue = createHeardQueue(1000, (text) => sent.push(text));
    queue.hear("one");
    vi.advanceTimersByTime(600);
    queue.hear("two dosas");
    vi.advanceTimersByTime(1000);
    expect(sent).toEqual(["two dosas"]);
  });

  it("cancel with nothing pending does nothing", () => {
    const queue = createHeardQueue(1000, () => undefined);
    expect(() => queue.cancel()).not.toThrow();
    expect(queue.pending()).toBe(false);
  });
});

describe("isSendKey", () => {
  it("sends on Enter, not on Shift+Enter or while composing", () => {
    expect(isSendKey({ key: "Enter", shiftKey: false, isComposing: false })).toBe(true);
    expect(isSendKey({ key: "Enter", shiftKey: true, isComposing: false })).toBe(false);
    expect(isSendKey({ key: "Enter", shiftKey: false, isComposing: true })).toBe(false);
    expect(isSendKey({ key: "a", shiftKey: false, isComposing: false })).toBe(false);
  });
});
