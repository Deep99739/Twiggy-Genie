import { useCallback } from "react";
import { Link, useSearchParams } from "react-router";
import { AuthHeading } from "../components/auth-layout";
import { Button } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { capabilityList, destinationText, useConsent } from "../lib/consent";

const MISMATCH = "This sign-in was started in a different browser. Start again from your app.";

/** The OAuth consent page: /authorize?request=<handle>, reached from /oauth/authorize. */
export function AuthorizePage() {
  const [params] = useSearchParams();
  const go = useCallback((url: string) => window.location.assign(url), []);
  const { state, answering, answerError, approve, deny } = useConsent(params.get("request") ?? "", go);

  if (state.kind === "loading") return <p className="text-sm text-muted">Loading the request…</p>;
  if (state.kind !== "ready") {
    const message =
      state.kind === "mismatch"
        ? MISMATCH
        : state.kind === "signed_out"
          ? "Log in to answer this request."
          : state.message;
    return (
      <>
        <AuthHeading title="Can't answer this sign-in" />
        <p role="alert" className="text-base">
          {message}
        </p>
        <p className="mt-6 text-sm">
          <Link to="/chat" className="font-semibold text-primary underline">
            Go to Twiggy
          </Link>
        </p>
      </>
    );
  }

  const { request } = state;
  const busy = answering !== null;
  return (
    <>
      <AuthHeading title="Connect an app to your Twiggy account?" />
      <dl className="flex flex-col gap-4 text-base">
        <div>
          <dt className="text-sm text-muted">App name (as reported by the app)</dt>
          <dd className="font-semibold">{request.client_name}</dd>
        </div>
        <div>
          <dt className="text-sm text-muted">Where you go next</dt>
          <dd className="text-lg font-bold">
            After you approve, you'll be sent to {destinationText(request)}
          </dd>
        </div>
      </dl>
      <h2 id="can-title" className="mt-6 text-sm font-semibold">
        It will be able to
      </h2>
      <ul aria-labelledby="can-title" className="mt-2 list-disc pl-5 text-base">
        {capabilityList(request.can).map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <p className="mt-6 rounded-control border border-danger/30 bg-danger-soft px-3.5 py-2.5 text-sm font-semibold">
        Only approve if you just started connecting from Claude yourself.
      </p>
      <FormError>{answerError}</FormError>
      <div className="mt-6 flex gap-3">
        <Button onClick={approve} busy={answering === "approve"} disabled={busy}>
          Approve
        </Button>
        <Button variant="secondary" onClick={deny} busy={answering === "deny"} disabled={busy}>
          Deny
        </Button>
      </div>
    </>
  );
}
