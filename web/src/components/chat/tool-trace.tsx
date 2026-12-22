import { Check, ChevronDown, X } from "lucide-react";
import type { Envelope } from "../../lib/genie-types";
import { type TraceState, toolLabel } from "./labels";

export interface TraceCall {
  id: string;
  name: string;
  input: Record<string, unknown>;
  /** Absent while the call is running. */
  end?: { ok: boolean; result: Envelope; ms: number };
}

/** One tool call as a line of plain words; opening it shows the input, result and time. */
export function ToolTrace({ call }: { call: TraceCall }) {
  const state: TraceState = !call.end ? "running" : call.end.ok ? "done" : "error";
  const label = toolLabel(call.name, call.input, state, call.end?.result);
  return (
    <details data-testid="tool-trace" className="group min-w-0">
      <summary
        className={`inline-flex min-h-8 items-center gap-2 rounded-lg text-[0.9375rem] select-none [&::-webkit-details-marker]:hidden ${state === "error" ? "text-danger" : "text-muted"}`}
        aria-busy={state === "running" || undefined}
      >
        {state === "running" ? (
          <span aria-hidden="true" className="mx-px size-3.5 shrink-0 animate-spin rounded-full border-2 border-current border-r-transparent" />
        ) : state === "done" ? (
          <Check aria-hidden="true" size={16} strokeWidth={2.25} className="shrink-0 text-ok" />
        ) : (
          <X aria-hidden="true" size={16} strokeWidth={2.25} className="shrink-0" />
        )}
        {label}
        <ChevronDown
          aria-hidden="true"
          size={16}
          className="shrink-0 transition-transform duration-150 ease-out-strong group-open:rotate-180"
        />
      </summary>
      <div className="mt-2 flex flex-col gap-3 rounded-control bg-soft p-4 text-sm">
        <p className="font-mono text-muted">{call.name}</p>
        <div>
          <p className="font-semibold">Input</p>
          <pre data-testid="trace-input" className="overflow-x-auto whitespace-pre-wrap break-all font-mono">
            {JSON.stringify(call.input, null, 2)}
          </pre>
        </div>
        {call.end && (
          <>
            <div>
              <p className="font-semibold">Result</p>
              <pre data-testid="trace-result" className="max-h-64 overflow-auto whitespace-pre-wrap break-all font-mono">
                {JSON.stringify(call.end.result, null, 2)}
              </pre>
            </div>
            <p className="text-muted">{call.end.ms} ms</p>
          </>
        )}
      </div>
    </details>
  );
}
