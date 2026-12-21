import { describe, expect, it } from "vitest";
import { afterStream } from "./use-live";

describe("afterStream", () => {
  it("reconnects quickly after a healthy stream and clears the failures", () => {
    expect(afterStream(3, { events: 4, ms: 280_000 })).toEqual({ failures: 0, wait: 500 });
  });

  it("counts a stream that sent nothing as a failure", () => {
    expect(afterStream(0, { events: 0, ms: 60_000 })).toEqual({ failures: 1, wait: 1000 });
  });

  it("counts a stream that ended within two seconds as a failure, backing off further", () => {
    expect(afterStream(1, { events: 1, ms: 300 })).toEqual({ failures: 2, wait: 2000 });
    expect(afterStream(2, { events: 2, ms: 1999 })).toEqual({ failures: 3, wait: 4000 });
  });

  it("never waits longer than ten seconds", () => {
    expect(afterStream(20, { events: 0, ms: 10 }).wait).toBe(10_000);
  });
});
