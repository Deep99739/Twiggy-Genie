// When the live stream (lib/use-live.ts) is worth keeping open: while someone can see the
// page and has touched it lately, or is watching an order arrive.

import type { Order } from "./genie-types";
import { isUnderway } from "./order-words";

/** A quick look at another tab does not drop the stream. */
export const HIDDEN_GRACE_MS = 5000;
/** With no input for this long, nobody is there. */
export const IDLE_MS = 10 * 60_000;
/** How often to look again while only an order in progress keeps the stream open. */
const BUSY_RECHECK_MS = 60_000;

const INPUTS = ["pointerdown", "pointermove", "keydown", "touchstart", "wheel", "scroll"];
// Capture: a scroll inside a panel does not bubble. Passive: it never holds up a scroll.
const LISTEN = { capture: true, passive: true };

interface Attention {
  page: EventTarget & Pick<Document, "visibilityState">;
  /** Something on screen is still changing by itself, so idle does not mean finished. */
  busy(): boolean;
  onPause(): void;
  onResume(): void;
}

/** An order the page is still waiting for. One past its delivery time is not, whatever the
 * page last heard: the laptop may have slept through the rest. */
export function stillComing(order: Pick<Order, "status" | "estimated_delivery_at">, now: number): boolean {
  return isUnderway(order.status) && Date.parse(order.estimated_delivery_at) > now;
}

/** Calls `onPause` when the page has been hidden, or idle, for long enough, and `onResume`
 * when it is seen or touched again: always in turn, the first a pause. Returns a stop. */
export function watchAttention({ page, busy, onPause, onResume }: Attention): () => void {
  let paused = false;
  let hiddenSince: number | null = null;
  let lastInput = Date.now();
  let timer: ReturnType<typeof setTimeout> | undefined;

  function checkIn(ms: number): void {
    clearTimeout(timer);
    timer = setTimeout(check, ms);
  }

  function pause(): void {
    clearTimeout(timer);
    paused = true;
    onPause();
  }

  function check(): void {
    const idleIn = lastInput + IDLE_MS - Date.now();
    if (hiddenSince !== null) pause();
    else if (idleIn > 0) checkIn(idleIn);
    else if (busy()) checkIn(BUSY_RECHECK_MS);
    else pause();
  }

  function attended(): void {
    lastInput = Date.now();
    if (!paused || hiddenSince !== null) return;
    paused = false;
    checkIn(IDLE_MS);
    onResume();
  }

  function onVisibility(): void {
    if (page.visibilityState === "hidden") {
      hiddenSince ??= Date.now();
      if (!paused) checkIn(HIDDEN_GRACE_MS);
      return;
    }
    const away = hiddenSince === null ? 0 : Date.now() - hiddenSince;
    hiddenSince = null;
    // A phone may freeze a hidden page before the timer runs, and drop its connection
    // without a word: start over rather than trust a stream that slept.
    if (!paused && away >= HIDDEN_GRACE_MS) pause();
    if (!paused) checkIn(IDLE_MS);
    attended();
  }

  page.addEventListener("visibilitychange", onVisibility);
  for (const input of INPUTS) page.addEventListener(input, attended, LISTEN);
  if (page.visibilityState === "hidden") onVisibility();
  else checkIn(IDLE_MS);

  return () => {
    clearTimeout(timer);
    page.removeEventListener("visibilitychange", onVisibility);
    for (const input of INPUTS) page.removeEventListener(input, attended, LISTEN);
  };
}

/** Runs `tick` every `ms`, never two at once, while the page has someone's
 * attention, and straight away when it gets it back. Returns a stop. */
export function pollWhileAttended(page: Attention["page"], ms: number, tick: () => Promise<void>): () => void {
  let round = 0; // a pause or a stop ends the current round of ticks
  let timer: ReturnType<typeof setTimeout> | undefined;

  function next(mine: number): void {
    timer = setTimeout(() => void go(mine), ms);
  }

  async function go(mine: number): Promise<void> {
    await tick();
    if (mine === round) next(mine);
  }

  function halt(): void {
    round += 1;
    clearTimeout(timer);
  }

  next(round);
  const stopWatching = watchAttention({
    page,
    busy: () => false,
    onPause: halt,
    onResume: () => void go(round),
  });
  return () => {
    stopWatching();
    halt();
  };
}
