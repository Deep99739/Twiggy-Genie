import { type RefObject, useEffect, useRef } from "react";

/** Keeps the keyboard's place in `area` when the button in use is swapped for another, or
 * was disabled for a moment, instead of losing it to the page. Focus goes back to that
 * button; to the area's last one when it is gone; and when it has reached its limit, to
 * the quantity, where pressing Enter again does nothing. */
export function useKeptFocus(area: RefObject<HTMLElement | null>): void {
  const held = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const el = area.current;
    if (!el) return;
    const onIn = (e: FocusEvent) => {
      const to = e.target as HTMLElement;
      held.current = el.contains(to) ? to : null;
    };
    const onOut = (e: FocusEvent) => {
      // A button that was removed or disabled did not hand focus on; anything else did. The
      // browser says so while it is still being removed, so look once that is over.
      const from = e.target as HTMLButtonElement;
      queueMicrotask(() => {
        if (held.current === from && from.isConnected && !from.disabled) held.current = null;
      });
    };
    document.addEventListener("focusin", onIn);
    el.addEventListener("focusout", onOut);
    return () => {
      document.removeEventListener("focusin", onIn);
      el.removeEventListener("focusout", onOut);
    };
  }, [area]);

  useEffect(() => {
    if (!held.current || document.activeElement !== document.body) return;
    const usable = [...(area.current?.querySelectorAll<HTMLElement>("button:not(:disabled)") ?? [])];
    if (usable.length === 0) return; // waiting for the server's answer
    const back = held.current.isConnected
      ? (usable.find((b) => b === held.current) ?? area.current?.querySelector<HTMLElement>("output"))
      : usable.at(-1);
    back?.focus({ preventScroll: true });
  });
}
