// What moves on the home page: the opening, and the phone further down. Nothing moves when
// it is paused, out of view, in a background tab, or when the visitor asked their system
// for less motion.

import { type RefObject, useEffect, useRef, useState } from "react";
import { askingFrame } from "./asking-show";
import { type DishCanvas, createDishCanvas } from "./dish-canvas";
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

export interface Asking {
  /** The words somebody types, and the photo of what they get. */
  words: string;
  photo: string;
}

interface Turn {
  now: number;
  /** The dish before this one; null for the first. */
  last: number | null;
  ms: number;
  seconds: number;
}

/** Runs the opening's clock. The words and the picture are written straight to the page:
 * they change on every frame. `flat` is the photo to show where the browser has no WebGL. */
export function useAsking(asked: readonly Asking[], paused: boolean) {
  const panel = useRef<HTMLDivElement>(null);
  const words = useRef<HTMLSpanElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const picture = useRef<DishCanvas | null>(null);
  const photos = useRef(new Map<number, HTMLImageElement>());
  const turn = useRef<Turn>({ now: 0, last: null, ms: 0, seconds: 0 });
  const [flat, setFlat] = useState<string | null>(null);
  const onScreen = useOnScreen(panel, 0.25);

  useEffect(() => {
    if (!canvas.current) return;
    const made = createDishCanvas(canvas.current);
    picture.current = made;
    if (!made) setFlat(asked[turn.current.now]?.photo ?? null);
    return () => {
      made?.dispose();
      picture.current = null;
    };
  }, [asked]);

  useEffect(() => {
    const text = words.current;
    if (!text) return;
    const at = turn.current;
    let frame = 0;
    let stopped = false;

    const load = async (i: number) => {
      const source = asked[i]?.photo;
      if (!source || photos.current.has(i)) return;
      const photo = new Image();
      photo.src = source;
      await photo.decode().catch(() => undefined);
      photos.current.set(i, photo);
    };
    const draw = (swap: number) => {
      const next = photos.current.get(at.now);
      const last = at.last === null ? null : (photos.current.get(at.last) ?? null);
      if (next) picture.current?.draw({ last, next, swap, seconds: at.seconds });
    };
    const write = (typed: string) => {
      if (text.textContent !== typed) text.textContent = typed;
    };
    const following = () => (at.now + 1) % asked.length;

    let before: number | null = null;
    const tick = (time: number) => {
      const step = before === null ? 0 : Math.min(time - before, 100); // a tab coming back goes on from where it was
      before = time;
      const next = asked[at.now]?.words ?? "";
      const last = at.last === null ? "" : (asked[at.last]?.words ?? "");
      const show = askingFrame(at.ms, last.length, next.length);
      write((show.words === "last" ? last : next).slice(0, show.letters));
      draw(show.swap);
      at.seconds += step / 1000;
      if (!show.over) at.ms += step;
      else if (photos.current.has(following())) {
        at.last = at.now;
        at.now = following();
        at.ms = 0;
        if (!picture.current) setFlat(asked[at.now]?.photo ?? null);
        void load(following());
      }
      frame = requestAnimationFrame(tick);
    };
    const still = () => {
      write(asked[at.now]?.words ?? "");
      draw(1);
    };

    const start = async () => {
      await load(at.now);
      if (stopped) return;
      if (paused) {
        still();
        addEventListener("resize", still);
        return;
      }
      if (!onScreen) return;
      frame = requestAnimationFrame(tick);
      await load(following());
    };
    void start();
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      removeEventListener("resize", still);
    };
  }, [asked, paused, onScreen]);

  return { panel, words, canvas, flat };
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
