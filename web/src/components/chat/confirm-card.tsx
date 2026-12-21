import type { Order, PreviewData, PreviewLimit, PreviewStage } from "../../lib/genie-types";
import { formatRupees } from "../../lib/profile";
import { usePlaceOrder } from "../../lib/use-place-order";
import { Button } from "../ui/button";

interface ConfirmCardProps {
  preview: PreviewData;
  stage: PreviewStage;
  /** The server's placement-time limit, on a confirm_again preview from a yes. */
  limit?: PreviewLimit;
  /** Only the latest preview with no order after it can be confirmed. */
  active: boolean;
  /** A turn is streaming: wait for it before ordering. */
  disabled: boolean;
  onPlaced: (order: Order) => void;
  onRefresh: () => void;
}

/** The priced cart the server previewed, and the only button that orders it. */
export function ConfirmCard({ preview, stage, limit, active, disabled, onPlaced, onRefresh }: ConfirmCardProps) {
  const { step, busy, error, place, question, ackButton } = usePlaceOrder(preview, stage, onPlaced, limit);
  const p = preview.order_preview;
  const live = active && step.kind !== "placed";
  const total = formatRupees(step.kind === "acknowledge" ? step.total : p.bill.total);

  return (
    <section
      aria-label={live ? "Confirm your order" : "Order preview"}
      className="flex flex-col gap-2 rounded-panel border border-line bg-surface p-4"
    >
      <p className="font-bold">{p.restaurant.name}</p>
      <ul className="text-sm">
        {p.lines.map((l) => (
          <li key={l.line_id} className="flex justify-between gap-3">
            <span>
              {l.quantity} × {l.name}
            </span>
            <span className="tabular">{formatRupees(l.line_total)}</span>
          </li>
        ))}
      </ul>
      <dl className="grid grid-cols-[1fr_auto] gap-x-3 border-t border-line pt-2 text-sm">
        <dt>Items</dt>
        <dd className="tabular">{formatRupees(p.bill.subtotal)}</dd>
        <dt>Delivery</dt>
        <dd className="tabular">{formatRupees(p.bill.delivery_fee)}</dd>
        <dt className="font-semibold">Total</dt>
        <dd className="tabular font-semibold">{formatRupees(p.bill.total)}</dd>
      </dl>
      <p className="text-xs text-muted">
        To {p.deliver_to.label}, {p.deliver_to.line} · about {p.eta_minutes} min
      </p>

      {live && step.kind === "confirm" && (
        <div>
          <Button busy={busy} disabled={disabled} onClick={place}>
            Confirm order
          </Button>
        </div>
      )}
      {live && step.kind === "acknowledge" && (
        <div className="flex flex-col items-start gap-2">
          <p className="text-sm font-semibold">{question}</p>
          <Button
            busy={busy}
            disabled={disabled || !ackButton.ready}
            onPointerDown={ackButton.onPointerDown}
            onKeyDown={ackButton.onKeyDown}
            onClick={ackButton.onClick}
          >
            Place order for {total}
          </Button>
        </div>
      )}
      {live && step.kind === "stale" && (
        <div className="flex flex-col items-start gap-2">
          <p role="alert" className="text-sm">
            This preview is out of date
          </p>
          <Button variant="secondary" disabled={disabled} onClick={onRefresh}>
            Refresh preview
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
