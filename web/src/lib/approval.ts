// Approving an assistant's order on Twiggy (/approve/<confirmation id>), and the setting that
// asks for it. The server decides what may be approved; this puts its answers in words.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, errorMessage } from "./api";
import { buyerWarnings } from "./buyer-warnings";
import type { OrderPreview } from "./genie-types";
import type { Message, Profile, ProfileEnvelope } from "./types";

export interface Approval {
  confirmation_id: string;
  state: "waiting" | "approved" | "ordered";
  expires_at: string;
  /** Null once it is ordered: the order's own page has it. */
  order_preview: OrderPreview | null;
  order_id: string | null;
}

interface ApprovalEnvelope {
  ok: true;
  approval: Approval;
  messages: Message[];
}

/** Why there is nothing to approve: what to call it, and what to do now. */
export interface ApprovalProblem {
  title: string;
  text: string;
  /** Asking again may help: nothing is wrong with the order itself. */
  retry: boolean;
}

const ASK_AGAIN = "Ask your assistant for a new preview and approve that one.";

const PROBLEMS: Record<string, Omit<ApprovalProblem, "retry">> = {
  not_found: {
    title: "Nothing to approve here",
    text: "This link may be mistyped, or it may belong to another account.",
  },
  confirmation_expired: { title: "This order has expired", text: `A preview is good for ten minutes. ${ASK_AGAIN}` },
  confirmation_superseded: { title: "There is a newer preview", text: `This one was replaced. ${ASK_AGAIN}` },
  quote_stale: { title: "This order has changed", text: `The cart, prices or address are different now. ${ASK_AGAIN}` },
  restaurant_closed: { title: "The restaurant has closed", text: "It can't take this order now." },
  allergen_conflict: {
    title: "This no longer fits you",
    text: "Something in this order goes against your diet or allergies, so it can't be approved.",
  },
  diet_conflict: {
    title: "This no longer fits you",
    text: "Something in this order goes against your diet or allergies, so it can't be approved.",
  },
  over_spend_limit: {
    title: "Above your spend limit",
    text: "This total is above your agent spend limit. You can change the limit in Settings.",
  },
  cart_limit_exceeded: { title: "Above the order limit", text: "This total is more than Twiggy takes in one order." },
};

export function approvalProblem(error: unknown): ApprovalProblem {
  const known = error instanceof ApiError ? PROBLEMS[error.code] : undefined;
  if (known) return { ...known, retry: false };
  return { title: "Couldn't load this order", text: errorMessage(error, "Try again in a moment."), retry: true };
}

function approvalPath(id: string): string {
  return `/api/v1/approvals/${encodeURIComponent(id)}`;
}

export function loadApproval(id: string): Promise<ApprovalEnvelope> {
  return api<ApprovalEnvelope>(approvalPath(id));
}

export function sendApproval(id: string): Promise<ApprovalEnvelope> {
  return api<ApprovalEnvelope>(approvalPath(id), { method: "POST", body: {} });
}

/** One order waiting for a yes, and the yes. */
export function useApproval(id: string) {
  const [approval, setApproval] = useState<Approval | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [problem, setProblem] = useState<ApprovalProblem | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  const show = useCallback((answer: ApprovalEnvelope) => {
    setApproval(answer.approval);
    setWarnings(buyerWarnings(answer.messages));
    setProblem(null);
  }, []);

  const load = useCallback(async () => {
    setProblem(null);
    try {
      show(await loadApproval(id));
    } catch (e) {
      setProblem(approvalProblem(e));
    }
  }, [id, show]);

  useEffect(() => {
    void load();
  }, [load]);

  const approve = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      show(await sendApproval(id));
    } catch (e) {
      const why = approvalProblem(e);
      if (why.retry) setError(why.text);
      else setProblem(why);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }, [id, show]);

  return { approval, warnings, problem, error, busy, approve, reload: load };
}

/** Turn "approve on Twiggy" on or off; the saved profile. */
export async function setApproveOnSite(on: boolean): Promise<Profile> {
  return (await api<ProfileEnvelope>("/api/v1/profile", { method: "PATCH", body: { approve_on_site: on } })).profile;
}

/** Settings → Approve orders on Twiggy: the switch, saved at once. */
export function useApproveSetting(profile: Profile, onSaved: (profile: Profile) => void) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function toggle() {
    setSaving(true);
    setError(null);
    try {
      onSaved(await setApproveOnSite(!profile.approve_on_site));
    } catch (e) {
      setError(errorMessage(e, "Couldn't save that."));
    } finally {
      setSaving(false);
    }
  }

  return { on: profile.approve_on_site, saving, error, toggle };
}
