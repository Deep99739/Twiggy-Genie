// The Genie conversation: history from the server, one streamed turn at a time.
//
// The server stores a message before it answers, and finishes the reply whether or not this
// page is still reading. So a page that opens on, or loses, a reply that is still being
// written reads the chat again every POLL_MS until it is done. A message the server did not
// take goes back to the text box; sent again, it keeps its id, so that if it did arrive after
// all it is answered once.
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
export const CONNECTION_LOST = "Connection lost. The rest of the reply will show here when it's ready.";
export const POLL_MS = 2000;
const OFFLINE = "Can't reach Twiggy. Check your connection and try again.";
const TOO_LONG = `That message is too long. Keep it under ${MAX_MESSAGE_CHARS.toLocaleString("en-IN")} characters.`;

/** Shown under a reply that says an order went through when the turn holds no order. */
export const NOT_PLACED_WARNING = "Genie hasn't placed anything yet.";
const PLACED_CLAIM = /order (is |has been )?(placed|confirmed)|on its way/i;
const PARTS_RETRY_MS = 1000;

export interface StoredTurn {
  user_text: string;
  parts: Part[];
  status: "running" | "done" | "failed" | "interrupted";
}

interface StoredChat {
  chat_id: string | null;
  turns: StoredTurn[];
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

/** Where on screen the stored turns begin. The server sends only the latest ones, so in a long
 * chat the first of them may be the second or third shown. */
function overlapStart(shown: Turn[], stored: StoredTurn[]): number {
  for (let from = 0; from < shown.length; from++) {
    const length = Math.min(stored.length, shown.length - from);
    let i = 0;
    while (i < length && shown[from + i]?.user_text === stored[i]?.user_text) i++;
    if (i === length) return from;
  }
  return 0;
}

/** The chat as the server has it now, over what is on screen. A turn keeps its key, so its
 * cards are not drawn anew, and one still being answered keeps what it already shows. */
export function mergeStored(shown: Turn[], stored: StoredTurn[]): Turn[] {
  const waiting = stored.at(-1)?.status === "running" && shown.at(-1)?.running === true;
  if (waiting && shown.length === stored.length) return shown; // nothing new to draw
  const from = overlapStart(shown, stored);
  return stored.map((turn, i) => {
    const on = shown[from + i];
    const same = on?.user_text === turn.user_text ? on : undefined;
    const running = turn.status === "running";
    if (running && same?.running) return same;
    const parts = running && same ? same.parts : turn.parts;
    return { key: same?.key ?? newKey(), user_text: turn.user_text, parts, running };
  });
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
  /** The same each time this one message is sent. */
  message_id?: string;
  voice?: true;
}

/** A message the server did not take, as far as this page knows. */
export interface Unsent {
  text: string;
  chatId: string | null;
  messageId: string | undefined;
}

/** The id to send `text` with: the one it had, if it is `unsent` being sent again. */
export function messageIdFor(text: string, chatId: string | null, unsent: Unsent | null): string | undefined {
  if (unsent && unsent.text === text.trim() && unsent.chatId === chatId) return unsent.messageId;
  // Missing on a page served over plain http; the server then takes the message without one.
  return typeof crypto.randomUUID === "function" ? crypto.randomUUID() : undefined;
}

/** POST /api/chat's body: `voice` only for a spoken message (the server then speaks back). */
export function chatBody(text: string, chatId: string | null, voice: boolean, messageId?: string): ChatBody {
  const body: ChatBody = { message: text.trim(), chat_id: chatId, message_id: messageId };
  return voice ? { ...body, voice: true } : body;
}

function readChat(id: string | undefined): Promise<StoredChat> {
  return api<StoredChat>(id === undefined ? "/api/chat" : `/api/chat?chat_id=${encodeURIComponent(id)}`);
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

export interface SendOptions {
  voice?: boolean;
  onRefused?: () => void;
}

/** On a 409 "chat_busy": the chat that is being answered, and the message being answered. */
function busyDetails(status: number, body: unknown): { chat_id?: string; message_id?: string } | null {
  const error = (body as { error?: { code?: string; details?: { chat_id?: string; message_id?: string } } } | null)?.error;
  return status === 409 && error?.code === "chat_busy" ? (error.details ?? {}) : null;
}

export interface GenieChat {
  /** The chat on screen; null for a new one, until its first message is on its way. */
  chatId: string | null;
  turns: Turn[];
  /** History is still loading (or failed: see `loadError`). */
  loading: boolean;
  loadError: string | null;
  /** Genie is answering, here or for a page that is gone. */
  streaming: boolean;
  /** Why the last message was not taken, until the next one is sent. */
  problem: string | null;
  /** Send a message. With `voice`, resolves to the server's text to read aloud (null when
   * there is none, or the message was typed). `onRefused`: it was not taken, so its text
   * should go back where it came from. */
  send(text: string, options?: SendOptions): Promise<string | null>;
  /** End the reply being written. What it said so far stays. */
  stop(): Promise<void>;
  /** `stop` is on its way. */
  stopping: boolean;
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
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const unsent = useRef<Unsent | null>(null);
  const busy = useRef(false);
  const abort = useRef<AbortController | null>(null);
  const [stopping, setStopping] = useState(false);

  /** Let go of the reply on screen. It goes on without this page, and is in its chat. */
  const leave = useCallback(() => {
    abort.current?.abort();
    abort.current = null;
    busy.current = false;
    setSending(false);
  }, []);

  const open = useCallback((id: string | null) => {
    current.current = id;
    setChatId(id);
  }, []);

  const startNew = useCallback(() => {
    fresh.current = true;
    unsent.current = null;
    asked.current += 1;
    leave();
    open(null);
    setTurns([]);
    setProblem(null);
    setLoadError(null);
    setLoading(false);
  }, [open, leave]);

  const reload = useCallback(async () => {
    const ask = ++asked.current;
    fresh.current = false;
    unsent.current = null; // what did arrive is in the chat being read
    leave();
    setLoading(true);
    setLoadError(null);
    setProblem(null);
    setTurns([]);
    try {
      const { chat_id, turns: stored } = await readChat(wanted === NEW_CHAT ? undefined : wanted);
      if (ask !== asked.current) return;
      open(chat_id);
      setTurns(mergeStored([], stored));
    } catch (e) {
      if (ask === asked.current) setLoadError(e instanceof ApiError ? e.message : "Couldn't load the conversation.");
    } finally {
      if (ask === asked.current) setLoading(false);
    }
  }, [wanted, open, leave]);

  /** Take the id the server gave this chat, which a new chat's address then follows. */
  const enter = useCallback((id: string) => {
    const first = current.current === null;
    open(id);
    if (first) onStarted(id);
  }, [open, onStarted]);

  useEffect(() => {
    // The page may have started it already, and a first message may be on its way.
    if (wanted === NEW_CHAT) {
      if (!fresh.current || current.current !== null) startNew();
    }
    // A new chat takes its own address once it has an id: it is already on screen.
    else if (wanted === undefined || wanted !== current.current) void reload();
  }, [wanted, startNew, reload]);

  useEffect(() => () => abort.current?.abort(), []);

  /** Bring the chat on screen up to date. False when it is no longer there to read. */
  const refresh = useCallback(async (id: string) => {
    const ask = asked.current;
    try {
      const { turns: stored } = await readChat(id);
      if (ask === asked.current && id === current.current) setTurns((shown) => mergeStored(shown, stored));
      return true;
    } catch (e) {
      // Offline, or the server is restarting: what is on screen stays, and it is asked again.
      return e instanceof ApiError && (e.status === 0 || e.status >= 500);
    }
  }, []);

  const running = !sending && chatId !== null && turns.at(-1)?.running === true;
  useEffect(() => {
    if (!running || chatId === null) return;
    let timer: ReturnType<typeof setTimeout>;
    let live = true;
    const again = () => {
      timer = setTimeout(() => {
        void refresh(chatId).then((there) => {
          if (!live) return;
          if (there) again();
          else setTurns((all) => all.map((t) => ({ ...t, running: false })));
        });
      }, POLL_MS);
    };
    again();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [running, chatId, refresh]);

  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !running) setProblem(null); // "still answering" is over
    wasRunning.current = running;
  }, [running]);

