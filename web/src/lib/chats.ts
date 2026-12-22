// The user's chats with Genie, for the list beside the conversation (GET /api/chats).

import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

export interface ChatSummary {
  chat_id: string;
  /** The first message. */
  title: string;
  updated_at: string;
}

export interface ChatGroup {
  label: "Today" | "Yesterday" | "Earlier";
  chats: ChatSummary[];
}

/** The path of one chat; `NEW_CHAT` opens an empty one, and none at all the latest. */
export const NEW_CHAT = "new";
export function chatPath(chatId: string = NEW_CHAT): string {
  return `/chat/${encodeURIComponent(chatId)}`;
}

/** Chats by when they were last used, in the order given (the server's: latest first). */
export function groupChats(chats: readonly ChatSummary[], now: Date = new Date()): ChatGroup[] {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1).getTime();
  const groups: ChatGroup[] = [
    { label: "Today", chats: [] },
    { label: "Yesterday", chats: [] },
    { label: "Earlier", chats: [] },
  ];
  for (const chat of chats) {
    const at = Date.parse(chat.updated_at);
    groups[at >= today ? 0 : at >= yesterday ? 1 : 2]?.chats.push(chat);
  }
  return groups.filter((g) => g.chats.length > 0);
}

/** The list, read again whenever `changed` does. It is a convenience: when it cannot be
 * loaded the conversation still works, so the last list simply stays. */
export function useChats(changed: unknown) {
  const [chats, setChats] = useState<ChatSummary[]>([]);

  const refresh = useCallback(async () => {
    try {
      const { chats: listed } = await api<{ chats: ChatSummary[] }>("/api/chats");
      setChats(Array.isArray(listed) ? listed : []);
    } catch {
      // Kept as it was.
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh, changed]);

  const remove = useCallback(async (chatId: string) => {
    await api(`/api/chats/${encodeURIComponent(chatId)}`, { method: "DELETE" });
    setChats((all) => all.filter((c) => c.chat_id !== chatId));
  }, []);

  return { chats, remove };
}
