import { describe, expect, it } from "vitest";
import { LAST_STEP, PHONE_CHAT, partsAt } from "./phone-chat";

const kinds = (step: number) => partsAt(step).map(({ part }) => part.kind);

describe("partsAt", () => {
  it("starts empty and ends with the order placed after the bill", () => {
    expect(kinds(0)).toEqual([]);
    expect(kinds(LAST_STEP)).toEqual(["me", "genie", "me", "dish", "me", "bill", "placed"]);
  });

  it("shows the thinking dots only until the answer", () => {
    expect(kinds(2)).toEqual(["me", "thinking"]);
    expect(kinds(3)).toEqual(["me", "genie"]);
  });

  it("keeps each part's place, so nothing already said is drawn again", () => {
    const places = partsAt(4).map(({ at }) => at);
    expect(partsAt(LAST_STEP).slice(0, 3).map(({ at }) => at)).toEqual(places);
  });

  it("never leaves the visitor waiting long for the next part", () => {
    for (const { ms } of PHONE_CHAT) expect(ms).toBeLessThanOrEqual(2500);
  });
});
