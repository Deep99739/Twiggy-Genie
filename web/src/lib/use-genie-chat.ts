// The Genie conversation: history from the server, one streamed turn at a time.
//
// Conversations live on the server. The browser sends only the new message, and
// shows what the stream says; it never sends a card, a preview or an order back, except
// to ask the server to record an order the Confirm button placed (POST /api/chat/parts,
// which builds the stored part itself from the order id).

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, failureMessage, reportUnauthorized } from "./api";
import { NEW_CHAT } from "./chats";
import type { GenieEvent, Part, Turn } from "./genie-types";
import { readSse } from "./sse";

export const MAX_MESSAGE_CHARS = 2000;
export const CONNECTION_LOST = "Connection lost before Genie finished. Reload to see the rest of the reply.";
const OFFLINE = "Can't reach Twiggy. Check your connection and try again.";
const TOO_LONG = `That message is too long. Keep it under ${MAX_MESSAGE_CHARS.toLocaleString("en-IN")} characters.`;

/** Shown under a reply that says an order went through when the turn holds no order. */
export const NOT_PLACED_WARNING = "Genie hasn't placed anything yet.";
const PLACED_CLAIM = /order (is |has been )?(placed|confirmed)|on its way/i;
const PARTS_RETRY_MS = 1000;

interface StoredTurn {
  user_text: string;
  parts: Part[];
}

let keys = 0;
const newKey = () => `turn-${++keys}`;

/** A turn's parts with one more event applied: text deltas join the text before them.
 * `speech` is for the ears only and is never shown. */
export function applyEvent(parts: Part[], event: GenieEvent): Part[] {
  if (event.type === "done" || event.type === "speech") return parts;
  if (event.type === "retract") return parts.at(-1)?.type === "text" ? parts.slice(0, -1) : parts;
  if (event.type === "text") {
    const last = parts.at(-1);
    if (last?.type === "text") return [...parts.slice(0, -1), { type: "text", text: last.text + event.delta }];
    return [...parts, { type: "text", text: event.delta }];
  }
  return [...parts, event];
}

/** The reply says an order was placed, yet the turn has no order from the server. */
export function claimsUnplacedOrder(parts: Part[]): boolean {
  const text = parts.map((p) => (p.type === "text" ? p.text : "")).join("");
  return PLACED_CLAIM.test(text) && !parts.some((p) => p.type === "order");
}

/** A preview card's status. "active": it can be confirmed. "ordered": an order came after
 * it. "earlier": it was shown before the latest turn (or before another preview), and
 * the user asks Genie to show it again. */
export type PreviewStatus = "active" | "earlier" | "ordered";

/** The one preview that can still be confirmed: the last one in the latest turn, with no
 * order after it. A typed yes confirms only the turn just before it, so the card follows
 * the same rule: once a newer turn starts, an older preview is not confirmable here. */
export function activePreview(turns: Turn[]): Part | null {
  const parts = turns.at(-1)?.parts ?? [];
  for (let p = parts.length - 1; p >= 0; p--) {
    const part = parts[p];
    if (part?.type === "order") return null;
    if (part?.type === "preview") return part;
  }
  return null;
}

/** Every preview part's status (see `PreviewStatus`). */
export function previewStatuses(turns: Turn[]): Map<Part, PreviewStatus> {
  const statuses = new Map<Part, PreviewStatus>();
  let waiting: Part[] = []; // previews with no order after them yet
  for (const turn of turns) {
    for (const part of turn.parts) {
      if (part.type === "preview") waiting.push(part);
      if (part.type === "order") {
        for (const shown of waiting) statuses.set(shown, "ordered");
        waiting = [];
      }
    }
  }
  const active = activePreview(turns);
  for (const shown of waiting) statuses.set(shown, shown === active ? "active" : "earlier");
  return statuses;
}

export interface ChatBody {
  message: string;
  /** null starts a new chat. */
  chat_id: string | null;
  voice?: true;
}

/** POST /api/chat's body: `voice` only for a spoken message (the server then speaks back). */
export function chatBody(text: string, chatId: string | null, voice: boolean): ChatBody {
  const body: ChatBody = { message: text.trim(), chat_id: chatId };
  return voice ? { ...body, voice: true } : body;
}

function notice(code: string, content: string): Part {
  return { type: "notice", code, content };
}

function refusal(status: number, body: unknown, retryAfter: string | null): string {
  if (status === 429) {
    const seconds = Number(retryAfter);
    return Number.isFinite(seconds) && seconds > 0
      ? `Too many messages. Try again in ${seconds} seconds.`
      : "Too many messages. Try again in a minute.";
  }
  if (status === 422) return TOO_LONG;
  return failureMessage(status, body, retryAfter);
}

export interface GenieChat {
  /** The chat on screen; null for a new one, until its first message is on its way. */
  chatId: string | null;
  turns: Turn[];
  /** History is still loading (or failed: see `loadError`). */
  loading: boolean;
  loadError: string | null;
  streaming: boolean;
  /** Send a message. With `voice`, resolves to the server's text to read aloud (null when
   * there is none, or the message was typed). */
  send(text: string, options?: { voice?: boolean }): Promise<string | null>;
  /** Leave the chat on screen for an empty one: the next message starts it. */
  startNew(): void;
  append(part: Part): void;
  reload(): Promise<void>;
}

/** One chat: the one `wanted` names, a new one (NEW_CHAT), or the latest when it is left
 * out. `onStarted` hears the id the server gave a new chat, once its first message is in. */
