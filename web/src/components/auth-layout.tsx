import type { ReactNode } from "react";
import { BrandMark, Wordmark } from "./ui/brand";

/** Login, sign-up and onboarding: the pitch on leaf green, the form on steel. */
export function AuthLayout({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <aside className="relative flex flex-col justify-between gap-10 overflow-hidden bg-leaf px-6 py-8 text-paper sm:px-10 lg:min-h-dvh lg:px-14 lg:py-12">
        <div className="flex items-center gap-3">
          <BrandMark size={36} />
          <Wordmark tone="paper" />
        </div>
        <div className="max-w-[30rem]">
          <p className="display text-3xl text-paper sm:text-4xl">
            Dinner, ordered from the assistant you already use.
          </p>
          <p className="mt-6 max-w-[34ch] text-base text-paper/80 lg:text-lg">
            Connect Twiggy to Claude, Cursor or any MCP client, or chat with Genie here. Your diet and
            allergies come with every order.
          </p>
        </div>
        <p className="relative z-10 hidden max-w-[22rem] text-sm text-paper/65 lg:block">
          Delivering in Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune.
        </p>
        <Sprig />
      </aside>
      <main className="flex items-start justify-center px-6 py-10 sm:px-10 lg:items-center lg:py-16">
        <div className={`w-full ${wide ? "max-w-[36rem]" : "max-w-[26rem]"}`}>{children}</div>
      </main>
    </div>
  );
}

/** A large, faint sprig bleeding off the panel's corner. */
function Sprig() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 32 32"
      className="pointer-events-none absolute -right-28 -bottom-24 hidden size-[24rem] text-turmeric/15 lg:block"
    >
      <path
        d="M9 24c4-1 7-4 8.5-9M17.5 15c1-3 3.5-5.5 6.5-6.5-1 3-3.5 5.5-6.5 6.5Zm-2.2 3.2c-2.3-.4-4.3-2-5.3-4.2 2.3.4 4.3 2 5.3 4.2Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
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
