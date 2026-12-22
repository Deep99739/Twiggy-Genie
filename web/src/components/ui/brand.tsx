import { Link } from "react-router";

/** Twiggy's mark, as on the browser tab: a plate with a T. Decorative beside a name. */
export function Mark({ size = 28, className = "" }: { size?: number; className?: string }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 32 32" className={`shrink-0 ${className}`}>
      <circle cx="16" cy="16" r="16" fill="var(--color-tomato)" />
      <circle cx="16" cy="16" r="10.5" fill="var(--color-canvas)" />
      <path d="M11 11h10v3.2h-3.3V22h-3.4v-7.8H11z" fill="var(--color-ink)" />
    </svg>
  );
}

/** The mark and the Twiggy wordmark, linking to the home page. */
export function Wordmark({ className = "" }: { className?: string }) {
  return (
    <Link to="/" className={`inline-flex min-h-11 items-center gap-2 text-2xl font-bold tracking-[-0.035em] ${className}`}>
      <Mark />
      Twiggy
    </Link>
  );
}
