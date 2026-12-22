import type { ReactNode } from "react";
import { SHOWCASE } from "../lib/showcase";
import { formatRupees } from "../lib/profile";
import { SkipLink } from "./app-layout";
import { Plate } from "./ui/plate";
import { Wordmark } from "./ui/brand";

/** Pages with the logo and no menu: signing in, setting up, approving an app, a lost link. */
export function BareLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col bg-page">
      <SkipLink />
      <header className="shrink-0 border-b border-line bg-canvas">
        <div className="wrap flex h-16 items-center">
          <Wordmark />
        </div>
      </header>
      <main id="main" tabIndex={-1} className="flex flex-1 flex-col outline-none">
        {children}
      </main>
    </div>
  );
}

/** Log in and sign up: the form on the left; on the right what Twiggy is for, as one real
 * dish from the catalogue and the words that find it. */
export function PlateLayout({ dish, ask, tone, children }: { dish: string; ask: string; tone: "tomato" | "gold"; children: ReactNode }) {
  const example = SHOWCASE.find((d) => d.name === dish);
  return (
    <div className="grid min-h-dvh nav:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <SkipLink />
      <div className="flex flex-col px-5 pb-12 nav:px-10">
        <header className="flex h-18 items-center">
          <Wordmark />
        </header>
        <main id="main" tabIndex={-1} className="mx-auto flex w-full max-w-[25rem] flex-1 flex-col pt-8 outline-none nav:justify-center nav:pt-0 nav:pb-18">
          {children}
        </main>
      </div>
      <div aria-hidden="true" className="hidden p-3 pl-0 nav:block">
        <div
          className={`sticky top-3 flex h-[calc(100dvh-1.5rem)] min-h-[40rem] flex-col items-center justify-center gap-8 overflow-clip rounded-[1.75rem] p-8 ${tone === "tomato" ? "bg-tomato" : "bg-gold"}`}
        >
          {example && (
            <p className="rounded-[1.25rem_1.25rem_0.375rem_1.25rem] bg-ink px-5 py-3 text-lg font-medium text-canvas">{ask}</p>
          )}
          <Plate name={dish} size="large" className="aspect-square h-auto max-h-[56dvh] w-[min(80%,31rem)] drop-shadow-[0_20px_26px_#2a0d0a4d]" />
          {example && (
            <div className="relative flex w-full max-w-[25rem] items-center justify-between gap-6 rounded-card bg-canvas px-5 py-4">
              <div>
                <p className="font-semibold">{example.name}</p>
                <p className="text-muted">
                  {example.restaurant}, {example.city}
                </p>
              </div>
              <p className="tabular text-lg font-semibold">{formatRupees(example.price)}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
