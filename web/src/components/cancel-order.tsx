import type { Order } from "../lib/genie-types";
import type { CancelFlow } from "../lib/use-order-tracking";
import { Button } from "./ui/button";

/** Cancel, while the server still allows it; asks once before doing it. */
export function CancelOrder({ order, cancel, className = "" }: { order: Order; cancel: CancelFlow; className?: string }) {
  const possible = order.cancellable && order.status !== "CANCELLED";
  if (!possible && !cancel.note) return null;
  return (
    <div className={`flex flex-col items-start gap-3 ${className}`}>
      {possible && !cancel.asking && (
        <Button variant="secondary" onClick={cancel.ask}>
          Cancel order
        </Button>
      )}
      {possible && cancel.asking && (
        <>
          <p className="font-semibold">Cancel this order?</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="danger" busy={cancel.busy} onClick={() => void cancel.confirm()}>
              Yes, cancel
            </Button>
            <Button variant="secondary" disabled={cancel.busy} onClick={cancel.keep}>
              Keep order
            </Button>
          </div>
        </>
      )}
      {cancel.note && <p role="status">{cancel.note}</p>}
    </div>
  );
}