  const send = useCallback(async (text: string, options: SendOptions = {}) => {
    if (!text.trim()) return null;
    if (busy.current) {
      options.onRefused?.();
      return null;
    }
    const voice = options.voice === true;
    let spoken: string | null = null;
    busy.current = true;
    setSending(true);
    setProblem(null);
    const messageId = messageIdFor(text, current.current, unsent.current);
    const key = newKey();
    setTurns((all) => [...all, { key, user_text: text.trim(), parts: [] }]);
    const update = (change: (parts: Part[]) => Part[]) =>
      setTurns((all) => all.map((t) => (t.key === key ? { ...t, parts: change(t.parts) } : t)));
    const controller = new AbortController();
    abort.current = controller;
    const notTaken = (why: string) => {
      if (controller.signal.aborted) return;
      unsent.current = { text: text.trim(), chatId: current.current, messageId };
      setTurns((all) => all.filter((t) => t.key !== key));
      setProblem(why);
      options.onRefused?.();
    };

    try {
      let response: Response;
      try {
        response = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
          body: JSON.stringify(chatBody(text, current.current, voice, messageId)),
          credentials: "same-origin",
          signal: controller.signal,
        });
      } catch {
        notTaken(OFFLINE);
        return null;
      }
      if (!response.ok) {
        const body: unknown = await response.json().catch(() => null);
        if (response.status === 401) reportUnauthorized();
        const answering = busyDetails(response.status, body);
        const ours = messageId !== undefined && answering?.message_id === messageId;
        if (ours) setTurns((all) => all.filter((t) => t.key !== key)); // read back just below
        else notTaken(refusal(response.status, body, response.headers.get("retry-after")));
        if (answering?.chat_id && !controller.signal.aborted) {
          enter(answering.chat_id);
          await refresh(answering.chat_id);
        }
        return null;
      }
      const started = response.headers.get("x-chat-id");
      if (started === null) {
        notTaken(OFFLINE); // not an answer from Twiggy
        return null;
      }
      if (controller.signal.aborted) return null;
      unsent.current = null;
      enter(started);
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
        // The reply goes on without us: say so, and read the chat until it is done.
        setTurns((all) =>
          all.map((t) =>
            t.key === key ? { ...t, running: true, parts: [...t.parts, notice("connection_lost", CONNECTION_LOST)] } : t,
          ),
        );
      }
      return finished ? spoken : null;
    } finally {
      // Not if the user has left it: another message may be on its way by now.
      if (abort.current === controller) {
        busy.current = false;
        abort.current = null;
        setSending(false);
      }
    }
  }, [enter, refresh]);

  const stop = useCallback(async () => {
    const id = current.current;
    setStopping(true);
    try {
      // Its last events then come down the stream, or are read with the chat.
      await api("/api/chat/stop", { method: "POST", body: id === null ? {} : { chat_id: id } });
      if (!busy.current && id !== null) await refresh(id);
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Couldn't stop the reply. Try again.");
    } finally {
      setStopping(false);
    }
  }, [refresh]);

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

  return { chatId, turns, loading, loadError, streaming: sending || running, problem, send, stop, stopping, startNew, append, reload };
}
