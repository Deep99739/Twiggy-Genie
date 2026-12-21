import { useEffect, useState } from "react";
import type { Order } from "../../lib/genie-types";
import { STEPS, progress } from "../../lib/status-lines";
import type { CancelFlow } from "../../lib/use-order-tracking";
import { Button } from "../ui/button";

function minutesLeft(order: Order, now: number): number | null {
  if (order.status === "DELIVERED" || order.status === "CANCELLED") return null;
  const at = Date.parse(order.estimated_delivery_at);
  if (Number.isNaN(at)) return null;
  return Math.max(1, Math.ceil((at - now) / 60_000));
}

/** Where an order is: five steps, minutes left, and Cancel while the server allows it. */
export function TrackerCard({ order, cancel }: { order: Order; cancel: CancelFlow }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 10_000);
    return () => clearInterval(timer);
  }, []);

  const cancelled = order.status === "CANCELLED";
  const reached = progress(order.status);
  const left = minutesLeft(order, now);

  return (
    <div className="flex flex-col gap-2 border-t border-line pt-2 text-sm">
      {!cancelled && (
        <div role="group" aria-label="Order progress">
          <ol className="flex flex-wrap gap-x-3 gap-y-1">
            {STEPS.map((step, i) => {
              const done = i <= reached;
              return (
                <li
                  key={step.status}
                  aria-label={`${step.label}, ${done ? "reached" : "not yet"}`}
                  className={done ? "font-semibold" : "text-muted"}
                >
                  <span aria-hidden="true">{done ? "● " : "○ "}</span>
                  {step.label}
                </li>
              );
            })}
          </ol>
        </div>
      )}
      {left !== null && <p className="text-xs text-muted">About {left} min left</p>}

      {order.cancellable && !cancelled && !cancel.asking && (
        <div>
          <Button variant="secondary" onClick={cancel.ask}>
            Cancel order
          </Button>
        </div>
      )}
      {order.cancellable && !cancelled && cancel.asking && (
        <div className="flex flex-col items-start gap-2">
          <p className="font-semibold">Cancel this order?</p>
          <div className="flex gap-2">
            <Button variant="danger" busy={cancel.busy} onClick={() => void cancel.confirm()}>
              Yes, cancel
            </Button>
            <Button variant="secondary" disabled={cancel.busy} onClick={cancel.keep}>
              Keep order
            </Button>
          </div>
        </div>
      )}
      {cancel.note && (
        <p role="status" className="text-sm">
          {cancel.note}
        </p>
      )}
    </div>
  );
}
