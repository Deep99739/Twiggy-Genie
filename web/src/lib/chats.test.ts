import { describe, expect, it } from "vitest";
import { type ChatSummary, groupChats } from "./chats";

const chat = (chat_id: string, updated_at: string): ChatSummary => ({ chat_id, title: chat_id, updated_at });

describe("groupChats", () => {
  const now = new Date(2026, 11, 22, 9, 30);
  const at = (day: number, hour: number) => new Date(2026, 11, day, hour).toISOString();

  it("puts chats under today, yesterday and earlier, by the reader's own calendar day", () => {
    const groups = groupChats([chat("a", at(22, 9)), chat("b", at(22, 0)), chat("c", at(21, 23)), chat("d", at(20, 23))], now);
    expect(groups.map((g) => [g.label, g.chats.map((c) => c.chat_id)])).toEqual([
      ["Today", ["a", "b"]],
      ["Yesterday", ["c"]],
      ["Earlier", ["d"]],
    ]);
  });

  it("leaves out empty groups, and counts a clock slightly ahead as today", () => {
    expect(groupChats([], now)).toEqual([]);
    expect(groupChats([chat("a", at(23, 1))], now).map((g) => g.label)).toEqual(["Today"]);
  });
});
