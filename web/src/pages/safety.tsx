import { PageHeading } from "../components/app-layout";
import { LoadError } from "../components/ui/notice";
import { blockedSummary, reasonsText, useSafety } from "../lib/safety";

const WHEN = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });

function when(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : WHEN.format(date);
}

export function SafetyPage() {
  const { report, error, reload } = useSafety();

  return (
    <div className="wrap max-w-[60rem] pt-8 pb-24 nav:pt-14">
      <PageHeading
        title="Safety"
        lede="What Twiggy refused on your behalf, and the restaurant text it removed before any assistant could read it."
      />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {!report && !error && <p className="text-muted">Loading…</p>}
      {report && (
        <div className="grid gap-14">
          <section aria-labelledby="stopped-title">
            <h2 id="stopped-title" className="title-section">
              What Twiggy stopped for you
            </h2>
            <p className="mt-1 text-muted">{blockedSummary(report.totals)}</p>
            {report.blocked.length > 0 && (
              <ol className="mt-5">
                {report.blocked.map((b, i) => (
                  <li key={`${b.at}-${i}`} className="border-t border-line py-4 last:border-b">
                    <p>{b.detail}</p>
                    <p className="text-muted">
                      <time dateTime={b.at}>{when(b.at)}</time>
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </section>
          <section aria-labelledby="removed-title">
            <h2 id="removed-title" className="title-section">
              Restaurant text we removed
            </h2>
            <p className="mt-1 max-w-[42rem] text-muted">
              These restaurants' descriptions held instructions aimed at AI assistants. Twiggy takes them out before any
              assistant sees the text.
            </p>
            <ul className="mt-5">
              {report.flagged_restaurants.map((r) => (
                <li key={r.id} className="border-t border-line py-5 last:border-b">
                  <h3 className="title-row">
                    {r.name}, {r.city}
                  </h3>
                  <p className="text-muted">{reasonsText(r.reasons)}</p>
                  {/* The removed text is the injection itself: plain text only, never markup. */}
                  {(r.removed_text ?? []).map((text, i) => (
                    <p key={i} className="mt-2 max-w-[42rem] wrap-anywhere">
                      <s className="decoration-danger/60">{text}</s>
                    </p>
                  ))}
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </div>
  );
}
