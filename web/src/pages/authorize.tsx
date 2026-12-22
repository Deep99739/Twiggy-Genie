import { useCallback } from "react";
import { useSearchParams } from "react-router";
import { PageHeading } from "../components/app-layout";
import { Button, ButtonLink } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { type ConsentRequest, capabilityList, destinationText, useConsent } from "../lib/consent";

const MISMATCH = "This sign-in was started in a different browser. Start again from your app.";

/** The OAuth consent page: /authorize?request=<handle>, reached from /oauth/authorize. */
export function AuthorizePage() {
  const [params] = useSearchParams();
  const go = useCallback((url: string) => window.location.assign(url), []);
  const { state, answering, answerError, approve, deny } = useConsent(params.get("request") ?? "", go);
  const busy = answering !== null;

  return (
    <div className="wrap max-w-[42rem] pt-6 pb-20 nav:pt-14">
      <div className="card nav:p-9">
      {state.kind === "loading" && <p className="text-muted">Loading the request…</p>}
      {state.kind === "ready" && (
        <>
          <PageHeading title="Connect an app to your Twiggy account?" />
          <RequestDetails request={state.request} />
          <p className="mt-8 rounded-control bg-warn-soft px-4 py-3 font-semibold">
            Only approve if you just started connecting from Claude yourself.
          </p>
          <div className="mt-6 grid gap-6">
            <FormError>{answerError}</FormError>
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={approve} busy={answering === "approve"} disabled={busy}>
                Approve
              </Button>
              <Button variant="secondary" className="min-h-[3.125rem]" onClick={deny} busy={answering === "deny"} disabled={busy}>
                Deny
              </Button>
            </div>
          </div>
        </>
      )}
      {state.kind !== "loading" && state.kind !== "ready" && (
        <>
          <PageHeading title="Can't answer this sign-in" />
          <p role="alert" className="mb-8">
            {state.kind === "mismatch"
              ? MISMATCH
              : state.kind === "signed_out"
                ? "Log in to answer this request."
                : state.message}
          </p>
          <ButtonLink to="/chat">Go to Twiggy</ButtonLink>
        </>
      )}
      </div>
    </div>
  );
}

function RequestDetails({ request }: { request: ConsentRequest }) {
  return (
    <>
      <dl className="grid gap-5 border-y border-line py-6">
        <div>
          <dt className="text-muted">App name (as reported by the app)</dt>
          <dd className="title-section">{request.client_name}</dd>
        </div>
        <div>
          <dt className="text-muted">Where you go next</dt>
          <dd className="font-semibold">After you approve, you'll be sent to {destinationText(request)}</dd>
        </div>
      </dl>
      <div className="mt-8 grid gap-8 sm:grid-cols-[1.4fr_1fr]">
        <div>
          <h2 id="can-title" className="title-row">
            It will be able to
          </h2>
          <ul aria-labelledby="can-title" className="mt-2 list-disc space-y-1 pl-5 marker:text-muted">
            {capabilityList(request.can).map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
        <div>
          <h2 className="title-row">It won't be able to</h2>
          <p className="mt-2">Change your diet or allergies</p>
        </div>
      </div>
    </>
  );
}
