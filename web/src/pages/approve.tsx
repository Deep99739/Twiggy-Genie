import { useParams } from "react-router";
import { PageHeading } from "../components/app-layout";
import { BillLines, BillTotal } from "../components/bill";
import { Button, ButtonLink } from "../components/ui/button";
import { FormError, InfoNote } from "../components/ui/notice";
import { type Approval, useApproval } from "../lib/approval";
import type { OrderPreview } from "../lib/genie-types";

const TIME = new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit" });

/** /approve/<confirmation id>: the user's own yes to an order an assistant wants to place. */
export function ApprovePage() {
  const { id = "" } = useParams();
  return (
    <div className="wrap max-w-[42rem] pt-6 pb-20 nav:pt-14">
      <div className="card nav:p-9">
        {/* Keyed by the order, so a yes to one never shows on the next. */}
        <ApproveOrder key={id} id={id} />
      </div>
    </div>
  );
}

function ApproveOrder({ id }: { id: string }) {
  const { approval, warnings, problem, error, busy, approve, reload } = useApproval(id);

  if (problem) {
    return (
      <div role="alert">
        <PageHeading title={problem.title} lede={problem.text} />
        {problem.retry ? (
          <Button variant="secondary" onClick={() => void reload()}>
            Try again
          </Button>
        ) : (
          <ButtonLink to="/chat" variant="secondary">
            Go to Twiggy
          </ButtonLink>
        )}
      </div>
    );
  }
  if (!approval) return <p className="text-muted">Loading the order…</p>;
  if (approval.state === "ordered") {
    return (
      <>
        <PageHeading title="This is already ordered" lede="There is nothing left to approve." />
        <ButtonLink to={approval.order_id ? `/orders/${approval.order_id}` : "/orders"}>See the order</ButtonLink>
      </>
    );
  }
  return (
    <>
      <div role="status">
        {approval.state === "approved" ? (
          <PageHeading
            title="Approved"
            lede={`Now tell your assistant you've approved it, and it will place the order. This is good until ${until(approval)}.`}
          />
        ) : (
          <PageHeading
            title="Approve this order?"
            lede={`Your assistant wants to place it for you. This is good until ${until(approval)}.`}
          />
        )}
      </div>
      {approval.order_preview && <OrderDetails preview={approval.order_preview} />}
      {approval.state === "waiting" && (
        <div className="mt-6 grid gap-5">
          {warnings.map((text) => (
            <InfoNote key={text}>{text}</InfoNote>
          ))}
          <FormError>{error}</FormError>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
            <Button busy={busy} onClick={() => void approve()}>
              Approve order
            </Button>
            <p className="min-w-0 flex-1 basis-56 text-muted">Not right? Close this page, and nothing is ordered.</p>
          </div>
        </div>
      )}
    </>
  );
}

function until(approval: Approval): string {
  return TIME.format(new Date(approval.expires_at));
}

function OrderDetails({ preview }: { preview: OrderPreview }) {
  const { restaurant, deliver_to: to, bill, lines, eta_minutes } = preview;
  return (
    <section aria-label="The order" className="grid gap-5">
      <div>
        <h2 className="title-section">{restaurant.name}</h2>
        <p className="mt-1 text-muted">
          To {to.label}, {to.line}, {to.city}. About {eta_minutes} min.
        </p>
      </div>
      <BillLines lines={lines} />
      <BillTotal delivery={bill.delivery_fee} total={bill.total} totalTestId="approve-total" />
    </section>
  );
}