export function useGenieChat(wanted: string | undefined, onStarted: (chatId: string) => void): GenieChat {
  const [chatId, setChatId] = useState<string | null>(null);
  const current = useRef<string | null>(null);
  const fresh = useRef(wanted === NEW_CHAT); // an empty chat is what was last asked for
  const asked = useRef(0); // the latest load; an older one's answer is dropped
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loading, setLoading] = useState(wanted !== NEW_CHAT);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const busy = useRef(false);
  const abort = useRef<AbortController | null>(null);

  const open = useCallback((id: string | null) => {
    current.current = id;
    setChatId(id);
  }, []);

  const startNew = useCallback(() => {
    fresh.current = true;
    asked.current += 1;
    abort.current?.abort();
    open(null);
    setTurns([]);
    setLoadError(null);
    setLoading(false);
  }, [open]);

  const reload = useCallback(async () => {
    const ask = ++asked.current;
    fresh.current = false;
    abort.current?.abort();
    setLoading(true);
    setLoadError(null);
    setTurns([]);
    try {
      const path = wanted === undefined || wanted === NEW_CHAT ? "/api/chat" : `/api/chat?chat_id=${encodeURIComponent(wanted)}`;
      const { chat_id, turns: stored } = await api<{ chat_id: string | null; turns: StoredTurn[] }>(path);
      if (ask !== asked.current) return;
      open(chat_id);
      setTurns(stored.map((t) => ({ key: newKey(), user_text: t.user_text, parts: t.parts })));
    } catch (e) {
      if (ask === asked.current) setLoadError(e instanceof ApiError ? e.message : "Couldn't load the conversation.");
    } finally {
      if (ask === asked.current) setLoading(false);
    }
  }, [wanted, open]);

  useEffect(() => {
    // The page may have started it already, and a first message may be on its way.
    if (wanted === NEW_CHAT) {
      if (!fresh.current || current.current !== null) startNew();
    }
    // A new chat takes its own address once it has an id: it is already on screen.
    else if (wanted === undefined || wanted !== current.current) void reload();
  }, [wanted, startNew, reload]);

  useEffect(() => () => abort.current?.abort(), []);

  const send = useCallback(async (text: string, options: { voice?: boolean } = {}) => {
    if (busy.current || !text.trim()) return null;
    const voice = options.voice === true;
    let spoken: string | null = null;
    busy.current = true;
    setStreaming(true);
    const key = newKey();
    setTurns((all) => [...all, { key, user_text: text.trim(), parts: [] }]);
    const update = (change: (parts: Part[]) => Part[]) =>
      setTurns((all) => all.map((t) => (t.key === key ? { ...t, parts: change(t.parts) } : t)));
    const controller = new AbortController();
    abort.current = controller;

    try {
      let response: Response;
      try {
        response = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
          body: JSON.stringify(chatBody(text, current.current, voice)),
          credentials: "same-origin",
          signal: controller.signal,
        });
      } catch {
        update((parts) => [...parts, notice("offline", OFFLINE)]);
        return null;
      }
      if (!response.ok) {
        const body: unknown = await response.json().catch(() => null);
        if (response.status === 401) reportUnauthorized();
        const message = refusal(response.status, body, response.headers.get("retry-after"));
        update((parts) => [...parts, notice("refused", message)]);
        return null;
      }
      const started = response.headers.get("x-chat-id");
      if (started && !controller.signal.aborted) {
        const first = current.current === null;
        open(started);
        if (first) onStarted(started);
      }
      let finished = false;
      try {
        for await (const event of readSse(response)) {
          if (event.type === "done") {
            finished = true;
            break;
          }
          if (event.type === "speech") {
            if (voice && typeof event.text === "string") spoken = event.text;
            continue;
          }
          update((parts) => applyEvent(parts, event));
        }
      } catch {
        // The connection dropped mid-stream (or a malformed event): end the turn below.
      }
      if (!finished && !controller.signal.aborted) {
        update((parts) => [...parts, notice("connection_lost", CONNECTION_LOST)]);
      }
      return finished ? spoken : null;
    } finally {
      busy.current = false;
      abort.current = null;
      setStreaming(false);
    }
  }, [open, onStarted]);

  const append = useCallback((part: Part) => {
    if (part.type === "order") {
      const id = part.order.order_id;
      setTurns((all) => {
        const shown = all.some((t) => t.parts.some((p) => p.type === "order" && p.order.order_id === id));
        const last = all.at(-1);
        if (shown || !last) return all;
        return [...all.slice(0, -1), { ...last, parts: [...last.parts, part] }];
      });
      // Best effort, retried once: the order is placed either way. If both fail, only a
      // reload loses the card; the order itself is on the Orders page. The server adds an
      // order once, so a retry after a write that did land changes nothing.
      const body = current.current === null ? { order_id: id } : { order_id: id, chat_id: current.current };
      const record = () => api("/api/chat/parts", { method: "POST", body });
      void record()
        .catch(() => new Promise((done) => setTimeout(done, PARTS_RETRY_MS)).then(record))
        .catch(() => undefined);
      return;
    }
    setTurns((all) => {
      const last = all.at(-1);
      return last ? [...all.slice(0, -1), { ...last, parts: [...last.parts, part] }] : all;
    });
  }, []);

  return { chatId, turns, loading, loadError, streaming, send, startNew, append, reload };
}
