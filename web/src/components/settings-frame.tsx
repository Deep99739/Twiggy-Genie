import { ArrowLeft, Ban, History, type LucideIcon, Plug, ShieldCheck, Utensils, Wallet } from "lucide-react";
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useAuth } from "../lib/auth";
import { Initial } from "./account-menu";

const LINKS: { to: string; label: string; icon: LucideIcon }[] = [
  { to: "/settings#profile", label: "What you eat", icon: Utensils },
  { to: "/settings#spend-limit", label: "Agent spend limit", icon: Wallet },
  { to: "/settings#approve", label: "Approve orders on Twiggy", icon: ShieldCheck },
  { to: "/settings#memory", label: "What Genie remembers", icon: History },
  { to: "/connect", label: "Connected assistants", icon: Plug },
  { to: "/safety", label: "What was stopped", icon: Ban },
];

/** Settings and the pages that belong to it: whose account this is and its parts on the
 * left, the page on the right. A phone has only the page, and a way back. */
export function SettingsFrame({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const { pathname, hash } = useLocation();
  const here = pathname === "/settings" ? `/settings${hash && hash !== "#where" ? hash : "#profile"}` : pathname;
  return (
    <div className="wrap grid items-start gap-6 pt-8 pb-20 nav:grid-cols-[17rem_minmax(0,1fr)] nav:gap-10 nav:pt-10">
      <div className="panel sticky top-26 hidden p-3 nav:block">
        {user && (
          <div className="flex items-center gap-3 border-b border-line px-2 pt-1.5 pb-4">
            <Initial name={user.name} className="size-11 text-lg" />
            <div className="min-w-0">
              <p className="truncate font-semibold">{user.name}</p>
              <p className="truncate text-sm text-muted">{user.email}</p>
            </div>
          </div>
        )}
        <nav aria-label="Settings" className="pt-3">
          <ul className="grid gap-1">
            {LINKS.map((l) => (
              <li key={l.to}>
                <Link
                  to={l.to}
                  aria-current={l.to === here ? "page" : undefined}
                  className="flex min-h-11 items-center gap-3 rounded-control px-3 font-medium text-muted transition-colors duration-150 hover:bg-soft hover:text-ink aria-[current=page]:bg-cream aria-[current=page]:font-semibold aria-[current=page]:text-ink"
                >
                  <l.icon aria-hidden="true" size={18} strokeWidth={1.75} />
                  {l.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </div>
      <div className="min-w-0">
        {pathname !== "/settings" && (
          <Link to="/settings" className="mb-2 inline-flex min-h-11 items-center gap-2 font-medium text-muted nav:hidden">
            <ArrowLeft aria-hidden="true" size={18} strokeWidth={1.75} />
            Back to settings
          </Link>
        )}
        {children}
      </div>
    </div>
  );
}

interface SettingsCardProps {
  id: string;
  title: string;
  about?: ReactNode;
  /** The one thing to do here, when that is all there is. */
  action?: ReactNode;
  children?: ReactNode;
}

/** One part of a settings page: what it is, a line, then its controls. */
export function SettingsCard({ id, title, about, action, children }: SettingsCardProps) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="panel scroll-mt-22">
      <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-4 border-b border-line px-5 py-4 last:border-b-0 nav:px-7 nav:py-5">
        <div className="min-w-0">
          <h2 id={`${id}-title`} className="title-section">
            {title}
          </h2>
          {about && <p className="mt-1 max-w-[42rem] text-muted">{about}</p>}
        </div>
        {action}
      </div>
      {children && <div className="px-5 py-5 nav:px-7 nav:py-6">{children}</div>}
    </section>
  );
}
