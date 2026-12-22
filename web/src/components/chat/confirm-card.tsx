import { buyerWarnings } from "../../lib/buyer-warnings";
import type { Order, PreviewData, PreviewLimit, PreviewStage } from "../../lib/genie-types";
import { splitByPerson } from "../../lib/group";
import { formatRupees } from "../../lib/profile";
import type { PreviewStatus } from "../../lib/use-genie-chat";
import { usePlaceOrder } from "../../lib/use-place-order";
import { BillLines, BillTotal } from "../bill";
import { Button } from "../ui/button";
import { ChatNotice } from "./notice";

interface ConfirmCardProps {
  preview: PreviewData;
  stage: PreviewStage;
  /** The server's placement-time limit, on a confirm_again preview from a yes. */
  limit?: PreviewLimit;
  /** Only the latest turn's last preview, with no order after it, can be confirmed. */
  status: PreviewStatus;
  /** A turn is streaming: wait for it before ordering. */
  disabled: boolean;
  onPlaced: (order: Order) => void;
  onRefresh: () => void;
  className?: string;
}

/** The priced cart the server previewed, and the only button that orders it. */
export function ConfirmCard({
  preview,
  stage,
  limit,
  status,
  disabled,
  onPlaced,
  onRefresh,
  className = "max-w-[32rem] rounded-2xl border border-line-strong p-5",
}: ConfirmCardProps) {
  const { step, busy, error, place, question, ackButton } = usePlaceOrder(preview, stage, onPlaced, limit);
  const p = preview.order_preview;
  const live = status === "active" && step.kind !== "placed";
  const earlier = status === "earlier" && step.kind !== "placed";
  const total = formatRupees(step.kind === "acknowledge" ? step.total : p.bill.total);
  const split = splitByPerson(p.lines);
  const warnings = buyerWarnings(preview.messages);

  // Nothing left to do here: the order, or a newer preview, has the details.
  if (!live) {
    return (
      <section aria-label="Order preview" className="max-w-[32rem] rounded-2xl bg-soft px-4 py-3 text-[0.9375rem] text-muted">
        <h3 className="flex justify-between gap-4">
          <span className="min-w-0 truncate">{p.restaurant.name}</span>
          <span className="tabular">{total}</span>
        </h3>
        {earlier && <p>This preview is from earlier. Ask Genie to show it again.</p>}
      </section>
    );
  }

  return (
    <section aria-label="Confirm your order" className={`flex flex-col gap-5 ${className}`}>
      <div>
        <h3 className="title-section">{p.restaurant.name}</h3>
        <p className="text-muted">
          To {p.deliver_to.label}, {p.deliver_to.line}. About {p.eta_minutes} min.
        </p>
      </div>
      <BillLines lines={p.lines} />
      {split.length > 0 && (
        <div>
          <p className="mb-2 font-semibold">Split by person</p>
          <ul aria-label="Split by person" className="grid gap-2">
            {split.map((share, i) => (
              <li key={i} className="flex justify-between gap-3">
                <span>{share.who ?? "You"}</span>
                <span className="tabular">{formatRupees(share.subtotal)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {warnings.map((text) => (
        <ChatNotice key={text} tone="warning">
          {text}
        </ChatNotice>
      ))}
      <BillTotal delivery={p.bill.delivery_fee} total={p.bill.total} />

      {step.kind === "confirm" && (
        <Button busy={busy} disabled={disabled} onClick={place}>
          Confirm order
        </Button>
      )}
      {step.kind === "acknowledge" && (
        <div className="animate-reveal grid gap-4 rounded-2xl bg-warn-soft p-4">
          <p className="font-semibold">{question}</p>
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
      {step.kind === "stale" && (
        <div className="flex flex-col items-start gap-3">
          <p role="alert">This preview is out of date</p>
          <Button variant="secondary" disabled={disabled} onClick={onRefresh}>
            Refresh preview
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
