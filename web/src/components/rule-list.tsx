import { Check, X } from "lucide-react";

/** What was checked: a tick for each rule met, a cross for each one that was not. */
export function RuleList({ rules, className = "" }: { rules: readonly { ok: boolean; text: string }[]; className?: string }) {
  return (
    <ul className={`grid gap-2 ${className}`}>
      {rules.map(({ ok, text }) => (
        <li key={text} className="flex items-center gap-2.5">
          {ok ? (
            <Check aria-hidden="true" size={16} strokeWidth={2} className="shrink-0 text-ok" />
          ) : (
            <X aria-hidden="true" size={16} strokeWidth={2} className="shrink-0 text-danger" />
          )}
          {text}
        </li>
      ))}
    </ul>
  );
}
