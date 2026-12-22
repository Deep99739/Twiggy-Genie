import type { ReactNode } from "react";

/** A line from the server (or the app) the user should know about, apart from the reply. */
export function ChatNotice({ tone = "info", children }: { tone?: "info" | "warning" | "error"; children: ReactNode }) {
  const styles = {
    info: "bg-soft",
    warning: "bg-warn-soft",
    error: "bg-danger-soft text-danger",
  }[tone];
  return (
    <p role={tone === "info" ? "status" : "alert"} className={`rounded-control px-4 py-3 ${styles}`}>
      {children}
    </p>
  );
}
