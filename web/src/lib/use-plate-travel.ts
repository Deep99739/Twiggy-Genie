import { type RefObject, useLayoutEffect } from "react";

const TRAVELS = "(min-width: 861px) and (prefers-reduced-motion: no-preference)";

/** The home page's opening plate travels with the scroll and lands on the order card.
 *
 * `plate` is moved onto `landing`; while it is under way, `landing`'s own picture is hidden
 * (data-waiting on its parent). On phones, or with reduced motion, nothing moves and the
 * card simply shows its picture. */
export function usePlateTravel(plate: RefObject<HTMLElement | null>, landing: RefObject<HTMLElement | null>): void {
  useLayoutEffect(() => {
    const from = plate.current;
    const to = landing.current;
    const card = to?.parentElement;
    if (!from || !to || !card) return;
    const travels = matchMedia(TRAVELS);
    let path = { x: 0, y: 0, scale: 1, distance: 1 };
    let frame = 0;

    const paint = () => {
      frame = 0;
      const p = Math.min(1, Math.max(0, scrollY / path.distance));
      const eased = p * p * (3 - 2 * p);
      from.style.transform = p
        ? `translate(${path.x * eased}px, ${path.y * p}px) scale(${1 + (path.scale - 1) * eased})`
        : "";
    };
    const measure = () => {
      from.style.transform = "";
      card.toggleAttribute("data-waiting", travels.matches);
      if (!travels.matches) return;
      const a = from.getBoundingClientRect();
      const b = to.getBoundingClientRect();
      path = {
        x: b.left + b.width / 2 - a.left - a.width / 2,
        y: b.top + b.height / 2 - a.top - a.height / 2,
        scale: b.width / a.width,
        distance: Math.max(1, b.top + scrollY + b.height / 2 - innerHeight * 0.42),
      };
      paint();
    };
    const onScroll = () => {
      if (travels.matches && frame === 0) frame = requestAnimationFrame(paint);
    };

    measure();
    void document.fonts.ready.then(measure);
    const resized = new ResizeObserver(measure);
    resized.observe(document.body);
    addEventListener("scroll", onScroll, { passive: true });
    travels.addEventListener("change", measure);
    return () => {
      resized.disconnect();
      removeEventListener("scroll", onScroll);
      travels.removeEventListener("change", measure);
      cancelAnimationFrame(frame);
    };
  }, [plate, landing]);
}
