import { LogOut, MessageCircle, ReceiptText, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { type ReactNode, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import { useAuth } from "../lib/auth";
import { BrandMark, Wordmark } from "./ui/brand";

const NAV = [
  { to: "/chat", label: "Chat", icon: MessageCircle },
  { to: "/orders", label: "Orders", icon: ReceiptText },
  { to: "/safety", label: "Safety", icon: ShieldCheck },
  { to: "/settings", label: "Settings", icon: SlidersHorizontal },
] as const;

/** Signed-in pages: a side rail on wide screens, a top bar on narrow ones. */
export function AppLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [leaving, setLeaving] = useState(false);

  async function onLogout() {
    setLeaving(true);
    try {
      await logout();
    } finally {
      navigate("/login", { replace: true });
    }
  }

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[15rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-3 focus:left-3 focus:z-50 focus:rounded-control focus:bg-surface focus:px-4 focus:py-2"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-30 flex flex-wrap items-center gap-x-4 gap-y-2 bg-primary px-4 py-3 text-surface lg:h-dvh lg:flex-col lg:flex-nowrap lg:items-stretch lg:gap-0 lg:px-4 lg:py-6">
        <div className="flex items-center gap-2.5 lg:px-2 lg:pb-8">
          <BrandMark size={30} />
          <Wordmark tone="surface" />
        </div>
        <nav aria-label="Main" className="order-last w-full lg:order-none lg:w-auto lg:flex-1">
          <ul className="flex gap-1 lg:flex-col">
            {NAV.map(({ to, label, icon: Icon }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  className={({ isActive }) =>
                    `relative flex min-h-10 items-center gap-2.5 rounded-control px-3 text-sm font-medium transition-colors ${
                      isActive
                        ? "bg-surface/12 text-surface before:absolute before:inset-y-2 before:-left-1 before:w-1 before:rounded-full before:bg-accent max-lg:before:hidden"
                        : "text-surface/75 hover:bg-surface/8 hover:text-surface"
                    }`
                  }
                >
                  <Icon aria-hidden="true" size={18} strokeWidth={1.8} />
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <div className="ml-auto flex items-center gap-3 lg:ml-0 lg:flex-col lg:items-stretch lg:gap-2 lg:border-t lg:border-surface/15 lg:pt-4">
          {user && (
            <p className="hidden min-w-0 px-2 text-xs text-surface/70 lg:block">
              <span className="block truncate font-semibold text-surface">{user.name}</span>
              <span className="block truncate">{user.email}</span>
            </p>
          )}
          <button
            type="button"
            onClick={onLogout}
            disabled={leaving}
            className="flex min-h-10 items-center gap-2 rounded-control px-3 text-sm font-medium text-surface/80 hover:bg-surface/8 hover:text-surface"
          >
            <LogOut aria-hidden="true" size={17} strokeWidth={1.8} />
            Log out
          </button>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="min-w-0 px-5 py-8 outline-none sm:px-10 lg:px-14 lg:py-12">
        <Outlet />
      </main>
    </div>
  );
}

/** The heading block every signed-in page opens with. */
export function PageHeading({ title, lede, children }: { title: string; lede?: ReactNode; children?: ReactNode }) {
  return (
    <div className="mb-10 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-[40rem]">
        <h1 className="display text-3xl">{title}</h1>
        {lede && <p className="mt-3 text-base text-muted">{lede}</p>}
      </div>
      {children}
    </div>
  );
}
