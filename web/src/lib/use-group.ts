// The live group order: a guest's page (/g/:code) and the host's card in the chat. Both
// read the server every GROUP_POLL_MS and show only what it last said.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";
import type { Dish } from "./genie-types";
import { GROUP_POLL_MS, type GroupView, type JoinForm, guestApi, hostApi } from "./group";

function messageOf(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

/** Runs `tick` every GROUP_POLL_MS while `on`; the latest `tick` is always the one called. */
function usePoll(on: boolean, tick: () => Promise<void>): void {
  const latest = useRef(tick);
  latest.current = tick;
  useEffect(() => {
    if (!on) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const loop = async () => {
      await latest.current();
      if (!stopped) timer = setTimeout(loop, GROUP_POLL_MS);
    };
    timer = setTimeout(loop, GROUP_POLL_MS);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [on]);
}

export type GuestPhase = "loading" | "join" | "joined" | "failed";

export interface GuestGroup {
  phase: GuestPhase;
  group: GroupView | null;
  dishes: Dish[];
  /** Why the page could not load (phase "failed"), a join was refused, or a dish was not set. */
  error: string | null;
  /** The field the server named in a refused join, if any. */
  errorField: string | null;
  joining: boolean;
  /** Dishes with a change in flight. */
  pending: ReadonlySet<string>;
  join(form: JoinForm): Promise<void>;
  setQuantity(dishId: string, quantity: number): Promise<void>;
  retry(): void;
}

export function useGuestGroup(code: string): GuestGroup {
  const [phase, setPhase] = useState<GuestPhase>("loading");
  const [group, setGroup] = useState<GroupView | null>(null);
  const [dishes, setDishes] = useState<Dish[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [errorField, setErrorField] = useState<string | null>(null);
  const [joining, setJoining] = useState(false);
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  const [attempt, setAttempt] = useState(0);

  const loadMenu = useCallback(async () => {
    setDishes((await guestApi.menu(code)).dishes);
  }, [code]);

  useEffect(() => {
    let cancelled = false;
    setPhase("loading");
    (async () => {
      try {
        const r = await guestApi.view(code);
        if (cancelled) return;
        setGroup(r.group);
        await loadMenu();
        if (!cancelled) setPhase("joined");
      } catch (e) {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 401) {
          setPhase("join");
        } else {
          setError(messageOf(e, "Couldn't open this group order."));
          setPhase("failed");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [code, loadMenu, attempt]);

  usePoll(phase === "joined", async () => {
    try {
      setGroup((await guestApi.view(code)).group);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setPhase("join");
      // Anything else: keep showing the last answer and try again next time.
    }
  });

  const join = useCallback(
    async (form: JoinForm) => {
      setJoining(true);
      setError(null);
      setErrorField(null);
      try {
        const r = await guestApi.join(code, form);
        setGroup(r.group);
        await loadMenu();
        setPhase("joined");
      } catch (e) {
        setError(messageOf(e, "Couldn't join. Try again."));
        const field = e instanceof ApiError ? fieldOf(e.body) : null;
        setErrorField(field);
      } finally {
        setJoining(false);
      }
    },
    [code, loadMenu],
  );

  const setQuantity = useCallback(
    async (dishId: string, quantity: number) => {
      setPending((all) => new Set(all).add(dishId));
      setError(null);
      try {
        setGroup((await guestApi.setItem(code, dishId, quantity)).group);
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) setPhase("join");
        setError(messageOf(e, "Couldn't change your dishes. Try again."));
      } finally {
        setPending((all) => {
          const rest = new Set(all);
          rest.delete(dishId);
          return rest;
        });
      }
    },
    [code],
  );

  const retry = useCallback(() => {
    setError(null);
    setAttempt((n) => n + 1);
  }, []);

  return { phase, group, dishes, error, errorField, joining, pending, join, setQuantity, retry };
}

function fieldOf(body: unknown): string | null {
  const details = (body as { error?: { details?: { field?: unknown } } } | null)?.error?.details;
  return typeof details?.field === "string" ? details.field : null;
}

/** The host's group as the card first showed it, then live while it is open. Stops when the
 * host's latest group is another one (a newer card has it). */
export function useHostGroup(initial: GroupView): { group: GroupView; current: boolean } {
  const [group, setGroup] = useState(initial);
  const [current, setCurrent] = useState(true);
  usePoll(current && group.status === "open", async () => {
    try {
      const latest = (await hostApi.current()).group;
      if (latest.code !== initial.code) setCurrent(false);
      else setGroup(latest);
    } catch {
      // Keep the last answer; the next poll tries again.
    }
  });
  return { group, current };
}

export type CopyState = "idle" | "copied" | "failed";

/** Copy text to the clipboard, saying whether it worked. */
const COPIED_MS = 2000;

/** Copy text, saying for a moment that it worked, or that it did not. */
export function useCopy(): { state: CopyState; copy(text: string): Promise<void> } {
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = useCallback(async (text: string) => {
    clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
      timer.current = setTimeout(() => setState("idle"), COPIED_MS);
    } catch {
      setState("failed");
    }
  }, []);
  return { state, copy };
}
