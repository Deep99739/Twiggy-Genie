import type { ReactNode } from "react";
import { PageHeading } from "../components/app-layout";
import { Button } from "../components/ui/button";
import { FormError } from "../components/ui/notice";
import { blockedSummary, reasonText, useSafety } from "../lib/safety";

const WHEN = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });

function when(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : WHEN.format(date);
}

export function SafetyPage() {
  const { report, error, reload } = useSafety();

  return (
    <div className="max-w-[48rem]">
      <PageHeading
        title="Safety"
        lede="What Twiggy refused on your behalf, and the restaurant text it removed before any assistant could read it."
      />
      {error && (
        <div className="mb-6 flex flex-col items-start gap-3">
          <FormError>{error}</FormError>
          <Button variant="secondary" onClick={reload}>
            Try again
          </Button>
        </div>
      )}
      {!report && !error && <p className="text-sm text-muted">Loading…</p>}
      {report && (
        <>
          <Section id="stopped" title="What Twiggy stopped for you">
            <p className="text-sm text-muted">{blockedSummary(report.totals)}</p>
            {report.blocked.length > 0 && (
              <ol className="flex flex-col gap-2">
                {report.blocked.map((b, i) => (
                  <li key={`${b.at}-${i}`} className="text-sm">
                    <p>{b.detail}</p>
                    <p className="text-xs text-muted">
                      <time dateTime={b.at}>{when(b.at)}</time>
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </Section>
          <Section id="removed" title="Restaurant text we removed">
            <p className="text-sm text-muted">
              These restaurants' descriptions held instructions aimed at AI assistants. Twiggy strips them before any
              assistant sees the text.
            </p>
            <ul className="flex flex-col gap-4">
              {report.flagged_restaurants.map((r) => (
                <li key={r.id} className="text-sm">
                  <p className="font-semibold">
                    {r.name} <span className="font-normal text-muted">· {r.city}</span>
                  </p>
                  <p className="text-muted">{r.reasons.map(reasonText).join(" · ")}</p>
                  {/* The removed text is the injection itself: plain text only, never markup. */}
                  {(r.removed_text ?? []).map((text, i) => (
                    <p key={i}>
                      <s>{text}</s>
                    </p>
                  ))}
                </li>
              ))}
            </ul>
          </Section>
        </>
      )}
    </div>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={`${id}-title`} className="flex flex-col gap-3 border-t border-line py-8 first-of-type:border-t-0">
      <h2 id={`${id}-title`} className="text-lg font-bold">
        {title}
      </h2>
      {children}
    </section>
  );
}
