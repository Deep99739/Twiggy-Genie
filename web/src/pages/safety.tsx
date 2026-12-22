import { PageHeading } from "../components/app-layout";
import { SettingsCard, SettingsFrame } from "../components/settings-frame";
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
    <SettingsFrame>
      <PageHeading
        title="Safety"
        lede="What Twiggy refused on your behalf, and the restaurant text it removed before any assistant could read it."
      />
      {error && <LoadError onRetry={reload}>{error}</LoadError>}
      {!report && !error && <p className="card text-muted">Loading…</p>}
      {report && (
        <div className="grid gap-5">
          <SettingsCard id="stopped" title="What Twiggy stopped for you" about={blockedSummary(report.totals)}>
            {report.blocked.length > 0 && (
              <ol className="-my-4">
                {report.blocked.map((b, i) => (
                  <li key={`${b.at}-${i}`} className="border-t border-line py-4 first:border-t-0">
                    <p>{b.detail}</p>
                    <p className="text-[0.9375rem] text-muted">
                      <time dateTime={b.at}>{when(b.at)}</time>
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </SettingsCard>
          <SettingsCard
            id="removed"
            title="Restaurant text we removed"
            about="These restaurants' descriptions held instructions aimed at AI assistants. Twiggy takes them out before any assistant sees the text."
          >
            <ul className="-my-5">
              {report.flagged_restaurants.map((r) => (
                <li key={r.id} className="border-t border-line py-5 first:border-t-0">
                  <h3 className="title-row">
                    {r.name}, {r.city}
                  </h3>
                  <p className="text-muted">{reasonsText(r.reasons)}</p>
                  {/* The removed text is the injection itself: plain text only, never markup. */}
                  {(r.removed_text ?? []).map((text, i) => (
                    <p key={i} className="mt-3 rounded-control bg-soft px-4 py-3 text-[0.9375rem] wrap-anywhere">
                      <s className="decoration-danger/60">{text}</s>
                    </p>
                  ))}
                </li>
              ))}
            </ul>
          </SettingsCard>
        </div>
      )}
    </SettingsFrame>
  );
}
