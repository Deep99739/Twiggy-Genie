import { type RefObject, useEffect, useRef } from "react";

/** Keeps the keyboard's place in `area` when the button in use is swapped for another, or
 * was disabled for a moment: focus goes to the area's last button instead of the page. */
export function useKeptFocus(area: RefObject<HTMLElement | null>): void {
  const held = useRef(false);

  useEffect(() => {
    const el = area.current;
    if (!el) return;
    const onIn = () => {
      held.current = true;
    };
    const onOut = (e: FocusEvent) => {
      // A button that was removed or disabled did not hand focus on; anything else did.
      const from = e.target as HTMLButtonElement;
      held.current = !from.isConnected || from.disabled;
    };
    el.addEventListener("focusin", onIn);
    el.addEventListener("focusout", onOut);
    return () => {
      el.removeEventListener("focusin", onIn);
      el.removeEventListener("focusout", onOut);
    };
  }, [area]);

  useEffect(() => {
    if (!held.current || document.activeElement !== document.body) return;
    const buttons = area.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)");
    buttons?.[buttons.length - 1]?.focus({ preventScroll: true });
  });
}
