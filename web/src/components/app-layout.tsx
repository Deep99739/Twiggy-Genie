import { type LucideIcon, MessageSquare, ReceiptText, SlidersHorizontal, Store } from "lucide-react";
import type { ReactNode } from "react";
import { Link, Outlet, useLocation } from "react-router";
import { LiveProvider } from "../lib/live";
import { useTitle } from "../lib/title";
import { Wordmark } from "./ui/brand";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Pages reached from this one, which keep it marked as current. */
  also?: readonly string[];
}

const NAV: readonly NavItem[] = [
  { to: "/chat", label: "Order", icon: MessageSquare },
  { to: "/restaurants", label: "Restaurants", icon: Store },
  { to: "/orders", label: "Orders", icon: ReceiptText },
  { to: "/settings", label: "Settings", icon: SlidersHorizontal, also: ["/connect", "/safety"] },
];

function isHere({ to, also = [] }: NavItem, pathname: string): boolean {
  return [to, ...also].some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

/** Signed-in pages: a top bar on wide screens; on phones the links sit along the bottom. */
export function AppLayout() {
  const { pathname } = useLocation();
  return (
    <div className="flex min-h-dvh flex-col">
      <SkipLink />
      <header className="wrap flex h-18 shrink-0 items-center justify-between">
        <Wordmark />
        <nav
          aria-label="Main"
          className="max-nav:fixed max-nav:inset-x-0 max-nav:bottom-0 max-nav:z-20 max-nav:border-t max-nav:border-line max-nav:bg-canvas max-nav:px-2 max-nav:pt-1.5 max-nav:pb-[calc(0.375rem+env(safe-area-inset-bottom))]"
        >
          <ul className="flex gap-1">
            {NAV.map((item) => (
              <li key={item.to} className="max-nav:flex-1">
                <Link
                  to={item.to}
                  aria-current={isHere(item, pathname) ? "page" : undefined}
                  className="flex min-h-11 items-center gap-2 rounded-full px-4 font-medium text-muted transition-colors duration-150 hover:text-ink aria-[current=page]:bg-cream aria-[current=page]:text-ink max-nav:min-h-12 max-nav:flex-col max-nav:justify-center max-nav:gap-0.5 max-nav:rounded-2xl max-nav:px-1 max-nav:text-xs"
                >
                  <item.icon aria-hidden="true" size={20} strokeWidth={1.75} />
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </header>
      <main id="main" tabIndex={-1} className="flex min-w-0 flex-1 flex-col outline-none max-nav:pb-[calc(4rem+env(safe-area-inset-bottom))]">
        <LiveProvider>
          <Outlet />
        </LiveProvider>
      </main>
    </div>
  );
}

export function SkipLink() {
  return (
    <a
      href="#main"
      className="sr-only focus:not-sr-only focus:absolute focus:top-3 focus:left-3 focus:z-50 focus:rounded-control focus:bg-ink focus:px-4 focus:py-2 focus:text-canvas"
    >
      Skip to content
    </a>
  );
}

/** The heading block an inside page opens with. */
export function PageHeading({ title, lede, children }: { title: string; lede?: ReactNode; children?: ReactNode }) {
  useTitle(title);
  return (
    <div className="mb-8 flex items-end justify-between gap-6">
      <div className="min-w-0">
        <h1 className="title-page">{title}</h1>
        {lede && <p className="mt-2 max-w-[40rem] text-muted">{lede}</p>}
      </div>
      {children}
    </div>
  );
}
