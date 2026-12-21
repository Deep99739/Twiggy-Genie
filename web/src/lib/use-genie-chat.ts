// The Genie conversation: history from the server, one streamed turn at a time.
//
// The conversation lives on the server. The browser sends only the new message, and
// shows what the stream says; it never sends a card, a preview or an order back, except
// to ask the server to record an order the Confirm button placed (POST /api/chat/parts,
// which builds the stored part itself from the order id).

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, failureMessage, reportUnauthorized } from "./api";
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

/** The one preview that can still be confirmed: the last one shown, with no order after it. */
export function activePreview(turns: Turn[]): Part | null {
  for (let t = turns.length - 1; t >= 0; t--) {
    const parts = turns[t]?.parts ?? [];
    for (let p = parts.length - 1; p >= 0; p--) {
      const part = parts[p];
      if (part?.type === "order") return null;
      if (part?.type === "preview") return part;
    }
  }
  return null;
}

/** POST /api/chat's body: `voice` only for a spoken message (the server then speaks back). */
export function chatBody(text: string, voice: boolean): { message: string; voice?: true } {
  return voice ? { message: text, voice: true } : { message: text };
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
  turns: Turn[];
  /** History is still loading (or failed: see `loadError`). */
  loading: boolean;
  loadError: string | null;
  streaming: boolean;
  /** Send a message. With `voice`, resolves to the server's text to read aloud (null when
   * there is none, or the message was typed). */
  send(text: string, options?: { voice?: boolean }): Promise<string | null>;
  reset(): Promise<void>;
  append(part: Part): void;
  reload(): Promise<void>;
}

export function useGenieChat(): GenieChat {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const busy = useRef(false);
  const abort = useRef<AbortController | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const { turns: stored } = await api<{ turns: StoredTurn[] }>("/api/chat");
      setTurns(stored.map((t) => ({ key: newKey(), user_text: t.user_text, parts: t.parts })));
    } catch (e) {
      setLoadError(e instanceof ApiError ? e.message : "Couldn't load the conversation.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
    return () => abort.current?.abort();
  }, [reload]);

  const send = useCallback(async (text: string, options: { voice?: boolean } = {}) => {
    if (busy.current || !text.trim()) return null;
    const voice = options.voice === true;
    let spoken: string | null = null;
    busy.current = true;
    setStreaming(true);
    const key = newKey();
    setTurns((all) => [...all, { key, user_text: text, parts: [] }]);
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
          body: JSON.stringify(chatBody(text, voice)),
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
  }, []);

  const reset = useCallback(async () => {
    if (busy.current) return;
    await api("/api/chat", { method: "DELETE" });
    setTurns([]);
  }, []);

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
      const record = () => api("/api/chat/parts", { method: "POST", body: { order_id: id } });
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

  return { turns, loading, loadError, streaming, send, reset, append, reload };
}
