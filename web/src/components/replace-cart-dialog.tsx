import { useEffect, useId, useLayoutEffect, useRef } from "react";
import { Button } from "./ui/button";

interface ReplaceCartDialogProps {
  /** Whose dishes are in the cart now. */
  restaurant: string;
  busy: boolean;
  onReplace: () => void;
  onKeep: () => void;
}

/** A cart holds one restaurant's dishes: asks before the ones in it are thrown away. */
export function ReplaceCartDialog({ restaurant, busy, onReplace, onKeep }: ReplaceCartDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);
  // Closed while it is still on the page, which is when the browser can return focus.
  useLayoutEffect(() => {
    const el = dialog.current;
    return () => el?.close();
  }, []);

  return (
    <dialog
      ref={dialog}
      role="alertdialog"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-text`}
      onCancel={(e) => {
        e.preventDefault();
        onKeep();
      }}
      className="animate-reveal m-auto w-[min(28rem,calc(100%-2.5rem))] rounded-card bg-canvas p-7 text-ink backdrop:bg-ink/50"
    >
      <h2 id={`${id}-title`} className="title-section">
        Start a new cart?
      </h2>
      <p id={`${id}-text`} className="mt-2 text-muted">
        Your cart has dishes from {restaurant}. One order comes from one restaurant, so adding this empties it.
      </p>
      <div className="mt-6 flex flex-wrap gap-2">
        <Button variant="secondary" disabled={busy} onClick={onKeep}>
          Keep my cart
        </Button>
        <Button variant="danger" busy={busy} onClick={onReplace}>
          Start a new cart
        </Button>
      </div>
    </dialog>
  );
}
