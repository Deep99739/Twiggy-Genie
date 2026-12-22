// What moves on the home page: the opening, and the phone further down. Nothing moves when
// it is paused, out of view, in a background tab, or when the visitor asked their system
// for less motion.

import { type RefObject, useEffect, useRef, useState } from "react";
import { askingFrame } from "./asking-show";
import { LAST_STEP, PHONE_CHAT } from "./phone-chat";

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

interface Turn {
  now: number;
  /** The request before this one; null for the first. */
  last: number | null;
  ms: number;
}

/** Runs the opening's clock. The words are written straight to the page, since they change
 * letter by letter; `now` says which dish is on show. The dishes are the `<img>`s in
 * `plates`, in the order of `asked`. */
export function useAsking(asked: readonly string[], paused: boolean) {
  const plates = useRef<HTMLDivElement>(null);
  const words = useRef<HTMLSpanElement>(null);
  const turn = useRef<Turn>({ now: 0, last: null, ms: 0 });
  const [now, setNow] = useState(0);
  const onScreen = useOnScreen(plates, 0.25);

  useEffect(() => {
    const text = words.current;
    if (!text) return;
    const at = turn.current;
    const write = (typed: string) => {
      if (text.textContent !== typed) text.textContent = typed;
    };
    if (paused) return write(asked[at.now] ?? "");
    if (!onScreen) return;

    // A dish comes on only once its photo can be drawn, so none appears half loaded.
    const ready = new Set<number>();
    const load = async (i: number) => {
      await plates.current?.querySelectorAll("img")[i]?.decode().catch(() => undefined);
      ready.add(i);
    };
    const following = () => (at.now + 1) % asked.length;

    let frame = 0;
    let before: number | null = null;
    const tick = (time: number) => {
      const step = before === null ? 0 : Math.min(time - before, 100); // a tab coming back goes on from where it was
      before = time;
      const next = asked[at.now] ?? "";
      const last = at.last === null ? "" : (asked[at.last] ?? "");
      const show = askingFrame(at.ms, last.length, next.length);
      write((show.words === "last" ? last : next).slice(0, show.letters));
      if (!show.over) at.ms += step;
      else if (ready.has(following())) {
        at.last = at.now;
        at.now = following();
        at.ms = 0;
        setNow(at.now);
        void load(following());
      }
      frame = requestAnimationFrame(tick);
    };
    void load(following());
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [asked, paused, onScreen]);

  return { plates, words, now };
}

/** How far the phone's chat has got. It plays once, when it is first seen. */
export function usePhoneChat(paused: boolean) {
  const scene = useRef<HTMLDivElement>(null);
  const onScreen = useOnScreen(scene, 0.45);
  const [step, setStep] = useState(() => (prefersStill() ? LAST_STEP : 0));

  useEffect(() => {
    if (paused || !onScreen || step === LAST_STEP) return;
    const timer = setTimeout(() => setStep(step + 1), step === 0 ? 400 : PHONE_CHAT[step - 1]?.ms);
    return () => clearTimeout(timer);
  }, [paused, onScreen, step]);

  return { scene, step: paused ? LAST_STEP : step };
}
