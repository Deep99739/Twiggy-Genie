import { describe, expect, it } from "vitest";
import { type SearchResult, cuisinesOf, hoursText, matchesHere } from "./restaurants";

describe("matchesHere", () => {
  const hit = { id: "R001" } as NonNullable<SearchResult["restaurants"]>[number];
  const found = (over: Partial<SearchResult>): SearchResult => ({ restaurants: [hit], scope: "city", applied: null, messages: [], ...over });

  it("keeps real matches, even when one of the words was ignored", () => {
    expect(matchesHere(found({}))).toEqual([hit]);
    expect(matchesHere(found({ messages: [{ code: "ignored_words", severity: "info" }] }))).toEqual([hit]);
  });

  it("drops what the server offers when nothing matched here", () => {
    expect(matchesHere(found({ messages: [{ code: "ignored_words", severity: "requires_buyer_review" }] }))).toEqual([]);
    expect(matchesHere(found({ scope: "other_cities" }))).toEqual([]);
    expect(matchesHere(found({ restaurants: null }))).toEqual([]);
  });
});

describe("cuisinesOf", () => {
  it("names each cuisine once, the most common first", () => {
    const of = (...all: string[]) => cuisinesOf(all.map((cuisine) => ({ cuisine })));
    expect(of("Desserts", "Chinese", "Desserts", "Biryani")).toEqual(["Desserts", "Biryani", "Chinese"]);
    expect(of()).toEqual([]);
  });
});

describe("hoursText", () => {
  it("says when an open restaurant closes and when a closed one opens", () => {
    expect(hoursText({ is_open: true, open_hours: "10:00-23:00" })).toBe("Open until 11 pm");
    expect(hoursText({ is_open: true, open_hours: "18:00-02:00" })).toBe("Open until 2 am");
    expect(hoursText({ is_open: false, open_hours: "10:30-23:00" })).toBe("Closed now, opens at 10:30 am");
    expect(hoursText({ is_open: true, open_hours: "12:00-00:00" })).toBe("Open until 12 am");
  });

  it("leaves out hours it cannot read", () => {
    expect(hoursText({ is_open: true, open_hours: "all day" })).toBe("Open now");
    expect(hoursText({ is_open: false, open_hours: "" })).toBe("Closed now");
  });
});
