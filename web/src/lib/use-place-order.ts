// The Confirm button's logic: place a shown preview over REST, with the server's second
// confirmation above ₹2,000 or the budget. The server decides every step; this only
// follows its answers.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";
import type { AckReason, Order, PreviewData, PreviewLimit, PreviewStage } from "./genie-types";
import { formatRupees } from "./profile";
import type { ProfileEnvelope } from "./types";

const REASK_THRESHOLD = 2000;
/** The second-step button ignores clicks this long after it appears, so the second click
 * of a fast double click on Confirm cannot land on it and skip the deliberate step. */
export const ACK_DELAY_MS = 600;
const STALE_CODES = new Set([
  "quote_stale",
  "confirmation_expired",
  "confirmation_superseded",
  "confirmation_invalid",
  "budget_ack_mismatch",
]);

// The server's messages are written for an agent ("call place_order again ..."), so the
// card says these in its own words.
const NOT_ORDERED = "so nothing was ordered.";
const FAILURES: Record<string, string> = {
  restaurant_closed: `The restaurant has just closed, ${NOT_ORDERED}`,
  allergen_conflict: `Something in your cart no longer fits your diet or allergies, ${NOT_ORDERED}`,
  diet_conflict: `Something in your cart no longer fits your diet or allergies, ${NOT_ORDERED}`,
  cart_limit_exceeded: `The total is above the order limit, ${NOT_ORDERED}`,
};

function failureText(e: ApiError): string {
  if (e.status === 0 || e.status === 429 || e.status >= 500) return e.message;
  return FAILURES[e.code] ?? `Couldn't place this order, ${NOT_ORDERED} Try again.`;
}

export type ConfirmStep =
  | { kind: "confirm" }
  | { kind: "acknowledge"; total: number; reasons: AckReason[] }
  | { kind: "stale" }
  | { kind: "placed" };

/** The limit a total is above, as the server's own re-ask names it: the lower one. */
export function limitText(reasons: AckReason[], budget: number | null): string {
  const byBudget =
    reasons.includes("above_profile_budget") &&
    (!reasons.includes("above_2000") || budget === null || budget < REASK_THRESHOLD);
  if (!byBudget) return formatRupees(REASK_THRESHOLD);
  return budget === null ? "your budget" : `your ${formatRupees(budget)} budget`;
}

function isReasons(value: unknown): value is AckReason[] {
  return Array.isArray(value) && value.every((r) => typeof r === "string");
}

/** The acknowledge step a `confirm_again` card opens with: the server's placement-time
 * reasons and budget when the preview event carries `limit`, else the card's own reasons
 * (and the budget, if needed, is read from the profile). */
export function ackStart(preview: PreviewData, limit: PreviewLimit | undefined): { reasons: AckReason[]; budget: number | null } {
  const reasons = isReasons(limit?.reasons) ? limit.reasons : preview.acknowledgment_reasons;
  const budget = typeof limit?.budget === "number" ? limit.budget : null;
  return { reasons, budget };
}

function ackDetails(body: unknown): { total?: number; reasons?: AckReason[] } {
  const error = (body as { error?: { details?: { total?: unknown; reasons?: unknown } } } | null)?.error;
  const total = error?.details?.total;
  const reasons = error?.details?.reasons;
  return {
    total: typeof total === "number" ? total : undefined,
    reasons: Array.isArray(reasons) ? (reasons.filter((r) => typeof r === "string") as AckReason[]) : undefined,
  };
}

export function usePlaceOrder(
  preview: PreviewData,
  stage: PreviewStage,
  onPlaced: (order: Order) => void,
  limit?: PreviewLimit,
) {
  const total = preview.order_preview.bill.total;
  const [start] = useState(() => ackStart(preview, limit));
  const [step, setStep] = useState<ConfirmStep>(() =>
    stage === "confirm_again" ? { kind: "acknowledge", total, reasons: start.reasons } : { kind: "confirm" },
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [budget, setBudget] = useState<number | null>(start.budget);
  const inFlight = useRef(false);
  // The acknowledge button: disabled for ACK_DELAY_MS after it appears, and then it
  // acts only on a click that began on it (a pointerdown or key press after the delay).
  const [ackReady, setAckReady] = useState(false);
  const ackShownAt = useRef(performance.now());
  const ackArmed = useRef(false);

  useEffect(() => {
    if (step.kind !== "acknowledge") return;
    const wait = Math.max(0, ACK_DELAY_MS - (performance.now() - ackShownAt.current));
    const timer = setTimeout(() => setAckReady(true), wait);
    return () => clearTimeout(timer);
  }, [step]);

  const needsBudget = step.kind === "acknowledge" && step.reasons.includes("above_profile_budget") && budget === null;
  useEffect(() => {
    if (!needsBudget) return;
    let live = true;
    api<ProfileEnvelope>("/api/v1/profile")
      .then((r) => live && setBudget(r.profile.budget))
      .catch(() => undefined); // "your budget" without the amount
    return () => {
      live = false;
    };
  }, [needsBudget]);

  const place = useCallback(async () => {
    if (inFlight.current) return; // disabled from the first click until the request settles
    inFlight.current = true;
    setBusy(true);
    setError(null);
    const body =
      step.kind === "acknowledge"
        ? { confirmation_id: preview.confirmation_id, acknowledged_total: step.total }
        : { confirmation_id: preview.confirmation_id };
    try {
      const placed = await api<{ order: Order }>("/api/v1/orders", { method: "POST", body });
      setStep({ kind: "placed" });
      onPlaced(placed.order);
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      if (e.code === "budget_ack_required") {
        const details = ackDetails(e.body);
        ackShownAt.current = performance.now();
        ackArmed.current = false;
        setAckReady(false);
        setStep({
          kind: "acknowledge",
          total: details.total ?? total,
          reasons: details.reasons ?? preview.acknowledgment_reasons,
        });
      } else if (STALE_CODES.has(e.code)) {
        setStep({ kind: "stale" });
      } else {
        setError(failureText(e));
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }, [step, preview, total, onPlaced]);

  const question =
    step.kind === "acknowledge"
      ? `This is ${formatRupees(step.total)}, above ${limitText(step.reasons, budget)}. Place the order for ${formatRupees(step.total)}?`
      : null;

  const arm = useCallback(() => {
    if (performance.now() - ackShownAt.current >= ACK_DELAY_MS) ackArmed.current = true;
  }, []);

  /** Props for the acknowledge button; spread them onto it in place of onClick. */
  const ackButton = {
    ready: ackReady,
    onPointerDown: arm,
    onKeyDown: (e: { key: string }) => {
      if (e.key === "Enter" || e.key === " ") arm();
    },
    onClick: (e: { detail: number }) => {
      // Acts on a click that began on this button after the delay, or on a bare
      // activation (detail 0: a screen reader's default action, voice control) after
      // the delay. A real mouse click has detail >= 1, so the second click of a double
      // click on Confirm is never taken, whenever it lands.
      const ready = performance.now() - ackShownAt.current >= ACK_DELAY_MS;
      if (!ackArmed.current && !(e.detail === 0 && ready)) return;
      ackArmed.current = false;
      void place();
    },
  };

  return { step, busy, error, place, question, ackButton };
}
