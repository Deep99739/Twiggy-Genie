import type { ComponentProps } from "react";

type Variant = "primary" | "secondary" | "quiet" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-leaf text-paper hover:bg-leaf-deep disabled:bg-leaf/60",
  secondary: "bg-paper text-ink border border-line hover:border-ink/40 disabled:text-muted",
  quiet: "text-leaf hover:bg-leaf-soft disabled:text-muted",
  danger: "bg-chili text-paper hover:bg-chili/90 disabled:bg-chili/60",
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
      className={`inline-flex min-h-11 items-center justify-center gap-2 rounded-control px-4 text-sm font-semibold transition-colors duration-150 disabled:cursor-not-allowed ${VARIANTS[variant]} ${className}`}
    >
      {busy && (
        <span aria-hidden="true" className="size-3.5 animate-spin rounded-full border-2 border-current border-r-transparent" />
      )}
      {children}
    </button>
  );
}
