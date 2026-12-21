import type { ReactNode } from "react";

/** A form-level error. role="alert" so screen readers announce it at once. */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="rounded-control border border-chili/30 bg-chili-soft px-3.5 py-2.5 text-sm font-medium text-chili">
      {children}
    </p>
  );
}

/** A polite live region for "saved" and similar confirmations. Always rendered, so the
 * change is announced; empty until there is something to say. */
export function StatusText({ children }: { children?: ReactNode }) {
  return (
    <p role="status" className="min-h-5 text-sm font-medium text-leaf">
      {children}
    </p>
  );
}

/** Information from the server (envelope messages), shown in its own words. */
export function InfoNote({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-control border border-turmeric/50 bg-turmeric-soft px-3.5 py-2.5 text-sm text-ink">{children}</p>
  );
}
