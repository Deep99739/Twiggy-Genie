import { describe, expect, it } from "vitest";
import type { Part, Turn } from "./genie-types";
import { activePreview, applyEvent, chatBody, mergeStored, messageIdFor, previewStatuses, type StoredTurn } from "./use-genie-chat";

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

  it("takes back a reply that broke off, and nothing before it", () => {
    const call = { type: "tool_start" as const, id: "c1", name: "view_cart", input: {} };
    const parts: Part[] = [text("Looking."), call, text("Every match was")];
    expect(applyEvent(parts, { type: "retract" })).toEqual([text("Looking."), call]);
    expect(applyEvent([text("Looking."), call], { type: "retract" })).toEqual([text("Looking."), call]);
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
    expect(chatBody("hi", "chat_1", false)).toEqual({ message: "hi", chat_id: "chat_1" });
    expect(chatBody("yes", "chat_1", true)).toEqual({ message: "yes", chat_id: "chat_1", voice: true });
  });

  it("says null for a new chat, and sends the words without the space around them", () => {
    expect(chatBody("  a dosa \n", null, false)).toEqual({ message: "a dosa", chat_id: null });
  });
});

describe("messageIdFor", () => {
  const unsent = { text: "a dosa", chatId: "chat_1", messageId: "id-1" };

  it("keeps the id of a message sent again, and of no other", () => {
    expect(messageIdFor(" a dosa ", "chat_1", unsent)).toBe("id-1");
    expect(messageIdFor("two dosas", "chat_1", unsent)).not.toBe("id-1");
    expect(messageIdFor("a dosa", "chat_2", unsent)).not.toBe("id-1");
  });

  it("gives each new message an id of its own", () => {
    const id = messageIdFor("a dosa", null, null);
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(messageIdFor("a dosa", null, null)).not.toBe(id);
    expect(chatBody("a dosa", null, false, id)).toEqual({ message: "a dosa", chat_id: null, message_id: id });
  });
});

describe("mergeStored", () => {
  const stored = (user_text: string, status: StoredTurn["status"], ...parts: Part[]): StoredTurn => ({ user_text, status, parts });

  it("fills in the reply that was being waited for, and keeps every key", () => {
    const shown = [turn("a", text("Hi")), { ...turn("b", text("Let me")), running: true }];
    const merged = mergeStored(shown, [stored("a", "done", text("Hi")), stored("b", "done", text("Let me look. Done."))]);
    expect(merged.map((t) => [t.key, t.running])).toEqual([["a", false], ["b", false]]);
    expect(merged[1]?.parts).toEqual([text("Let me look. Done.")]);
  });

  it("draws nothing anew while the reply is still being written", () => {
    const shown = [{ ...turn("a", text("Let me")), running: true }];
    expect(mergeStored(shown, [stored("a", "running")])).toBe(shown);
  });

  it("keeps the reply on screen when a long chat has turns the server no longer sends", () => {
    const shown = [turn("a"), turn("b"), { ...turn("c", text("Let me")), running: true }];
    const merged = mergeStored(shown, [stored("b", "done"), stored("c", "running")]);
    expect(merged.map((t) => [t.key, t.running])).toEqual([["b", false], ["c", true]]);
    expect(merged[1]?.parts).toEqual([text("Let me")]);
  });

  it("shows a message another page sent, as being answered", () => {
    const merged = mergeStored([turn("a")], [stored("a", "done"), stored("b", "running")]);
    expect(merged.map((t) => [t.user_text, t.running])).toEqual([["a", false], ["b", true]]);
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
