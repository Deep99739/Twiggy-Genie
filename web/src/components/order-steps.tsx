import { Check } from "lucide-react";
import type { Order } from "../lib/genie-types";
import { stepTimes } from "../lib/order-page";
import { STEPS, progress } from "../lib/status-lines";

/** The five steps of a delivery: done, happening now, and still to come. */
export function OrderSteps({ order, roomy = false }: { order: Order; roomy?: boolean }) {
  const reached = progress(order.status);
  const times = stepTimes(order.timeline);
  return (
    <div role="group" aria-label="Order progress">
      <ol>
        {STEPS.map(({ status, label }, i) => {
          const now = i === reached && status !== "DELIVERED";
          const done = i <= reached && !now;
          const time = times.get(status);
          return (
            <li
              key={status}
              aria-label={[label, i <= reached ? "reached" : "not yet", time].filter(Boolean).join(", ")}
              aria-current={now ? "step" : undefined}
              className={`relative grid grid-cols-[1.5rem_1fr_auto] items-center gap-4 not-last:after:absolute not-last:after:left-[0.71875rem] not-last:after:w-px not-last:after:bg-line-strong ${
                roomy
                  ? "min-h-15 not-last:after:top-[2.625rem] not-last:after:h-9"
                  : "min-h-11 not-last:after:top-[2.125rem] not-last:after:h-5"
              } ${done || now ? "" : "text-muted"} ${now ? "font-semibold" : ""}`}
            >
              <span
                className={`grid size-6 place-items-center rounded-full transition-colors duration-200 ${
                  done ? "bg-ink text-canvas" : now ? "border-[7px] border-tomato" : "border border-line-strong"
                }`}
              >
                {done && <Check aria-hidden="true" size={13} strokeWidth={2.5} />}
              </span>
              <span>{label}</span>
              <span className="tabular font-normal text-muted">{time}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
