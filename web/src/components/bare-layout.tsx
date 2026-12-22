import type { ReactNode } from "react";
import { Plate } from "./ui/plate";
import { SkipLink } from "./app-layout";
import { Wordmark } from "./ui/brand";

/** Pages with the logo and no menu: signing in, setting up, approving an app, a lost link. */
export function BareLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <SkipLink />
      <header className="wrap flex h-18 shrink-0 items-center">
        <Wordmark />
      </header>
      <main id="main" tabIndex={-1} className="flex flex-1 flex-col outline-none">
        {children}
      </main>
    </div>
  );
}

/** Log in and sign up: the form, beside one plate of food. */
export function PlateLayout({ dish, tone, children }: { dish: string; tone: "tomato" | "gold"; children: ReactNode }) {
  return (
    <BareLayout>
      <div className="wrap grid flex-1 content-start gap-6 pt-6 pb-16 nav:grid-cols-[minmax(0,25rem)_minmax(0,1fr)] nav:content-stretch nav:items-center nav:gap-[clamp(3rem,8vw,8rem)] nav:pt-0 nav:pb-18">
        <div>{children}</div>
        <div
          aria-hidden="true"
          className={`relative hidden min-h-[35rem] self-stretch overflow-clip rounded-[2rem] nav:block ${tone === "tomato" ? "bg-tomato" : "bg-gold"}`}
        >
          <Plate
            name={dish}
            size="large"
            className="absolute top-1/2 left-1/2 aspect-square h-auto w-[min(86%,38rem)] -translate-1/2 drop-shadow-[0_20px_26px_#2a0d0a4d]"
          />
        </div>
      </div>
    </BareLayout>
  );
}
