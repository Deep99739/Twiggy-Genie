/** The Twiggy mark: a sprig in turmeric on leaf green, and the wordmark. */
export function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 32 32" className="shrink-0">
      <rect width="32" height="32" rx="8" fill="var(--color-leaf)" />
      <path
        d="M9 24c4-1 7-4 8.5-9M17.5 15c1-3 3.5-5.5 6.5-6.5-1 3-3.5 5.5-6.5 6.5Zm-2.2 3.2c-2.3-.4-4.3-2-5.3-4.2 2.3.4 4.3 2 5.3 4.2Z"
        fill="none"
        stroke="var(--color-turmeric)"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function Wordmark({ tone = "ink" }: { tone?: "ink" | "paper" }) {
  return (
    <span className={`display text-xl ${tone === "paper" ? "text-paper" : "text-ink"}`} style={{ letterSpacing: "-0.03em" }}>
      Twiggy
    </span>
  );
}
