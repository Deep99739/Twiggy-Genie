// What moves on the home page. The opening and the phone further down show the same dish;
// whichever is on screen moves it on. Nothing moves when it is paused, out of view, in a
// background tab, or when the visitor asked their system for less motion.

import { type RefObject, useCallback, useEffect, useRef, useState } from "react";
import { type DotField, drawDots, readDots } from "./plate-dots";
import { holdStart, pickStart, showFrame } from "./plate-show";

export function prefersStill(): boolean {
  return matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Whether an element is on screen, by at least this share of it. */
function useOnScreen(element: RefObject<Element | null>, share: number): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const el = element.current;
    if (!el) return;
    const seen = new IntersectionObserver(([entry]) => setOn((entry?.intersectionRatio ?? 0) >= share), { threshold: [0, share] });
    seen.observe(el);
    return () => seen.disconnect();
  }, [element, share]);
  return on;
}

/** Which of the dishes is showing, and what may change it. */
export function useDishes(count: number) {
  const [now, setNow] = useState(0);
  const [paused, setPaused] = useState(prefersStill);
  const [picked, setPicked] = useState(false);
  return {
    now,
    paused,
    /** Somebody chose this dish: it stays. */
    picked,
    pick: useCallback((i: number) => {
      setPicked(true);
      setNow(i);
    }, []),
    next: useCallback(() => setNow((i) => (i + 1) % count), [count]),
    togglePaused: useCallback(() => {
      setPaused((p) => !p);
      setPicked(false);
    }, []),
  };
}

interface OpeningOptions {
  /** The request of the dish showing. */
  request: string;
  now: number;
  paused: boolean;
  /** Stay on this dish once it is whole. */
  stay: boolean;
  picked: boolean;
  next: () => void;
}

/** Runs the opening's clock. The words, the dots and the photo are written straight to the
 * page: they change on every frame. */
export function useOpening({ request, now, paused, stay, picked, next }: OpeningOptions) {
  const section = useRef<HTMLElement>(null);
  const words = useRef<HTMLSpanElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const fields = useRef(new Map<number, DotField | null>());
  const clock = useRef({ dish: -1, ms: 0 });
  const onScreen = useOnScreen(section, 0.4);
  const staying = useRef(stay);
  useEffect(() => {
    staying.current = stay;
  }, [stay]);

  useEffect(() => {
    const text = words.current;
    const plates = stage.current;
    const board = canvas.current;
    if (!text || !plates || !board) return;
    const letters = [...request];
    const show = (count: number, photo: number) => {
      const typed = letters.slice(0, count).join("");
      if (text.textContent !== typed) text.textContent = typed;
      plates.style.setProperty("--photo", String(photo));
    };

    if (paused) {
      clock.current = { dish: now, ms: holdStart(letters.length) };
      show(letters.length, 1);
      board.width = 0;
      return;
    }
    if (clock.current.dish !== now) {
      const again = clock.current.dish !== -1;
      clock.current = { dish: now, ms: picked && again ? pickStart(letters.length) : 0 };
      show(showFrame(clock.current.ms, letters.length).letters, 0);
    }
    if (!onScreen) return;

    let frame = 0;
    let last: number | null = null;
    let stopped = false;
    const tick = (time: number) => {
      const step = last === null ? 0 : Math.min(time - last, 100); // a tab coming back goes on from where it was
      last = time;
      const at = showFrame(clock.current.ms, letters.length);
      if (at.phase === "over") {
        next();
        return;
      }
      // Whole, and asked to stay: everything holds, with nothing left to draw.
      if (!(at.phase === "hold" && at.photo === 1 && staying.current)) clock.current.ms += step;
      const field = fields.current.get(now);
      show(at.letters, field ? at.photo : 1);
      if (field) drawDots(board, field, at.gather, 1 - at.photo);
      frame = requestAnimationFrame(tick);
    };
    const start = async () => {
      if (!fields.current.has(now)) {
        const photo = plates.querySelectorAll("img")[now];
        await photo?.decode().catch(() => undefined);
        if (photo) fields.current.set(now, readDots(photo));
      }
      if (!stopped) frame = requestAnimationFrame(tick);
    };
    void start();
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
    };
  }, [request, now, paused, picked, onScreen, next]);

  return { section, words, stage, canvas };
}

/** The steps of the phone's chat: how long each one lasts. */
export const PHONE_STEPS = [
  { name: "empty", ms: 300 },
  { name: "asked", ms: 900 },
  { name: "thinking", ms: 1200 },
  { name: "answered", ms: 1000 },
  { name: "card", ms: 650 },
  { name: "served", ms: 4600 },
  { name: "leaving", ms: 420 },
] as const;
export const SERVED = PHONE_STEPS.findIndex((s) => s.name === "served");

interface PhoneOptions {
  now: number;
  paused: boolean;
  picked: boolean;
  next: () => void;
}

/** Which step the phone's chat is at. It waits at the start until it is seen. */
export function usePhoneChat({ now, paused, picked, next }: PhoneOptions) {
  const scene = useRef<HTMLDivElement>(null);
  const onScreen = useOnScreen(scene, 0.3);
  const [at, setAt] = useState({ dish: now, step: 0 });
  const step = paused ? SERVED : at.dish === now ? at.step : 0;

  useEffect(() => {
    if (paused || !onScreen || (picked && step === SERVED)) return;
    const timer = setTimeout(() => {
      if (step === PHONE_STEPS.length - 1) next();
      else setAt({ dish: now, step: step + 1 });
    }, PHONE_STEPS[step]?.ms);
    return () => clearTimeout(timer);
  }, [now, paused, picked, onScreen, step, next]);

  return { scene, step };
}
