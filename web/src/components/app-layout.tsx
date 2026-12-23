import { type LucideIcon, MapPin, MessageSquare, ReceiptText, SlidersHorizontal, Store } from "lucide-react";
import type { ReactNode } from "react";
import { Link, Outlet, useLocation, useOutletContext } from "react-router";
import { useAuth } from "../lib/auth";
import { LiveProvider } from "../lib/live";
import { useTitle } from "../lib/title";
import type { Address, Profile } from "../lib/types";
import { useProfile } from "../lib/use-profile";
import { AccountMenu } from "./account-menu";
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

/** What the frame offers its pages: Settings tells it what was saved, so the address in the
 * top bar is never the old one. */
export interface FrameContext {
  /** null until it has loaded. */
  profile: Profile | null;
  profileSaved: (profile: Profile) => void;
}

export function useFrame(): FrameContext {
  return useOutletContext<FrameContext>();
}

/** Signed-in pages: a top bar on wide screens; on phones the links sit along the bottom. */
export function AppLayout() {
  const { pathname } = useLocation();
  const { user } = useAuth();
  const { profile, setProfile } = useProfile();
  // The chat has a column more than other pages; the top bar's edges follow it.
  const wide = pathname === "/chat" || pathname.startsWith("/chat/");
  return (
    <div className="flex min-h-dvh flex-col bg-page">
      <SkipLink />
      <header className="sticky top-0 z-20 shrink-0 border-b border-line bg-canvas">
        <div className={`${wide ? "wrap-wide" : "wrap"} flex h-16 items-center gap-3 nav:gap-6`}>
          <Wordmark />
          {profile?.default_address && <DeliverTo address={profile.default_address} />}
          <nav
            aria-label="Main"
            className="ml-auto max-nav:fixed max-nav:inset-x-0 max-nav:bottom-0 max-nav:z-20 max-nav:border-t max-nav:border-line max-nav:bg-canvas max-nav:px-2 max-nav:pt-1.5 max-nav:pb-[calc(0.375rem+env(safe-area-inset-bottom))]"
          >
            <ul className="flex gap-1">
              {NAV.map((item) => (
                <li key={item.to} className="max-nav:flex-1">
                  <Link
                    to={item.to}
                    aria-current={isHere(item, pathname) ? "page" : undefined}
                    className="flex min-h-11 items-center gap-2 rounded-full px-4 font-medium text-muted transition-colors duration-150 hover:text-ink aria-[current=page]:bg-cream aria-[current=page]:font-semibold aria-[current=page]:text-ink max-nav:min-h-12 max-nav:flex-col max-nav:justify-center max-nav:gap-0.5 max-nav:rounded-2xl max-nav:px-1 max-nav:text-xs"
                  >
                    <item.icon aria-hidden="true" size={18} strokeWidth={1.75} />
                    {item.label}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
          {user && (
            <div className="max-nav:ml-auto">
              <AccountMenu user={user} />
            </div>
          )}
        </div>
      </header>
      <main id="main" tabIndex={-1} className="flex min-w-0 flex-1 flex-col outline-none max-nav:pb-[calc(4rem+env(safe-area-inset-bottom))]">
        {user && (
          // Keyed: another account starts with nothing of this one's on screen.
          <LiveProvider key={user.user_id} userId={user.user_id}>
            <Outlet context={{ profile, profileSaved: setProfile } satisfies FrameContext} />
          </LiveProvider>
        )}
      </main>
    </div>
  );
}

/** Where orders go, in the top bar as every delivery app has it. Leads to where it is set. */
function DeliverTo({ address }: { address: Address }) {
  return (
    <Link
      to="/settings#where"
      className="flex min-h-11 min-w-0 items-center gap-2 rounded-full px-2 transition-colors duration-150 hover:bg-soft nav:border-l nav:border-line nav:rounded-none nav:pl-6 nav:hover:bg-transparent"
    >
      <MapPin aria-hidden="true" size={18} strokeWidth={1.75} className="shrink-0 text-tomato" />
      <span className="sr-only">Delivering to </span>
      <span className="truncate font-semibold">{address.label}</span>
      <span className="hidden max-w-56 truncate text-muted lg:block">{address.line}</span>
    </Link>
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
    <div className="mb-6 flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
      <div className="min-w-0">
        <h1 className="title-page">{title}</h1>
        {lede && <p className="mt-1.5 max-w-[40rem] text-muted">{lede}</p>}
      </div>
      {children}
    </div>
  );
}
