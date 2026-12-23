import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HIDDEN_GRACE_MS, IDLE_MS, pollWhileAttended, stillComing, watchAttention } from "./live-attention";

class FakePage extends EventTarget {
  visibilityState: DocumentVisibilityState = "visible";

  show(state: DocumentVisibilityState): void {
    this.visibilityState = state;
    this.dispatchEvent(new Event("visibilitychange"));
  }
}

describe("watchAttention", () => {
  let page: FakePage;
  let calls: string[];
  let busy: boolean;
  let stop: () => void;

  function watch(): void {
    stop = watchAttention({
      page,
      busy: () => busy,
      onPause: () => calls.push("pause"),
      onResume: () => calls.push("resume"),
    });
  }

  beforeEach(() => {
    vi.useFakeTimers();
    page = new FakePage();
    calls = [];
    busy = false;
  });
  afterEach(() => {
    stop();
    vi.useRealTimers();
  });

  it("pauses a hidden page after a short grace and resumes as soon as it is seen", () => {
    watch();
    page.show("hidden");
    vi.advanceTimersByTime(HIDDEN_GRACE_MS - 1);
    expect(calls).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(calls).toEqual(["pause"]);
    page.show("visible");
    expect(calls).toEqual(["pause", "resume"]);
  });

  it("ignores a quick flip to another tab", () => {
    watch();
    page.show("hidden");
    vi.advanceTimersByTime(HIDDEN_GRACE_MS - 1);
    page.show("visible");
    vi.advanceTimersByTime(HIDDEN_GRACE_MS * 2);
    expect(calls).toEqual([]);
  });

  it("starts over when a frozen page comes back before its timer ran", () => {
    watch();
    page.show("hidden");
    vi.setSystemTime(Date.now() + 60_000); // time passed, but no timer did
    page.show("visible");
    expect(calls).toEqual(["pause", "resume"]);
  });

  it("pauses a page opened in the background, order or not", () => {
    page.visibilityState = "hidden";
    busy = true;
    watch();
    vi.advanceTimersByTime(HIDDEN_GRACE_MS);
    expect(calls).toEqual(["pause"]);
  });

  it("pauses after ten minutes without input and resumes on the next one", () => {
    watch();
    vi.advanceTimersByTime(IDLE_MS - 1000);
    page.dispatchEvent(new Event("pointermove"));
    vi.advanceTimersByTime(IDLE_MS - 1);
    expect(calls).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(calls).toEqual(["pause"]);
    vi.advanceTimersByTime(IDLE_MS * 3);
    expect(calls).toEqual(["pause"]);
    page.dispatchEvent(new Event("keydown"));
    page.dispatchEvent(new Event("keydown"));
    expect(calls).toEqual(["pause", "resume"]);
    vi.advanceTimersByTime(IDLE_MS);
    expect(calls).toEqual(["pause", "resume", "pause"]);
  });

  it.each(["pointerdown", "pointermove", "keydown", "touchstart", "wheel", "scroll"])("counts %s as input", (type) => {
    watch();
    vi.advanceTimersByTime(IDLE_MS);
    page.dispatchEvent(new Event(type));
    expect(calls).toEqual(["pause", "resume"]);
  });

  it("stays open while an order is in progress, then pauses soon after", () => {
    busy = true;
    watch();
    vi.advanceTimersByTime(IDLE_MS * 2);
    expect(calls).toEqual([]);
    busy = false;
    vi.advanceTimersByTime(60_000);
    expect(calls).toEqual(["pause"]);
  });

  it("does not resume a hidden page on input", () => {
    watch();
    page.show("hidden");
    vi.advanceTimersByTime(HIDDEN_GRACE_MS);
    page.dispatchEvent(new Event("scroll"));
    expect(calls).toEqual(["pause"]);
  });

  it("counts coming back as input", () => {
    watch();
    vi.advanceTimersByTime(IDLE_MS - 1000);
    page.show("hidden");
    vi.advanceTimersByTime(1000);
    page.show("visible");
    vi.advanceTimersByTime(IDLE_MS - 1);
    expect(calls).toEqual([]);
  });

  it("does nothing once stopped", () => {
    watch();
    stop();
    page.show("hidden");
    vi.advanceTimersByTime(IDLE_MS * 2);
    page.show("visible");
    page.dispatchEvent(new Event("keydown"));
    expect(calls).toEqual([]);
  });
});

describe("stillComing", () => {
  const now = Date.parse("2026-12-22T10:00:00Z");
  const order = (status: "PREPARING" | "DELIVERED" | "CANCELLED", at = "2026-12-22T10:30:00+00:00") => ({
    status,
    estimated_delivery_at: at,
  });

  it("is an order underway whose delivery time is ahead", () => {
    expect(stillComing(order("PREPARING"), now)).toBe(true);
    expect(stillComing(order("DELIVERED"), now)).toBe(false);
    expect(stillComing(order("CANCELLED"), now)).toBe(false);
  });

  it("is not one the page stopped hearing about long ago", () => {
    expect(stillComing(order("PREPARING", "2026-12-22T03:00:00+00:00"), now)).toBe(false);
  });
});

describe("pollWhileAttended", () => {
  const EVERY = 3000;
  let page: FakePage;
  let ticks: number;
  let stop: () => void;

  beforeEach(() => {
    vi.useFakeTimers();
    page = new FakePage();
    ticks = 0;
    stop = pollWhileAttended(page, EVERY, async () => void (ticks += 1));
  });
  afterEach(() => {
    stop();
    vi.useRealTimers();
  });

  it("asks nothing while the page is hidden, and at once when it is back", async () => {
    await vi.advanceTimersByTimeAsync(EVERY * 2);
    expect(ticks).toBe(2);
    page.show("hidden");
    await vi.advanceTimersByTimeAsync(HIDDEN_GRACE_MS);
    const before = ticks;
    await vi.advanceTimersByTimeAsync(EVERY * 100);
    expect(ticks).toBe(before);
    page.show("visible");
    await vi.advanceTimersByTimeAsync(0);
    expect(ticks).toBe(before + 1);
    await vi.advanceTimersByTimeAsync(EVERY);
    expect(ticks).toBe(before + 2); // one loop, not two
  });

  it("stops for good", async () => {
    stop();
    await vi.advanceTimersByTimeAsync(EVERY * 5);
    page.dispatchEvent(new Event("keydown"));
    await vi.advanceTimersByTimeAsync(EVERY);
    expect(ticks).toBe(0);
  });
});
