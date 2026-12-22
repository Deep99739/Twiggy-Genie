import { ChevronDown, LogOut, Plug, SlidersHorizontal } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { Link, useLocation } from "react-router";
import type { Me } from "../lib/types";
import { useLogOut } from "../lib/use-log-out";
import { FormError } from "./ui/notice";

/** The first letter of a name, for the round account badge. */
export function Initial({ name, className = "size-9" }: { name: string; className?: string }) {
  return (
    <span aria-hidden="true" className={`grid shrink-0 place-items-center rounded-full bg-gold font-bold text-ink uppercase ${className}`}>
      {[...name.trim()][0] ?? "?"}
    </span>
  );
}

const ITEM =
  "flex min-h-11 w-full items-center gap-3 rounded-control px-3 text-left font-medium transition-colors duration-150 hover:bg-soft";

/** Who is signed in, and the way out. The browser closes it on Escape or a click elsewhere.
 * `onDark` is for the home page's brown header. */
export function AccountMenu({ user, onDark = false }: { user: Me; onDark?: boolean }) {
  const id = useId();
  const menu = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const { pathname } = useLocation();
  const { busy, error, logOut } = useLogOut();

  // A page change closes it.
  useEffect(() => {
    if (menu.current?.matches(":popover-open")) menu.current.hidePopover();
  }, [pathname]);

  /** Under the button, lined up with its right edge. */
  function place() {
    const at = button.current?.getBoundingClientRect();
    if (!at || !menu.current) return;
    menu.current.style.top = `${at.bottom + 8}px`;
    menu.current.style.right = `${document.documentElement.clientWidth - at.right}px`;
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        popoverTarget={id}
        onClick={place}
        aria-label={`Account: ${user.name}`}
        className={`flex min-h-11 items-center gap-1.5 rounded-full pr-1 transition-colors duration-150 ${onDark ? "hover:bg-white/10" : "hover:bg-soft"}`}
      >
        <Initial name={user.name} />
        <ChevronDown aria-hidden="true" size={16} strokeWidth={2} className={onDark ? "text-white" : "text-muted"} />
      </button>
      <div
        ref={menu}
        id={id}
        popover="auto"
        className="account-menu panel fixed inset-auto m-0 w-72 p-2 text-ink shadow-lift"
      >
        <div className="flex items-center gap-3 px-3 pt-2 pb-3">
          <Initial name={user.name} className="size-10" />
          <div className="min-w-0">
            <p className="truncate font-semibold">{user.name}</p>
            <p className="truncate text-sm text-muted">{user.email}</p>
          </div>
        </div>
        <ul className="border-t border-line pt-2">
          <li>
            <Link to="/settings" className={ITEM}>
              <SlidersHorizontal aria-hidden="true" size={18} strokeWidth={1.75} className="text-muted" />
              Your food settings
            </Link>
          </li>
          <li>
            <Link to="/connect" className={ITEM}>
              <Plug aria-hidden="true" size={18} strokeWidth={1.75} className="text-muted" />
              Connect an assistant
            </Link>
          </li>
          <li>
            <button type="button" className={ITEM} disabled={busy} aria-busy={busy || undefined} onClick={() => void logOut()}>
              <LogOut aria-hidden="true" size={18} strokeWidth={1.75} className="text-muted" />
              Log out
            </button>
          </li>
        </ul>
        <FormError>{error}</FormError>
      </div>
    </>
  );
}
