import type { ReactNode } from "react";

/** A form-level error. role="alert" so screen readers announce it at once. */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="rounded-control bg-danger-soft px-4 py-3 font-medium text-danger">
      {children}
    </p>
  );
}

/** A polite live region for "saved" and similar confirmations. Always rendered, so the
 * change is announced; empty until there is something to say. */
export function StatusText({ children }: { children?: ReactNode }) {
  return (
    <p role="status" className="min-h-6 font-medium text-ok">
      {children}
    </p>
  );
}

/** Information from the server (envelope messages), shown in its own words. */
export function InfoNote({ children }: { children: ReactNode }) {
  return <p className="rounded-control bg-warn-soft px-4 py-3">{children}</p>;
}

/** A page's data could not be loaded: why, and a way to ask again. */
export function LoadError({ children, onRetry }: { children: ReactNode; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-start gap-3">
      <FormError>{children}</FormError>
      <button type="button" onClick={onRetry} className="link min-h-11">
        Try again
      </button>
    </div>
  );
}
