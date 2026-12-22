// A request typed on the home page, kept for this tab while the visitor signs in or sets
// up, then handed to the chat once.

export const MAX_ASK_CHARS = 2000; // the chat's own limit
const KEY = "twiggy.ask";

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function saveAsk(store: Store | null, text: string): void {
  const ask = text.trim().slice(0, MAX_ASK_CHARS);
  if (!ask) return;
  try {
    store?.setItem(KEY, ask);
  } catch {
    // No storage: the chat simply opens empty.
  }
}

/** The kept request, removed as it is read; null when there is none. */
export function takeAsk(store: Store | null): string | null {
  try {
    const ask = store?.getItem(KEY) ?? null;
    store?.removeItem(KEY);
    return ask;
  } catch {
    return null;
  }
}
