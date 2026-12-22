import type { ComponentProps } from "react";
import { Link, type LinkProps } from "react-router";

type Variant = "primary" | "secondary" | "quiet" | "danger";

const BASE =
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-full transition-[transform,background-color,border-color,color] duration-150 ease-out-strong active:scale-[.97] disabled:cursor-not-allowed disabled:active:scale-100";

// The primary label stays at 19px bold: white on tomato has the contrast for large text only.
const VARIANTS: Record<Variant, string> = {
  primary:
    "min-h-[3.125rem] px-6 text-[1.1875rem] font-bold bg-tomato text-canvas hover:bg-tomato-deep disabled:bg-cream disabled:text-muted",
  secondary:
    "min-h-11 px-5 text-base font-semibold border border-line-strong bg-canvas text-ink hover:border-muted hover:bg-soft disabled:border-line disabled:bg-soft disabled:text-muted",
  quiet: "min-h-11 px-3 text-base font-semibold text-ink hover:bg-soft disabled:text-muted",
  danger: "min-h-11 px-5 text-base font-semibold bg-danger text-canvas hover:bg-[#95270a] disabled:bg-cream disabled:text-muted",
};

export interface ButtonProps extends ComponentProps<"button"> {
  variant?: Variant;
  busy?: boolean;
}

export function Button({ variant = "primary", busy = false, className = "", disabled, children, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      {...rest}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={`${BASE} ${VARIANTS[variant]} ${className}`}
    >
      {busy && (
        <span aria-hidden="true" className="size-4 animate-spin rounded-full border-2 border-current border-r-transparent" />
      )}
      {children}
    </button>
  );
}

/** A link that looks like a button, for going somewhere rather than doing something. */
export function ButtonLink({ variant = "primary", className = "", ...rest }: LinkProps & { variant?: Variant }) {
  return <Link {...rest} className={`${BASE} ${VARIANTS[variant]} ${className}`} />;
}

/** A round button holding only an icon or sign; `aria-label` is its name. */
export function IconButton({ className = "", ...rest }: ComponentProps<"button"> & { "aria-label": string }) {
  return (
    <button
      type="button"
      {...rest}
      className={`${BASE} size-11 text-ink hover:bg-cream disabled:text-muted disabled:opacity-50 disabled:hover:bg-transparent ${className}`}
    />
  );
}
