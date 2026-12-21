import type { ReactNode } from "react";
import { BrandMark, Wordmark } from "./ui/brand";

/** Login, sign-up and onboarding: a short pitch panel beside the form. */
export function AuthLayout({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <aside className="relative flex flex-col justify-between gap-10 overflow-hidden bg-primary px-6 py-8 text-surface sm:px-10 lg:min-h-dvh lg:px-14 lg:py-12">
        <div className="flex items-center gap-3">
          <BrandMark size={36} />
          <Wordmark tone="surface" />
        </div>
        <div className="max-w-[30rem]">
          <p className="display text-3xl text-surface sm:text-4xl">
            Dinner, ordered from the assistant you already use.
          </p>
          <p className="mt-6 max-w-[34ch] text-base text-surface/80 lg:text-lg">
            Connect Twiggy to Claude, Cursor or any MCP client, or chat with Genie here. Your diet and
            allergies come with every order.
          </p>
        </div>
        <p className="relative z-10 hidden max-w-[22rem] text-sm text-surface/65 lg:block">
          Delivering in Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune.
        </p>
      </aside>
      <main className="flex items-start justify-center px-6 py-10 sm:px-10 lg:items-center lg:py-16">
        <div className={`w-full ${wide ? "max-w-[36rem]" : "max-w-[26rem]"}`}>{children}</div>
      </main>
    </div>
  );
}

export function AuthHeading({ title, lede }: { title: string; lede?: ReactNode }) {
  return (
    <div className="mb-8">
      <h1 className="display text-2xl sm:text-3xl">{title}</h1>
      {lede && <p className="mt-3 text-base text-muted">{lede}</p>}
    </div>
  );
}
