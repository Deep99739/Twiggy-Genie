import type { ReactNode } from "react";

/** A line from the server (or the app) the user should know about, apart from the reply. */
export function ChatNotice({ tone = "info", children }: { tone?: "info" | "warning" | "error"; children: ReactNode }) {
  const styles = {
    info: "border-line bg-surface text-ink",
    warning: "border-accent/50 bg-accent-soft text-ink",
    error: "border-danger/30 bg-danger-soft text-danger",
  }[tone];
  return (
    <p role={tone === "info" ? "status" : "alert"} className={`rounded-control border px-3 py-2 text-sm ${styles}`}>
      {children}
    </p>
  );
}
