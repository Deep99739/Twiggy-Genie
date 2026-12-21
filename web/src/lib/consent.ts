// The OAuth consent page's calls (twiggy/api/oauth.py): read the pending request, then
// approve or deny it with a JSON POST and follow the returned `redirect_to`. They need the
// session cookie and the consent cookie /oauth/authorize set in this browser.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";

export interface ConsentRequest {
  /** As the app reported it at registration: never proof of who it is. */
  client_name: string;
  redirect_uri: string;
  redirect_host: string;
  loopback: boolean;
  can: string | string[];
  expires_at: string;
}

export type ConsentFailure =
  | { kind: "mismatch" }
  | { kind: "gone"; message: string }
  | { kind: "signed_out" }
  | { kind: "error"; message: string };

export type ConsentState = { kind: "loading" } | { kind: "ready"; request: ConsentRequest } | ConsentFailure;

const UNREACHABLE = "Couldn't reach Twiggy. Try again.";

/** Where the browser goes after an answer: the host, or for a loopback redirect, a
 * program on this computer (with its port when the address names one). */
export function destinationText(request: Pick<ConsentRequest, "redirect_uri" | "redirect_host" | "loopback">): string {
  if (!request.loopback) return request.redirect_host;
  let port = "";
  try {
    port = new URL(request.redirect_uri).port;
  } catch {
    port = "";
  }
  return port ? `a program on this computer, port ${port}` : "a program on this computer";
}

/** The server's capability sentence ("a, b, and c") as items; a list is taken as it is. */
export function capabilityList(can: unknown): string[] {
  const items = Array.isArray(can)
    ? can.filter((c): c is string => typeof c === "string")
    : typeof can === "string"
      ? can.split(/,\s*(?:and\s+)?|\s+and\s+/)
      : [];
  return items.map((c) => c.trim()).filter((c) => c !== "");
}

export function consentFailure(e: unknown): ConsentFailure {
  if (!(e instanceof ApiError)) return { kind: "error", message: UNREACHABLE };
  if (e.code === "consent_mismatch") return { kind: "mismatch" };
  if (e.status === 401) return { kind: "signed_out" };
  if (e.status === 404) return { kind: "gone", message: e.message };
  return { kind: "error", message: e.message };
}

function requestPath(handle: string): string {
  return `/api/oauth/requests/${encodeURIComponent(handle)}`;
}

/** The pending request for `handle`, and the two answers. An answer sends the browser on
 * to the app (`go`), so the page never shows a stale "approved" state. */
export function useConsent(handle: string, go: (url: string) => void) {
  const [state, setState] = useState<ConsentState>({ kind: "loading" });
  const [answering, setAnswering] = useState<"approve" | "deny" | null>(null);
  const [answerError, setAnswerError] = useState<string | null>(null);
  const inFlight = useRef(false);

  useEffect(() => {
    let live = true;
    if (!handle) {
      setState({ kind: "gone", message: "This sign-in link is incomplete. Start again from your app." });
      return;
    }
    setState({ kind: "loading" });
    api<ConsentRequest>(requestPath(handle))
      .then((request) => live && setState({ kind: "ready", request }))
      .catch((e: unknown) => live && setState(consentFailure(e)));
    return () => {
      live = false;
    };
  }, [handle]);

  const answer = useCallback(
    async (choice: "approve" | "deny") => {
      if (inFlight.current) return;
      inFlight.current = true;
      setAnswering(choice);
      setAnswerError(null);
      try {
        const { redirect_to } = await api<{ redirect_to: string }>(`${requestPath(handle)}/${choice}`, {
          method: "POST",
          body: {},
        });
        go(redirect_to);
        return; // leaving the page: stay disabled
      } catch (e) {
        const failure = consentFailure(e);
        if (failure.kind === "error") setAnswerError(failure.message);
        else setState(failure);
      }
      inFlight.current = false;
      setAnswering(null);
    },
    [handle, go],
  );

  return { state, answering, answerError, approve: () => answer("approve"), deny: () => answer("deny") };
}
